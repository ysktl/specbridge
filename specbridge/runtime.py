"""Compare design, model and observed deployment facts for one rule (runtime snapshot v1)."""
from datetime import datetime, timedelta, timezone
import json
from math import comb
from pathlib import Path
import re

from .core import CONTEXT, RULE_ID, Invalid, checked_path, exact, read_file, unique_dict

SNAPSHOT_SCHEMA = "specbridge.runtime-snapshot/1"
SNAPSHOT_KEYS = "schema environment context component deployed_revision observed_at source facts"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,199}\Z")
FACT_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
BASES = ("config", "provider_contract")
MAX_SNAPSHOT_BYTES = 1_048_576
FUTURE_SKEW = timedelta(minutes=5)
# Vocabulary of each comparable fact; shared with the architecture and model contracts.
FACT_VALUES = {"delivery": ("once", "at_least_once")}
SUPPORTED_CHECKS = ("delivery",)
EXIT = {"match": 0, "mismatch": 1, "invalid": 2, "unverified": 3}
FAULT_STATUSES = ("no_violation_within_bounds", "violations", "incomplete")
MAX_FAULT_EVIDENCE_BYTES = 4_194_304
EFFECT_LIMITS = ("同じ配備リビジョンに、範囲ファイルの全障害計画を実キュー経由で注入した観測。"
                 "範囲外の履歴、isolateの強制終了、キューやストレージ自体の障害は含まない。")


def parse_time(value, where):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", value):
        raise Invalid(f"{where}: expected RFC 3339 timestamp with offset")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise Invalid(f"{where}: {exc}") from exc


def name(value, where):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise Invalid(f"{where}: expected a non-empty identifier")
    return value


def text(value, where):
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise Invalid(f"{where}: expected non-empty text")
    return value


def validate_fact(key, fact):
    if not isinstance(fact, dict) or fact.get("status") not in ("observed", "unknown"):
        raise Invalid(f"facts.{key}: status must be observed or unknown")
    if fact["status"] == "unknown":
        exact(fact, "status reason", f"facts.{key}")
        text(fact["reason"], f"facts.{key}.reason")
        return
    keys = "status value basis evidence" + (" depends_on" if "depends_on" in fact else "")
    exact(fact, keys, f"facts.{key}")
    if fact["basis"] not in BASES:
        raise Invalid(f"facts.{key}.basis: expected one of {', '.join(BASES)}")
    text(fact["evidence"], f"facts.{key}.evidence")
    if key in FACT_VALUES and fact["value"] not in FACT_VALUES[key]:
        raise Invalid(f"facts.{key}.value: expected one of {', '.join(FACT_VALUES[key])}")
    if fact["value"] is None:
        raise Invalid(f"facts.{key}.value: use status=unknown instead of null")


def validate_snapshot(obj):
    exact(obj, SNAPSHOT_KEYS, "snapshot")
    if obj["schema"] != SNAPSHOT_SCHEMA:
        raise Invalid(f"snapshot: expected schema {SNAPSHOT_SCHEMA}")
    for key in ("environment", "component", "deployed_revision"):
        name(obj[key], f"snapshot.{key}")
    if not isinstance(obj["context"], str) or not CONTEXT.fullmatch(obj["context"]):
        raise Invalid("snapshot.context: invalid context ID")
    parse_time(obj["observed_at"], "snapshot.observed_at")
    source = exact(obj["source"], "kind ref", "snapshot.source")
    name(source["kind"], "snapshot.source.kind")
    text(source["ref"], "snapshot.source.ref")
    facts = obj["facts"]
    if not isinstance(facts, dict):
        raise Invalid("snapshot.facts: expected an object")
    for key, fact in facts.items():
        if not FACT_NAME.fullmatch(key):
            raise Invalid(f"facts.{key}: invalid fact name")
        validate_fact(key, fact)
    # A provider's published contract says nothing about a specific deployment by itself:
    # it must hang off a configuration fact observed for this component.
    for key, fact in facts.items():
        if fact["status"] != "observed" or fact["basis"] != "provider_contract":
            continue
        deps = fact.get("depends_on")
        if not isinstance(deps, list) or not deps:
            raise Invalid(f"facts.{key}: provider_contract facts need depends_on")
        for dep in deps:
            target = facts.get(dep) if isinstance(dep, str) else None
            if not target or target["status"] != "observed" or target["basis"] != "config":
                raise Invalid(f"facts.{key}: depends_on {dep!r} must be an observed config fact")
    return obj


def load_snapshot(path):
    path = Path(path)
    if path.stat().st_size > MAX_SNAPSHOT_BYTES:
        raise Invalid(f"{path}: exceeds 1 MiB")
    return validate_snapshot(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_dict))


def load_target(root, relative):
    obj = exact(json.loads(read_file(root, relative), object_pairs_hook=unique_dict),
                "schema kind rule environment component max_age_seconds checks", "target")
    if obj["schema"] != 1 or obj["kind"] != "runtime_target":
        raise Invalid("target: expected schema=1, kind=runtime_target")
    if not isinstance(obj["rule"], str) or not RULE_ID.fullmatch(obj["rule"]):
        raise Invalid("target.rule: expected RULE-... ID")
    name(obj["environment"], "target.environment")
    name(obj["component"], "target.component")
    if type(obj["max_age_seconds"]) is not int or obj["max_age_seconds"] <= 0:
        raise Invalid("target.max_age_seconds: expected a positive integer")
    checks = obj["checks"]
    if not isinstance(checks, list) or not checks or any(c not in SUPPORTED_CHECKS for c in checks) \
            or len(set(checks)) != len(checks):
        raise Invalid(f"target.checks: expected unique values from {', '.join(SUPPORTED_CHECKS)}")
    return obj


def load_fault_evidence(path):
    """Fault-injection report written by scripts/inject_faults_cloudflare.py (or the simulated harness)."""
    path = Path(path)
    if path.stat().st_size > MAX_FAULT_EVIDENCE_BYTES:
        raise Invalid(f"{path}: exceeds 4 MiB")
    obj = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_dict)
    if not isinstance(obj, dict) or obj.get("schema") != 1 or obj.get("check") != "fault_injection":
        raise Invalid("fault evidence: expected schema=1, check=fault_injection")
    if obj.get("status") not in FAULT_STATUSES:
        raise Invalid(f"fault evidence.status: expected one of {', '.join(FAULT_STATUSES)}")
    if not isinstance(obj.get("rule"), str) or not RULE_ID.fullmatch(obj["rule"]):
        raise Invalid("fault evidence.rule: expected RULE-... ID")
    bounds = obj.get("bounds")
    if not isinstance(bounds, dict) or not isinstance(bounds.get("file"), str):
        raise Invalid("fault evidence.bounds: expected an object with file")
    violations = obj.get("violations")
    if not isinstance(violations, list) or any(not isinstance(v, dict) or not isinstance(v.get("id"), str)
                                               for v in violations):
        raise Invalid("fault evidence.violations: expected a list of {id, ...}")
    if (obj["status"] == "violations") != bool(violations):
        raise Invalid("fault evidence: status and violations disagree")
    if "deployment" not in obj:  # simulated queue: no deployment to bind to
        return obj
    name(obj.get("environment"), "fault evidence.environment")
    deployment = obj["deployment"]
    if not isinstance(deployment, dict):
        raise Invalid("fault evidence.deployment: expected an object")
    name(deployment.get("script_name"), "fault evidence.deployment.script_name")
    versions = deployment.get("versions")
    if not isinstance(versions, list) or len(versions) != 1 or not isinstance(versions[0], dict) \
            or versions[0].get("percentage") != 100:
        raise Invalid("fault evidence.deployment: expected exactly one version at 100%")
    name(versions[0].get("version_id"), "fault evidence.deployment.versions[].version_id")
    parse_time(obj.get("finished_at"), "fault evidence.finished_at")
    outcomes = obj.get("outcomes")
    if not isinstance(outcomes, dict) or any(type(outcomes.get(k)) is not int or outcomes[k] < 0
                                             for k in ("ok", "violation", "incomplete")):
        raise Invalid("fault evidence.outcomes: expected ok/violation/incomplete counts")
    return obj


def fault_problems(evidence, rule, snapshot, bounds, now):
    """Reasons why this fault-injection report says nothing about the snapshot's deployment. Order is fixed."""
    if "deployment" not in evidence:
        return ["模擬キューに対する障害注入で、配備に対する証跡ではない。"]
    deployment = evidence["deployment"]
    problems = []
    if evidence["rule"] != rule["id"]:
        problems.append(f'rule: evidence={evidence["rule"]}, target={rule["id"]}')
    if evidence["environment"] != snapshot["environment"]:
        problems.append(f'environment: evidence={evidence["environment"]}, snapshot={snapshot["environment"]}')
    if deployment["script_name"] != snapshot["component"]:
        problems.append(f'component: evidence={deployment["script_name"]}, snapshot={snapshot["component"]}')
    version = deployment["versions"][0]["version_id"]
    if version != snapshot["deployed_revision"]:
        problems.append(f'deployed_revision: evidence={version}, snapshot={snapshot["deployed_revision"]}')
    current = bounds and {k: bounds[k] for k in ("initial_stock", "messages", "max_faults")}
    if current and {k: evidence["bounds"].get(k) for k in current} != current:
        problems.append(f'bounds: {evidence["bounds"]["file"]} differs from the bounds the evidence ran with')
    if parse_time(evidence["finished_at"], "fault evidence.finished_at") - now > FUTURE_SKEW:
        problems.append("fault evidence finished_at is in the future relative to the evaluation clock")
    return problems


def fault_coverage_problem(evidence, bounds):
    """Check the report's internal completeness, not the authenticity of its observations."""
    if bounds is None:
        return "fault coverage: no validated bounds"
    implementation = evidence.get("implementation")
    points = implementation.get("fault_points") if isinstance(implementation, dict) else None
    if (not isinstance(points, list) or not points
            or any(not isinstance(p, str) or not p.strip() for p in points)
            or len(set(points)) != len(points)):
        return "fault coverage: expected unique non-empty fault points"
    if not isinstance(implementation.get("path"), str) or not implementation["path"] \
            or not isinstance(implementation.get("sha256"), str) \
            or not re.fullmatch(r"[0-9a-f]{64}", implementation["sha256"]):
        return "fault coverage: missing implementation fingerprint"

    stocks = set(bounds["initial_stock"])
    ids = [m["id"] for m in bounds["messages"]]
    max_faults = bounds["max_faults"]
    # For k faults, distribute their lengths across the messages (weak
    # compositions), then choose one fault point for each of the k positions.
    # Count the domain without materializing the Cartesian product.
    expected = len(stocks) * sum(comb(len(ids) + k - 1, k) * len(points) ** k
                                 for k in range(max_faults + 1))
    results = evidence.get("results")
    if (type(evidence.get("runs")) is not int or evidence["runs"] != expected
            or not isinstance(results, list) or len(results) != expected):
        return f"fault coverage: expected {expected} distinct runs and results"
    counts = dict.fromkeys(("ok", "violation", "incomplete"), 0)
    seen = set()
    by_run = {}
    allowed = set(points)
    for result in results:
        if not isinstance(result, dict):
            return "fault coverage: invalid result"
        run, stock, plan, outcome = (result.get(k) for k in ("run", "initial_stock", "plan", "outcome"))
        if (not isinstance(run, str) or not run or run in by_run
                or type(stock) is not int or stock not in stocks
                or not isinstance(plan, dict) or set(plan) != set(ids)
                or not isinstance(outcome, str) or outcome not in counts):
            return "fault coverage: invalid or duplicate run"
        if any(not isinstance(seq, list)
               or any(not isinstance(p, str) or p not in allowed for p in seq)
               for seq in plan.values()) or sum(map(len, plan.values())) > max_faults:
            return "fault coverage: result has an out-of-bounds fault plan"
        key = (stock, tuple(tuple(plan[m]) for m in ids))
        if key in seen:
            return "fault coverage: duplicate fault plan"
        seen.add(key)
        by_run[run] = result
        counts[outcome] += 1
    if counts != evidence["outcomes"]:
        return "fault coverage: outcome counts disagree with results"
    status = ("violations" if counts["violation"] else "incomplete" if counts["incomplete"]
              else "no_violation_within_bounds")
    if evidence["status"] != status:
        return "fault coverage: status disagrees with results"

    # Violations retain one witness per invariant, while incomplete runs
    # retain one summary per run. Bind both to the reported result and plan.
    incomplete = evidence.get("incomplete")
    if not isinstance(incomplete, list):
        return "fault coverage: missing incomplete summaries"
    for kind, summaries in (("violation", evidence["violations"]), ("incomplete", incomplete)):
        keys = set()
        for summary in summaries:
            if not isinstance(summary, dict) or not isinstance(summary.get("run"), str):
                return "fault coverage: invalid outcome summary"
            result = by_run.get(summary["run"])
            key = summary.get("id") if kind == "violation" else summary["run"]
            if (not isinstance(key, str) or not key or key in keys
                    or result is None or result["outcome"] != kind
                    or summary.get("initial_stock") != result["initial_stock"]
                    or summary.get("plan") != result["plan"]):
                return "fault coverage: outcome summary disagrees with results"
            keys.add(key)
        if kind == "incomplete" and len(keys) != counts[kind]:
            return "fault coverage: missing incomplete summary"
        if kind == "violation" and bool(keys) != bool(counts[kind]):
            return "fault coverage: missing violation witness"
    return None


def judge_effect(item, rule, snapshot, evidence, bounds, now, max_age):
    """Replace the unverified effect_once_under_redelivery item using fault-injection evidence."""
    problems = fault_problems(evidence, rule, snapshot, bounds, now)
    if not problems:
        age = now - parse_time(evidence["finished_at"], "fault evidence.finished_at")
        if age > timedelta(seconds=max_age):
            problems.append(f"stale: fault injection finished {int(age.total_seconds())}s ago, policy allows {max_age}s")
    if problems:
        return {**item, "fault_evidence_problems": problems}
    coverage = fault_coverage_problem(evidence, bounds)
    if coverage:
        return {**item, "fault_evidence_problems": [coverage]}
    source = {k: evidence["implementation"][k] for k in ("path", "sha256")}
    scope = {"implementation": source, "deployed_revision": snapshot["deployed_revision"],
             "session": evidence.get("session"), "finished_at": evidence["finished_at"],
             "bounds": evidence["bounds"], "runs": evidence.get("runs"), "outcomes": evidence["outcomes"]}
    effect = [v for v in evidence["violations"] if v["id"] == "at_most_one_effect"]
    others = sorted({v["id"] for v in evidence["violations"]} - {"at_most_one_effect"})
    base = {"id": item["id"], "rule": item["rule"], "fault_injection": scope}
    if others:
        base["other_violations"] = others
    if effect:
        v = effect[0]
        steps = " → ".join(f'{d["message"]}#{d["attempt"]}' + (f'（障害 {d["fault"]}）' if d.get("fault") else
                                                                 f'（{d.get("outcome")}）') for d in v.get("deliveries", []))
        return {**base, "status": "mismatch", "witness": f'{v.get("run")}: 初期在庫 {v.get("initial_stock")}、{steps}。{v.get("reason", "")}',
                "proposal": "重複記録と在庫更新を同じ原子的な境界に置き、コミット後にACKする。修正後に同じ範囲で障害注入をやり直す。"}
    if evidence["status"] != "no_violation_within_bounds" or evidence["outcomes"]["incomplete"]:
        return {**base, "status": "unverified",
                "reason": "障害注入が完了していない実行があり、範囲を網羅していない。"}
    return {**base, "status": "match", "limits": EFFECT_LIMITS}


def evidence_problems(target, rule, snapshot, revision, now):
    """Reasons why this snapshot must not be compared at all. Order is fixed."""
    problems = []
    if snapshot["environment"] != target["environment"]:
        problems.append(f'environment: snapshot={snapshot["environment"]}, target={target["environment"]}')
    if snapshot["component"] != target["component"]:
        problems.append(f'component: snapshot={snapshot["component"]}, target={target["component"]}')
    if snapshot["context"] != rule["context"]:
        problems.append(f'context: snapshot={snapshot["context"]}, rule={rule["context"]}')
    if revision is not None and snapshot["deployed_revision"] != revision:
        problems.append(f'deployed_revision: snapshot={snapshot["deployed_revision"]}, expected={revision}')
    observed = parse_time(snapshot["observed_at"], "snapshot.observed_at")
    age = now - observed
    if age > timedelta(seconds=target["max_age_seconds"]):
        problems.append(f'stale: observed {int(age.total_seconds())}s ago, policy allows {target["max_age_seconds"]}s')
    elif age < -FUTURE_SKEW:
        problems.append("observed_at is in the future relative to the evaluation clock")
    return problems


def located(entry, value):
    return {"value": value, "file": entry.path, "line": entry.line}


def compare_delivery(rule_entry, arch_entry, facts):
    rule = rule_entry.obj
    design, model = arch_entry.obj["delivery"], rule["model"]["delivery"]
    item = {"id": "delivery", "rule": rule["id"],
            "design": located(arch_entry, design), "model": located(rule_entry, model),
            "model_note": "ルール宣言の注釈値。Lean定理が配送履歴を扱うことは検証していない。"}
    fact = facts.get("delivery")
    if fact is None or fact["status"] != "observed":
        item.update(status="unverified", observed=None,
                    reason=fact["reason"] if fact else "スナップショットに delivery の事実がない。")
        return [item]
    item["observed"] = {k: fact[k] for k in ("value", "basis", "evidence") if k in fact}
    if "depends_on" in fact:
        item["observed"]["depends_on"] = [
            {"fact": dep, **{k: facts[dep][k] for k in ("value", "basis", "evidence")}} for dep in fact["depends_on"]]
    observed = fact["value"]
    differences = [f"{label}={value}, observed={observed}"
                   for label, value in (("design", design), ("model", model)) if value != observed]
    items = [item]
    if differences:
        item.update(status="mismatch", differences=differences)
        if observed == "at_least_once":
            item["witness"] = ("在庫2・予約数1で業務ID Aの効果を適用 → ACKが失われる → Aを再受信 → 再度減算し在庫0。"
                               "在庫は非負のままなので「非負」の定理はこの履歴を排除しない。")
            item["proposal"] = ("モデルに業務IDと再配信履歴を導入し、実装では重複記録と減算を同じ原子的な境界に置く。"
                                "設計文書の delivery だけを書き換えても、モデル側の前提が残る限り不一致のまま。")
        else:
            item["witness"] = "設計またはモデルが再配信を想定しているが、観測した配備は単回配送。"
            item["proposal"] = "観測した配送方式を確認し、設計・モデルの前提を実構成と揃える。"
    else:
        item["status"] = "match"
    if observed == "at_least_once" and rule["intent"]["at_most_one_effect"]:
        items.append({"id": "effect_once_under_redelivery", "rule": rule["id"], "status": "unverified",
                      "reason": ("再配信があっても業務効果が1回であることは、設定やプロバイダー契約からは判定できない。"
                                 "ACK前のコミット、重複記録と在庫更新の原子性、再起動後の回復は障害注入と永続化の証拠が必要。"),
                      "proposal": "2回配送しても業務効果が1回であることを別試験で確認する。未実施の対策を確認済みとしない。"})
    return items


COMPARATORS = {"delivery": compare_delivery}


def compare_runtime(project, target, snapshot, now, revision=None, fault_evidence=None, bounds=None):
    rule_entry = project.rules.get(target["rule"])
    if rule_entry is None:
        raise Invalid(f'target.rule: unknown rule {target["rule"]}')
    arch_entry = project.archs[rule_entry.obj["context"]]
    problems = evidence_problems(target, rule_entry.obj, snapshot, revision, now)
    items = []
    for check in target["checks"]:
        if problems:
            items.append({"id": check, "rule": target["rule"], "status": "unverified",
                          "reason": "対象外または期限切れの証跡は比較に使わない。"})
        else:
            items.extend(COMPARATORS[check](rule_entry, arch_entry, snapshot["facts"]))
    if fault_evidence is not None and not problems:
        items = [judge_effect(i, rule_entry.obj, snapshot, fault_evidence, bounds, now, target["max_age_seconds"])
                 if i["id"] == "effect_once_under_redelivery" else i for i in items]
    statuses = {i["status"] for i in items}
    status = "mismatch" if "mismatch" in statuses else "unverified" if "unverified" in statuses else "match"
    return {
        "schema": 1,
        "check": "runtime_conformance",
        "status": status,
        "scope": {
            "rule": target["rule"], "environment": snapshot["environment"],
            "component": snapshot["component"], "deployed_revision": snapshot["deployed_revision"],
            "observed_at": snapshot["observed_at"], "source": snapshot["source"],
            "evaluated_at": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
        "evidence_problems": problems,
        "items": items,
        "limits": "検査した項目と取得した配備リビジョンの範囲での判定。本番リリース許可ではない。",
    }


def compare_files(root, project, target, snapshot, now, revision=None, fault_path=None):
    fault = bounds = None
    if fault_path is not None:
        from .histories import load_bounds
        fault = load_fault_evidence(fault_path)
        rule = project.rules.get(target["rule"])
        if rule is None:
            raise Invalid(f'target.rule: unknown rule {target["rule"]}')
        if fault["rule"] == target["rule"]:
            bounds = load_bounds(root, fault["bounds"]["file"], rule.obj)
    return compare_runtime(project, target, load_snapshot(snapshot), now, revision, fault, bounds)


def refresh_batch(root, project, manifest, now):
    obj = exact(json.loads(read_file(root, manifest), object_pairs_hook=unique_dict),
                "schema targets", "batch manifest")
    entries = obj["targets"]
    if type(obj["schema"]) is not int or obj["schema"] != 1 or not isinstance(entries, list) or not entries:
        raise Invalid("batch manifest: expected schema=1 and a non-empty targets array")

    seen = set()
    results = []
    for index, entry in enumerate(entries):
        result = {"index": index}
        try:
            if not isinstance(entry, dict) or not {"target", "snapshot"} <= entry.keys() or (
                    entry.keys() - {"target", "snapshot", "fault_evidence", "revision"}):
                raise Invalid("expected target, snapshot and optional fault_evidence and revision")
            target_path = checked_path(root, entry["target"]).relative_to(root).as_posix()
            result["target"] = target_path
            target = load_target(root, target_path)
            result.update(environment=target["environment"], component=target["component"], rule=target["rule"])
            identity = target["environment"], target["component"], target["rule"]
            if identity in seen:
                raise Invalid("duplicate environment, component and rule")
            seen.add(identity)
            snapshot = checked_path(root, entry["snapshot"])
            revision = name(entry["revision"], "revision") if "revision" in entry else None
            fault = checked_path(root, entry["fault_evidence"]) if "fault_evidence" in entry else None
            report = compare_files(root, project, target, snapshot, now, revision, fault)
            result.update(status=report["status"], refresh=refresh_plan(report), comparison=report)
        except (Invalid, OSError, ValueError, RecursionError) as exc:
            result.update(status="invalid", error=str(exc))
        results.append(result)
    statuses = {result["status"] for result in results}
    status = next(value for value in ("invalid", "mismatch", "unverified", "match") if value in statuses)
    return {"schema": 1, "check": "runtime_refresh_batch", "status": status,
            "evaluated_at": now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"), "targets": results}


def refresh_plan(report):
    """Only request evidence for unresolved checks, preserving independent mismatches."""
    return [{"check": item["id"],
             "acquire": "fault_injection" if item["id"] == "effect_once_under_redelivery" else "snapshot",
             "reasons": report["evidence_problems"] or item.get("fault_evidence_problems") or [item["reason"]]}
            for item in report["items"] if item["status"] == "unverified"]


def render_text(report):
    s = report["scope"]
    lines = [f'runtime: {s["rule"]} @ {s["environment"]}/{s["component"]} revision={s["deployed_revision"]} '
             f'observed_at={s["observed_at"]} source={s["source"]["kind"]}:{s["source"]["ref"]}']
    lines += [f"  証跡の問題: {p}" for p in report["evidence_problems"]]
    for item in report["items"]:
        lines.append(f'{item["status"].upper():10} {item["id"]}')
        if "design" in item:
            obs = item["observed"]["value"] if item.get("observed") else "(未観測)"
            lines.append(f'  design={item["design"]["value"]} ({item["design"]["file"]}:{item["design"]["line"]}) '
                         f'model={item["model"]["value"]} ({item["model"]["file"]}:{item["model"]["line"]}) observed={obs}')
            if item.get("observed"):
                o = item["observed"]
                lines.append(f'  出所: {o["basis"]}: {o["evidence"]}')
                lines += [f'    前提 {d["fact"]}={json.dumps(d["value"], ensure_ascii=False)} ({d["basis"]}): {d["evidence"]}'
                          for d in o.get("depends_on", [])]
        if "fault_injection" in item:
            f = item["fault_injection"]
            o = f["outcomes"]
            lines.append(f'  障害注入: {f["session"]} revision={f["deployed_revision"]} runs={f["runs"]} '
                         f'ok={o["ok"]} violation={o["violation"]} incomplete={o["incomplete"]} '
                         f'bounds={f["bounds"]["file"]}')
            if f["implementation"]:
                lines.append(f'  実装: {f["implementation"]["path"]} sha256={f["implementation"]["sha256"]}')
        lines += [f"  障害注入の証跡の問題: {p}" for p in item.get("fault_evidence_problems", [])]
        if item.get("other_violations"):
            lines.append(f'  他の不変条件の違反: {", ".join(item["other_violations"])}')
        for key, label in (("reason", "理由"), ("witness", "反例候補"), ("proposal", "修正案"), ("limits", "範囲")):
            if key in item:
                lines.append(f"  {label}: {item[key]}")
    for action in report.get("refresh", []):
        lines.append(f'  再取得: {action["acquire"]} ({action["check"]})')
    lines.append(f'runtime_conformance: {report["status"]}; {report["limits"]}')
    return "\n".join(lines)


def now_from(value):
    if value is None:
        return datetime.now(timezone.utc)
    return parse_time(value, "--now")
