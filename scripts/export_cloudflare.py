"""Read-only export of one Worker's queue consumers and active deployment from the Cloudflare API.

Writes only whitelisted fields (queue names, consumer type/script/settings, deployment ids, times,
version ids and percentages). Credentials, deployment authors, annotations, account IDs and queue
message bodies are never requested or written. Use an API token limited to read permissions,
e.g. "Workers Scripts Read" + "Queues Read". The token is read from CLOUDFLARE_API_TOKEN.

    CLOUDFLARE_API_TOKEN=... python3 scripts/export_cloudflare.py \\
        --account-id <id> --script stock-reserve-worker --environment staging --out export.json
    python3 -m specbridge normalize-cloudflare export.json --context stock > snapshot.json
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.parse
import urllib.request

API = "https://api.cloudflare.com/client/v4"
CONSUMER_SETTINGS = ("batch_size", "max_concurrency", "max_retries", "max_wait_time_ms", "retry_delay")


def get(path, token, query=None):
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
    request = urllib.request.Request(url, method="GET", headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.load(response)
    if not body.get("success"):
        raise RuntimeError(f"GET {path} failed: {[e.get('code') for e in body.get('errors', [])]}")
    return body


def list_queues(account, token, fetch=get):
    queues, page = [], 1
    while True:
        body = fetch(f"/accounts/{account}/queues", token, {"page": page, "per_page": 100})
        queues += body["result"] or []
        info = body.get("result_info") or {}
        if page >= int(info.get("total_pages") or 1):
            return queues
        page += 1


def consumer_script(consumer):
    return consumer.get("script_name") or consumer.get("script")


def whitelist(environment, script, queues, deployments, retrieved_at):
    # Only queues this script consumes: other queue names in the account are not evidence for it.
    queues = [q for q in queues if any(consumer_script(c) == script for c in q.get("consumers") or [])]
    return {
        "schema": "specbridge.cloudflare-export/1",
        "environment": environment,
        "script_name": script,
        "retrieved_at": retrieved_at,
        "queues": [{
            "queue_name": q["queue_name"],
            "consumers": [{
                "type": c.get("type"),
                "script_name": consumer_script(c),
                "dead_letter_queue": c.get("dead_letter_queue", ""),
                "settings": {k: v for k, v in (c.get("settings") or {}).items() if k in CONSUMER_SETTINGS},
            } for c in q.get("consumers") or []],
        } for q in queues],
        "deployments": [{
            "id": d["id"],
            "created_on": d["created_on"],
            "versions": [{"version_id": v["version_id"], "percentage": v["percentage"]} for v in d["versions"]],
        } for d in deployments],
    }


def export(account, script, environment, token, fetch=get, now=None):
    retrieved_at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    queues = list_queues(account, token, fetch)
    deployments = fetch(f"/accounts/{account}/workers/scripts/{urllib.parse.quote(script, safe='')}/deployments",
                        token)["result"]["deployments"]
    return whitelist(environment, script, queues, deployments, retrieved_at)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--script", required=True)
    parser.add_argument("--environment", required=True, help="label of the environment this account/script serves")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        print("CLOUDFLARE_API_TOKEN is not set", file=sys.stderr)
        return 2
    data = export(args.account_id, args.script, args.environment, token)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
