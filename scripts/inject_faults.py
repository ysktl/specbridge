"""Fault injection for this repository's bundled reference worker; do not point it at untrusted code.

An at-least-once queue is simulated here. Every plan of crashes (at the worker's declared fault points)
and lost ACKs within the history bounds is run against real worker processes sharing one SQLite file.
Invariants are judged from what the queue saw (ACKed outcomes) and the durable stock, not from the
worker's own bookkeeping alone. Exit: 0 no violation within bounds, 1 violation, 2 invalid input.
"""
import argparse
from collections import deque
import hashlib
from itertools import combinations, product
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from specbridge.core import Invalid, load_project  # noqa: E402
from specbridge.histories import load_bounds  # noqa: E402

ACK_LOST = "ack_lost"
LIMITS = ("同梱の参照ワーカーと、ここで模擬したat-least-onceキューでの有限範囲の障害注入。"
          "配備した実装や実キューの検証ではない。プロセス停止はos._exitで、OS・ディスク障害は含まない。")


class Worker:
    def __init__(self, path, db):
        self.argv = [sys.executable, "-I", str(path), "--db", str(db)]

    def call(self, *args, fault=None):
        env = {k: v for k, v in os.environ.items() if k != "SPECBRIDGE_FAULT"}
        if fault:
            env["SPECBRIDGE_FAULT"] = fault
        proc = subprocess.run([*self.argv, *map(str, args)], capture_output=True, text=True, env=env, timeout=30)
        if proc.returncode != 0:
            return None
        return json.loads(proc.stdout) if proc.stdout.strip() else {}


def fault_points(path):
    out = subprocess.run([sys.executable, "-I", str(path), "fault-points"], capture_output=True, text=True,
                         check=True, timeout=30).stdout
    points = json.loads(out)
    if not isinstance(points, list) or not points or not all(isinstance(p, str) for p in points):
        raise Invalid("worker: fault-points must be a non-empty list of names")
    return points


def run_plan(worker_path, workdir, stock, messages, plan):
    """plan maps delivery index -> fault. Returns (fired faults, deliveries, acked outcomes, final state)."""
    db = workdir / "stock.db"
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db}{suffix}").unlink(missing_ok=True)
    worker = Worker(worker_path, db)
    if worker.call("init", stock) is None:
        raise RuntimeError("worker init failed")
    queue, acked, fired, deliveries = deque(range(len(messages))), {}, [], []
    cap = len(messages) + len(plan) + 1
    while queue:
        if len(deliveries) >= cap:
            raise RuntimeError(f"queue did not drain within {cap} deliveries")
        i = queue.popleft()
        n = len(deliveries)
        fault = plan.get(n)
        crash = fault if fault and fault != ACK_LOST else None
        result = worker.call("handle", messages[i]["id"], messages[i]["quantity"], fault=crash)
        deliveries.append({"delivery": n + 1, "message": messages[i]["id"],
                           **({"fault": fault} if fault else {}),
                           **({"outcome": result["outcome"], "duplicate": result["duplicate"]} if result else {})})
        if fault:
            fired.append(fault)
        if result is None or fault == ACK_LOST:
            queue.append(i)          # not ACKed: redelivered at the back of the queue
        else:
            acked.setdefault(messages[i]["id"], []).append(result["outcome"])
    return deliveries, acked, worker.call("state")


def judge(stock, messages, acked, final):
    qty = {m["id"]: m["quantity"] for m in messages}
    found = {}
    split = [b for b, outs in acked.items() if len(set(outs)) > 1]
    if split:
        found["at_most_one_effect"] = f"業務ID {split[0]} へのACK済み応答が一致しない: {acked[split[0]]}"
    accepted = sum(qty[b] for b, outs in acked.items() if outs[0] == "accepted")
    taken = stock - final["stock"]
    if taken > accepted:
        found["at_most_one_effect"] = (f"ACK済みで受理した合計 {accepted} に対し在庫は {taken} 減った"
                                       f"（初期 {stock} → {final['stock']}）。応答されなかった試行の効果が残り、"
                                       "再配信で同じ業務IDがもう一度適用された。")
    if taken > stock or final["stock"] < 0:
        found["no_oversell"] = f"初期在庫 {stock} を超えて割り当てた。"
    lost = [b for b, outs in acked.items() if final["reservations"].get(b) != outs[0]]
    if lost:
        found["no_lost_acknowledged"] = f"業務ID {lost[0]} はACK済みだが永続状態に結果がない。"
    if taken < accepted:
        found["no_lost_acknowledged"] = f"受理した合計 {accepted} が在庫の減少 {taken} に反映されていない。"
    return found


def plans(points, deliveries, max_faults):
    choices = [*points, ACK_LOST]
    yield {}
    for k in range(1, max_faults + 1):
        for slots in combinations(range(deliveries), k):
            for faults in product(choices, repeat=k):
                yield dict(zip(slots, faults))


def inject(project_root, bounds_rel, worker_path, config="specbridge.json"):
    project = load_project(project_root, config)
    (rule_entry,) = project.rules.values()
    bounds = load_bounds(project_root, bounds_rel, rule_entry.obj)
    messages, points = bounds["messages"], fault_points(worker_path)
    max_deliveries = len(messages) + bounds["max_faults"]
    found, runs, seen = {}, 0, set()
    with TemporaryDirectory() as tmp:
        for stock in bounds["initial_stock"]:
            for plan in plans(points, max_deliveries, bounds["max_faults"]):
                deliveries, acked, final = run_plan(worker_path, Path(tmp), stock, messages, plan)
                # A fault planned past the last delivery never fired: same run as a smaller plan.
                key = (stock, json.dumps(deliveries, sort_keys=True))
                if key in seen:
                    continue
                seen.add(key)
                runs += 1
                for inv, reason in judge(stock, messages, acked, final).items():
                    if inv not in found or len(deliveries) < len(found[inv]["deliveries"]):
                        found[inv] = {"initial_stock": stock, "reason": reason, "deliveries": deliveries,
                                      "final_state": final}
    digest = hashlib.sha256(worker_path.read_bytes()).hexdigest()
    try:
        shown = str(worker_path.resolve().relative_to(ROOT))
    except ValueError:
        shown = worker_path.name
    return {
        "schema": 1,
        "check": "fault_injection",
        "status": "violations" if found else "no_violation_within_bounds",
        "rule": rule_entry.obj["id"],
        "implementation": {"path": shown, "sha256": digest, "fault_points": points},
        "queue": "at_least_once (simulated in this script)",
        "bounds": {"file": bounds_rel, "initial_stock": bounds["initial_stock"], "messages": messages,
                   "max_faults": bounds["max_faults"]},
        "runs": runs,
        "violations": [{"id": inv, **found[inv]} for inv in sorted(found)],
        "limits": LIMITS,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT / "example")
    parser.add_argument("--bounds", default="histories/stock.json")
    parser.add_argument("--worker", type=Path, default=ROOT / "example/service/reserve_worker.py")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        report = inject(root, args.bounds, args.worker.resolve(strict=True))
    except (Invalid, OSError, ValueError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        impl = report["implementation"]
        print(f'fault_injection: {report["rule"]} worker={impl["path"]} sha256={impl["sha256"][:12]} '
              f'points={",".join(impl["fault_points"])} runs={report["runs"]}')
        for v in report["violations"]:
            print(f'VIOLATED {v["id"]} (初期在庫 {v["initial_stock"]}): {v["reason"]}')
            for d in v["deliveries"]:
                tail = f' → {d["outcome"]}{" (重複)" if d.get("duplicate") else ""}' if "outcome" in d else " → 応答なし"
                print(f'  {d["delivery"]}. {d["message"]}{" [" + d["fault"] + "]" if "fault" in d else ""}{tail}')
        print(f'fault_injection: {report["status"]}; {report["limits"]}')
    return 1 if report["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
