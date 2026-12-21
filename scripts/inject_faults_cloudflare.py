"""Fault injection through a real Cloudflare queue into the bundled D1 reference worker (staging only).

Deploys the given worker to the staging consumer script with a D1 binding, then pushes every plan of faults
within the history bounds through the real queue. A plan assigns a fault point to a message's delivery
attempts; a faulted delivery is left unACKed, so the queue itself redelivers it. Each run uses its own
inventory row, so all runs share one queue and database. Invariants are judged with the same rules as
scripts/inject_faults.py from the ACKed outcomes and the durable D1 state.

    CLOUDFLARE_API_TOKEN=... python3 scripts/inject_faults_cloudflare.py --out evidence.json

The token needs Workers Scripts Edit, Queues Edit and D1 Edit. It is read from the environment and never
written. Exit: 0 no violation within bounds, 1 violation, 2 invalid input, 3 incomplete (a planned fault
did not fire or a message was not ACKed before the timeout).
"""
import argparse
from datetime import datetime, timezone
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.inject_faults import judge  # noqa: E402
from specbridge.core import Invalid, load_project  # noqa: E402
from specbridge.histories import load_bounds  # noqa: E402

API = "https://api.cloudflare.com/client/v4"
COMPATIBILITY_DATE = "2025-12-01"
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS inventory (run TEXT PRIMARY KEY, stock INTEGER NOT NULL CHECK (stock >= 0))",
    "CREATE TABLE IF NOT EXISTS reservations (run TEXT NOT NULL, business_id TEXT NOT NULL, quantity INTEGER NOT NULL,"
    " outcome TEXT NOT NULL, PRIMARY KEY (run, business_id))",
    "CREATE TABLE IF NOT EXISTS deliveries (run TEXT NOT NULL, business_id TEXT NOT NULL, attempt INTEGER NOT NULL,"
    " fault TEXT, at INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS acks (run TEXT NOT NULL, business_id TEXT NOT NULL, attempt INTEGER NOT NULL,"
    " outcome TEXT NOT NULL, duplicate INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS fault_abort (x INTEGER NOT NULL)",
)
LIMITS = ("検証環境のCloudflare Queues（実キュー）とD1に対する有限範囲の障害注入。障害はメッセージを未ACKのまま"
          "戻すこと（retry）で起こし、isolateの強制終了やD1・キュー自体の障害は含まない。ACK済みの結果はワーカーが"
          "ACK直後に書く記録から読む。本番の配備ではない。")


class Cloudflare:
    def __init__(self, token, account=None):
        self.token = token
        self.account = account or self._only_account()

    def call(self, method, path, body=None, content_type="application/json"):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{API}{path}", data=data, method=method,
                                         headers={"Authorization": f"Bearer {self.token}", "Content-Type": content_type})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.load(response)
        except urllib.error.HTTPError as exc:
            payload = json.load(exc)
        if not payload.get("success"):
            errors = [(e.get("code"), e.get("message")) for e in payload.get("errors", [])]
            raise RuntimeError(f"{method} {path.replace(self.account or '-', '<account>')} failed: {errors}")
        return payload["result"]

    def _only_account(self):
        self.account = None
        accounts = self.call("GET", "/accounts")
        if len(accounts) != 1:
            raise Invalid(f"token sees {len(accounts)} accounts; pass --account-id")
        return accounts[0]["id"]

    def acct(self, path):
        return f"/accounts/{self.account}{path}"

    def query(self, database_id, sql, params=()):
        (result,) = self.call("POST", self.acct(f"/d1/database/{database_id}/query"), {"sql": sql, "params": list(params)})
        return result["results"]


def fault_points(worker_path):
    match = re.search(r"^const FAULT_POINTS = (\[[^\]]*\]);$", worker_path.read_text(), re.MULTILINE)
    points = json.loads(match.group(1)) if match else None
    if not isinstance(points, list) or not points or not all(isinstance(p, str) for p in points):
        raise Invalid("worker: needs a line `const FAULT_POINTS = [...];` with a non-empty list of names")
    return points


def plans(points, message_ids, max_faults):
    """Every assignment of fault sequences to messages with at most max_faults faults in total.

    A message's sequence names the faults on its first deliveries; the delivery after the last fault succeeds.
    """
    sequences = [s for k in range(max_faults + 1) for s in product(points, repeat=k)]
    for combo in product(sequences, repeat=len(message_ids)):
        if sum(map(len, combo)) <= max_faults:
            yield {m: list(s) for m, s in zip(message_ids, combo)}


def ensure_database(cf, name):
    found = [d for d in cf.call("GET", cf.acct(f"/d1/database?name={urllib.parse.quote(name)}")) if d["name"] == name]
    database_id = found[0]["uuid"] if found else cf.call("POST", cf.acct("/d1/database"), {"name": name})["uuid"]
    for statement in SCHEMA:
        cf.query(database_id, statement)
    return database_id


def deploy(cf, script, worker_path, database_id):
    boundary = uuid.uuid4().hex
    metadata = {"main_module": "worker.js", "compatibility_date": COMPATIBILITY_DATE,
                "bindings": [{"type": "d1", "name": "DB", "id": database_id}]}
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n'
            f"Content-Type: application/json\r\n\r\n{json.dumps(metadata)}\r\n"
            f'--{boundary}\r\nContent-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
            f"Content-Type: application/javascript+module\r\n\r\n{worker_path.read_text()}\r\n--{boundary}--\r\n")
    cf.call("PUT", cf.acct(f"/workers/scripts/{script}"), body.encode(), f"multipart/form-data; boundary={boundary}")


def active_deployment(cf, script):
    (latest, *_) = cf.call("GET", cf.acct(f"/workers/scripts/{script}/deployments"))["deployments"]
    return {"id": latest["id"], "created_on": latest["created_on"],
            "versions": [{"version_id": v["version_id"], "percentage": v["percentage"]} for v in latest["versions"]]}


def queue_id(cf, name):
    found = [q for q in cf.call("GET", cf.acct("/queues")) if q["queue_name"] == name]
    if not found:
        raise Invalid(f"queue {name} not found")
    return found[0]["queue_id"]


def chunks(items, n):
    return [items[i:i + n] for i in range(0, len(items), n)]


def judge_run(stock, messages, plan, deliveries, acks, reservations, final_stock):
    """Judge one run from its rows. Returns (outcome, details): outcome is 'ok', 'violation' or 'incomplete'."""
    ordered = sorted(deliveries, key=lambda d: (d["at"], d["business_id"], d["attempt"]))
    acked = {}
    for a in sorted(acks, key=lambda a: a["attempt"]):
        acked.setdefault(a["business_id"], []).append(a["outcome"])
    ack_at = {(a["business_id"], a["attempt"]): a for a in acks}
    shown = []
    for n, d in enumerate(ordered, 1):
        a = ack_at.get((d["business_id"], d["attempt"]))
        shown.append({"delivery": n, "message": d["business_id"], "attempt": d["attempt"],
                      **({"fault": d["fault"]} if d["fault"] else {}),
                      **({"outcome": a["outcome"], "duplicate": bool(a["duplicate"])} if a else {})})
    problems, unfired = [], {}
    for m in messages:
        fired = [d["fault"] for d in sorted((d for d in deliveries if d["business_id"] == m["id"]),
                                            key=lambda d: d["attempt"]) if d["fault"]]
        planned = plan[m["id"]]
        # A planned point the worker's path never reaches (e.g. a duplicate returning early) does not fire and
        # the delivery is ACKed: that run equals one with the shorter plan. Anything else is not the plan.
        if fired != planned[:len(fired)]:
            problems.append(f"{m['id']}: planned faults {planned} but fired {fired}")
        elif len(fired) < len(planned):
            unfired[m["id"]] = planned[len(fired):]
        if m["id"] not in acked:
            problems.append(f"{m['id']}: not ACKed")
    details = {"initial_stock": stock, "plan": plan, "deliveries": shown,
               "final_state": {"stock": final_stock, "reservations": reservations},
               **({"unfired": unfired} if unfired else {})}
    if final_stock is None or problems:
        return "incomplete", {**details, "reason": "; ".join(problems) or "inventory row missing"}
    found = judge(stock, messages, acked, {"stock": final_stock, "reservations": reservations})
    if found:
        return "violation", {**details, "violations": found}
    return "ok", details


def inject(cf, project_root, bounds_rel, worker_path, *, script, queue, database, environment,
           timeout=900, poll=10, settle=20, log=print):
    project = load_project(project_root, "specbridge.json")
    (rule_entry,) = project.rules.values()
    bounds = load_bounds(project_root, bounds_rel, rule_entry.obj)
    messages, points = bounds["messages"], fault_points(worker_path)
    database_id = ensure_database(cf, database)
    deploy(cf, script, worker_path, database_id)
    deployment = active_deployment(cf, script)
    qid = queue_id(cf, queue)
    started = datetime.now(timezone.utc)
    session = started.strftime("s%Y%m%dT%H%M%S")
    runs = [{"run": f"{session}-{i:03d}", "stock": stock, "plan": plan}
            for i, (stock, plan) in enumerate((s, p) for s in bounds["initial_stock"]
                                              for p in plans(points, [m["id"] for m in messages], bounds["max_faults"]))]
    log(f"deployed {script} version {deployment['versions'][0]['version_id']}; {len(runs)} runs as {session}")
    time.sleep(settle)  # let the new version take over the consumer before the first message
    for part in chunks(runs, 40):
        cf.query(database_id, "INSERT INTO inventory (run, stock) VALUES " + ", ".join("(?, ?)" for _ in part),
                 [v for r in part for v in (r["run"], r["stock"])])
    bodies = [{"run": r["run"], "id": m["id"], "quantity": m["quantity"], "faults": r["plan"][m["id"]]}
              for r in runs for m in messages]
    for part in chunks(bodies, 50):
        cf.call("POST", cf.acct(f"/queues/{qid}/messages/batch"),
                {"messages": [{"body": b, "content_type": "json"} for b in part]})
    expected, deadline, quiet_since, last = len(bodies), time.monotonic() + timeout, None, None
    like = [f"{session}-%"]
    while time.monotonic() < deadline:
        time.sleep(poll)
        (acked,) = cf.query(database_id, "SELECT COUNT(DISTINCT run || '/' || business_id) AS n FROM acks WHERE run LIKE ?", like)
        (seen,) = cf.query(database_id, "SELECT COUNT(*) AS n FROM deliveries WHERE run LIKE ?", like)
        log(f"acked {acked['n']}/{expected}, deliveries {seen['n']}")
        if acked["n"] >= expected:
            quiet_since = quiet_since if last == seen["n"] else time.monotonic()
            if time.monotonic() - quiet_since >= settle:
                break
        last = seen["n"]
    rows = {t: cf.query(database_id, f"SELECT * FROM {t} WHERE run LIKE ?", like)
            for t in ("inventory", "reservations", "deliveries", "acks")}
    finished = datetime.now(timezone.utc)

    def of(table, run):
        return [r for r in rows[table] if r["run"] == run]

    counts, found, incomplete, results = {"ok": 0, "violation": 0, "incomplete": 0}, {}, [], []
    for r in runs:
        inv = of("inventory", r["run"])
        outcome, details = judge_run(r["stock"], messages, r["plan"], of("deliveries", r["run"]), of("acks", r["run"]),
                                     {x["business_id"]: x["outcome"] for x in of("reservations", r["run"])},
                                     inv[0]["stock"] if inv else None)
        counts[outcome] += 1
        results.append({"run": r["run"], "initial_stock": r["stock"], "plan": r["plan"], "outcome": outcome,
                        "deliveries": len(details["deliveries"]), "final_stock": details["final_state"]["stock"],
                        **({"unfired": details["unfired"]} if "unfired" in details else {})})
        if outcome == "incomplete":
            incomplete.append({"run": r["run"], **details})
        for inv_id, reason in details.get("violations", {}).items():
            if inv_id not in found or len(details["deliveries"]) < len(found[inv_id]["deliveries"]):
                found[inv_id] = {"run": r["run"], "reason": reason,
                                 **{k: details[k] for k in ("initial_stock", "plan", "deliveries", "final_state")}}
    status = "violations" if found else "incomplete" if incomplete else "no_violation_within_bounds"
    try:
        shown = str(worker_path.resolve().relative_to(ROOT))
    except ValueError:
        shown = worker_path.name
    return {
        "schema": 1,
        "check": "fault_injection",
        "status": status,
        "rule": rule_entry.obj["id"],
        "environment": environment,
        "implementation": {"path": shown, "sha256": hashlib.sha256(worker_path.read_bytes()).hexdigest(),
                           "fault_points": points},
        "deployment": {"script_name": script, **deployment},
        "queue": {"queue_name": queue, "delivery": "at_least_once (Cloudflare Queues)"},
        "database": database,
        "bounds": {"file": bounds_rel, "initial_stock": bounds["initial_stock"], "messages": messages,
                   "max_faults": bounds["max_faults"]},
        "session": session,
        "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finished_at": finished.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "runs": len(runs),
        "outcomes": counts,
        "violations": [{"id": k, **found[k]} for k in sorted(found)],
        "incomplete": incomplete,
        "results": results,
        "limits": LIMITS,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT / "example")
    parser.add_argument("--bounds", default="histories/stock.json")
    parser.add_argument("--worker", type=Path, default=ROOT / "example/service/cloudflare/reserve_worker.js")
    parser.add_argument("--account-id")
    parser.add_argument("--script", default="specbridge-stock-reserve-staging")
    parser.add_argument("--queue", default="specbridge-stock-reservations-staging")
    parser.add_argument("--database", default="specbridge-stock-staging")
    parser.add_argument("--environment", default="staging")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        print("CLOUDFLARE_API_TOKEN is not set", file=sys.stderr)
        return 2
    try:
        cf = Cloudflare(token, args.account_id)
        report = inject(cf, args.root.resolve(strict=True), args.bounds, args.worker.resolve(strict=True),
                        script=args.script, queue=args.queue, database=args.database,
                        environment=args.environment, timeout=args.timeout,
                        log=lambda s: print(s, file=sys.stderr, flush=True))
    except (Invalid, OSError, ValueError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f'fault_injection: {report["status"]} runs={report["runs"]} outcomes={report["outcomes"]} '
          f'version={report["deployment"]["versions"][0]["version_id"]}')
    for v in report["violations"]:
        print(f'VIOLATED {v["id"]} ({v["run"]}, 初期在庫 {v["initial_stock"]}): {v["reason"]}')
    return {"violations": 1, "incomplete": 3}.get(report["status"], 0)


if __name__ == "__main__":
    sys.exit(main())
