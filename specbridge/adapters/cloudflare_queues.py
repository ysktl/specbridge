"""Normalize a read-only Cloudflare Workers + Queues export into a runtime snapshot v1.

The export holds only whitelisted fields (see scripts/export_cloudflare.py). This module does no
network access, so CI can replay an export without cloud credentials.
"""
import json
from pathlib import Path

from ..core import Invalid, exact, unique_dict
from ..runtime import SNAPSHOT_SCHEMA, name, parse_time, validate_snapshot

EXPORT_SCHEMA = "specbridge.cloudflare-export/1"
ADAPTER = "cloudflare-workers-queues/1"
DELIVERY_CONTRACT = "https://developers.cloudflare.com/queues/reference/delivery-guarantees/"
UNKNOWN_FROM_CONFIG = {
    "acknowledgement": "設定からは、アプリがACKより先にコミットしたかを判定できない。",
    "dedup": "設定からは、重複記録と在庫更新が原子的かを判定できない。",
    "recovery": "設定からは、再起動後に受理済みの予約を回復できるかを判定できない。",
}


def active_revision(deployments):
    if not isinstance(deployments, list) or not deployments:
        raise Invalid("export.deployments: no deployment recorded for the script")
    for d in deployments:
        exact(d, "id created_on versions", "export.deployments[]")
        parse_time(d["created_on"], "export.deployments[].created_on")
    latest = max(deployments, key=lambda d: parse_time(d["created_on"], "created_on"))
    versions = latest["versions"]
    if not isinstance(versions, list) or len(versions) != 1 or versions[0].get("percentage") != 100:
        raise Invalid("export: the active deployment splits traffic across versions; "
                      "v0.2 compares a single deployed revision only")
    return name(versions[0].get("version_id"), "export.deployments[].versions[].version_id")


def consumers_for(queues, script):
    if not isinstance(queues, list):
        raise Invalid("export.queues: expected a list")
    found = []
    for q in queues:
        exact(q, "queue_name consumers", "export.queues[]")
        if not isinstance(q["consumers"], list):
            raise Invalid("export.queues[].consumers: expected a list")
        for c in q["consumers"]:
            if not isinstance(c, dict):
                raise Invalid("export.queues[].consumers[]: expected an object")
            if c.get("type") == "worker" and c.get("script_name") == script:
                found.append(name(q["queue_name"], "export.queues[].queue_name"))
    return sorted(set(found))


def normalize(export, context):
    exact(export, "schema environment script_name retrieved_at queues deployments", "export")
    if export["schema"] != EXPORT_SCHEMA:
        raise Invalid(f"export: expected schema {EXPORT_SCHEMA}")
    environment = name(export["environment"], "export.environment")
    script = name(export["script_name"], "export.script_name")
    parse_time(export["retrieved_at"], "export.retrieved_at")
    revision = active_revision(export["deployments"])
    queues = consumers_for(export["queues"], script)
    facts = {}
    if queues:
        facts["queue_consumer"] = {
            "status": "observed", "value": queues, "basis": "config",
            "evidence": f"Queues API: worker consumer script_name={script} on queue(s) {', '.join(queues)}",
        }
        facts["delivery"] = {
            "status": "observed", "value": "at_least_once", "basis": "provider_contract",
            "evidence": DELIVERY_CONTRACT, "depends_on": ["queue_consumer"],
        }
    else:
        facts["delivery"] = {"status": "unknown",
                             "reason": f"{script} にキューのconsumerが結びついていない。配送方式を設定から特定できない。"}
    for key, reason in UNKNOWN_FROM_CONFIG.items():
        facts[key] = {"status": "unknown", "reason": reason}
    return validate_snapshot({
        "schema": SNAPSHOT_SCHEMA,
        "environment": environment,
        "context": context,
        "component": script,
        "deployed_revision": revision,
        "observed_at": export["retrieved_at"],
        "source": {"kind": ADAPTER, "ref": f"Cloudflare API export of {script} ({environment})"},
        "facts": facts,
    })


def load_export(path):
    path = Path(path)
    if path.stat().st_size > 1_048_576:
        raise Invalid(f"{path}: exceeds 1 MiB")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_dict)
