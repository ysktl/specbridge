"""Compare design, model and observed deployment facts for one rule (runtime snapshot v1)."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from .core import CONTEXT, RULE_ID, Invalid, exact, read_file, unique_dict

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
EXIT = {"match": 0, "mismatch": 1, "unverified": 3}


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
    if not isinstance(checks, list) or not checks or len(set(checks)) != len(checks) \
            or any(c not in SUPPORTED_CHECKS for c in checks):
        raise Invalid(f"target.checks: expected unique values from {', '.join(SUPPORTED_CHECKS)}")
    return obj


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


def compare_runtime(project, target, snapshot, now, revision=None):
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
        for key, label in (("reason", "理由"), ("witness", "反例候補"), ("proposal", "修正案")):
            if key in item:
                lines.append(f"  {label}: {item[key]}")
    lines.append(f'runtime_conformance: {report["status"]}; {report["limits"]}')
    return "\n".join(lines)


def now_from(value):
    if value is None:
        return datetime.now(timezone.utc)
    return parse_time(value, "--now")
