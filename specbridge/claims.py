"""Claim transfer T1 (ADR 0003): compare declared claims with what Lean actually elaborated.

Advisory only. A claim is judged per check; a check this phase cannot perform is reported as
`unverified`, never dropped. Names, hashes and approvals are compared, but none of them is
treated as evidence that the requirement is satisfied.
"""
import hashlib
import json
from pathlib import PurePosixPath

from .core import TABLE_REQ, Invalid, checked_path, exact, load_project, read_file, unique_dict

SCHEMA = "specbridge.claim-transfer/1"
OBSERVATION = "specbridge.lean-observation/1"
MAX_OBSERVATION_BYTES = 4_194_304
CHECKS = ("claim_review", "proof", "pairing", "grid", "boundary", "harness_control")
CLAIM_KEYS = "id rule requirements theorems model_entry oracle_entry allowed_axioms required_checks baseline approval"
CONSTANT_KEYS = {"name", "kind", "module", "type", "type_exact", "axioms", "mentions", "reaches"}
EXIT = {"match": 0, "mismatch": 1, "invalid": 2, "unverified": 3}
LATER = "T2 で実装予定。この段階では実行していない。"


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strings(value, where, *, empty=False):
    if not isinstance(value, list) or (not value and not empty) or any(not isinstance(x, str) or not x for x in value):
        raise Invalid(f"{where}: expected a list of non-empty strings")
    if len(set(value)) != len(value):
        raise Invalid(f"{where}: duplicate entries")
    return value


def entry(root, lean_root, value, where):
    """`path#Constant` under the Lake root, returned as (module, constant)."""
    if not isinstance(value, str) or value.count("#") != 1:
        raise Invalid(f"{where}: expected path#constant")
    path, constant = value.split("#")
    checked_path(root, path)
    rel = PurePosixPath(path)
    if rel.suffix != ".lean" or not rel.is_relative_to(lean_root) or not constant:
        raise Invalid(f"{where}: expected a .lean file under {lean_root}")
    return ".".join(rel.relative_to(lean_root).with_suffix("").parts), constant


def requirement_rows(root, project):
    rows = {}
    for line in read_file(root, project.manifest["requirements"]).splitlines():
        match = TABLE_REQ.match(line)
        if match:
            rows[match[1]] = line.strip()
    return rows


def load_claims(root, relative):
    data = exact(json.loads(read_file(root, relative), object_pairs_hook=unique_dict),
                 "schema lean_root claims", "claim transfer")
    if data["schema"] != SCHEMA:
        raise Invalid(f"expected schema {SCHEMA}")
    if not isinstance(data["lean_root"], str):
        raise Invalid("lean_root must be a path")
    lean_root = PurePosixPath(data["lean_root"])
    if not isinstance(data["claims"], list) or not data["claims"]:
        raise Invalid("claims must be a non-empty list")
    project = load_project(root)
    seen = set()
    for claim in data["claims"]:
        exact(claim, CLAIM_KEYS, "claim")
        if not isinstance(claim["id"], str) or not claim["id"].startswith("CT-") or claim["id"] in seen:
            raise Invalid(f"claim id must be a unique CT-... string: {claim['id']!r}")
        seen.add(claim["id"])
        rule = project.rules.get(claim["rule"]) if isinstance(claim["rule"], str) else None
        if rule is None:
            raise Invalid(f"{claim['id']}: unknown rule {claim['rule']!r}")
        if not set(strings(claim["requirements"], "requirements")) <= set(rule.obj["requirements"]):
            raise Invalid(f"{claim['id']}: requirements must belong to {claim['rule']}")
        strings(claim["theorems"], "theorems")
        strings(claim["allowed_axioms"], "allowed_axioms", empty=True)
        if not set(strings(claim["required_checks"], "required_checks")) <= set(CHECKS):
            raise Invalid(f"{claim['id']}: required_checks must be among {', '.join(CHECKS)}")
        claim["_model"] = entry(root, lean_root, claim["model_entry"], "model_entry")
        claim["_oracle"] = entry(root, lean_root, claim["oracle_entry"], "oracle_entry")
        claim["_rule"] = rule.obj
        if claim["baseline"] is not None:
            base = exact(claim["baseline"], "lean_version requirements declarations", "baseline")
            if not isinstance(base["requirements"], dict) or not isinstance(base["declarations"], dict):
                raise Invalid(f"{claim['id']}: baseline requirements and declarations must be objects")
        if claim["approval"] is not None:
            exact(claim["approval"], "by on baseline_sha256", "approval")
    return project, data


def load_observation(path):
    if path.stat().st_size > MAX_OBSERVATION_BYTES:
        raise Invalid("observation exceeds 4 MiB")
    obs = exact(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_dict),
                "schema lean_version modules constants", "observation")
    if obs["schema"] != OBSERVATION or not isinstance(obs["lean_version"], str):
        raise Invalid(f"expected observation schema {OBSERVATION}")
    strings(obs["modules"], "observation modules")
    if not isinstance(obs["constants"], list):
        raise Invalid("observation constants must be a list")
    constants = {}
    for c in obs["constants"]:
        keys = set(c) if isinstance(c, dict) else set()
        if not CONSTANT_KEYS <= keys <= CONSTANT_KEYS | {"value", "value_exact"}:
            raise Invalid("observation constant: unexpected keys")
        if any(not isinstance(v, str) for k, v in c.items() if k not in ("axioms", "mentions", "reaches")):
            raise Invalid(f"observation constant {c['name']!r}: text fields must be strings")
        for k in ("axioms", "mentions", "reaches"):
            strings(c[k], f"observation {c['name']}.{k}", empty=True)
        if c["name"] in constants:
            raise Invalid(f"observation: duplicate constant {c['name']}")
        constants[c["name"]] = c
    return obs, constants


def snapshot(claim, obs, constants, rows):
    """The reviewable content of a claim as observed now: statements, not names."""
    declarations = {}
    for name in (claim["_model"][1], *claim["theorems"]):
        c = constants.get(name)
        if c is None:
            continue
        d = {"type": c["type"], "type_sha256": sha256(c["type_exact"])}
        if "value_exact" in c:
            d |= {"value": c["value"], "value_sha256": sha256(c["value_exact"])}
        declarations[name] = d
    return {"lean_version": obs["lean_version"],
            "requirements": {r: rows.get(r) for r in claim["requirements"]},
            "declarations": declarations}


def baseline_digest(baseline):
    return sha256(json.dumps(baseline, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def check(id_, findings, *, unverified=()):
    if any(f["severity"] == "mismatch" for f in findings):
        status = "mismatch"
    elif findings or unverified:
        status = "unverified"
    else:
        status = "match"
    return {"id": id_, "status": status, "findings": findings + list(unverified)}


def finding(code, detail, severity="mismatch", **extra):
    return {"code": code, "severity": severity, "detail": detail, **extra}


def review(claim, current):
    base = claim["baseline"]
    if base is None:
        return check("claim_review", [finding("no_baseline", "レビュー済みの命題が記録されていない。", "unverified")])
    if base["lean_version"] != current["lean_version"]:
        return check("claim_review", [finding("comparison_unavailable",
                     f"Lean {base['lean_version']} の記録と {current['lean_version']} の観測は比較しない。", "unverified")])
    out = []
    for req in sorted(set(base["requirements"]) | set(current["requirements"])):
        if base["requirements"].get(req) != current["requirements"].get(req):
            out.append(finding("requirement_changed", f"{req} の規範文が記録と異なる。", "unverified",
                               reviewed=base["requirements"].get(req), observed=current["requirements"].get(req)))
    for name in sorted(set(base["declarations"]) | set(current["declarations"])):
        was, now = base["declarations"].get(name), current["declarations"].get(name)
        if was != now:
            out.append(finding("statement_changed", f"{name} の命題または定義が記録と異なる。", "unverified",
                               reviewed=was, observed=now))
    if out:
        return check("claim_review", out)
    approval = claim["approval"]
    if approval is None:
        return check("claim_review", [finding("unapproved", "記録された命題に承認がない。", "unverified")])
    if approval["baseline_sha256"] != baseline_digest(base):
        return check("claim_review", [finding("approval_stale", "承認は別の記録に対するもので継承しない。", "unverified")])
    return check("claim_review", [])


def proof(claim, obs, constants):
    module, model = claim["_model"]
    out, missing = [], []
    allowed = set(claim["allowed_axioms"])
    for name in claim["theorems"]:
        c = constants.get(name)
        if c is None:
            if module in obs["modules"]:
                out.append(finding("obligation_missing", f"{name} が {module} の観測にない。"))
            else:
                missing.append(finding("not_observed", f"{module} を観測していない。", "unverified"))
            continue
        if c["kind"] != "theorem":
            out.append(finding("not_a_theorem", f"{name} は {c['kind']} であり定理ではない。"))
        extra = sorted(set(c["axioms"]) - allowed)
        if extra:
            out.append(finding("axiom_not_allowed", f"{name} が許可外の公理に依存する: {', '.join(extra)}"))
        if model not in c["mentions"]:
            out.append(finding("theorem_not_about_model", f"{name} の命題が {model} に言及しない。"))
    return check("proof", out, unverified=missing)


def pairing(claim, obs, constants):
    out, pending = [], []
    for role, (module, name) in (("model_entry", claim["_model"]), ("oracle_entry", claim["_oracle"])):
        if module not in obs["modules"]:
            pending.append(finding("not_observed", f"{role}: {module} を観測していない。", "unverified"))
        elif name not in constants:
            out.append(finding("entry_missing", f"{role}: {name} が観測にない。"))
        elif constants[name]["module"] != module:
            out.append(finding("entry_moved", f"{role}: {name} は {constants[name]['module']} にある。"))
    oracle, model = constants.get(claim["_oracle"][1]), claim["_model"][1]
    if oracle is not None and model not in oracle["reaches"]:
        out.append(finding("driver_bypasses_model", f"{claim['_oracle'][1]} は {model} を呼ばない。"))
    refs = claim["_rule"]["refs"]
    pending.append(finding("native_unpaired", f"{refs['c']} と {refs['scala']} の実入口との対応は {LATER}",
                           "unverified"))
    return check("pairing", out, unverified=pending)


def evaluate(root, claims_path, observation_path):
    project, data = load_claims(root, claims_path)
    obs, constants = load_observation(observation_path)
    rows = requirement_rows(root, project)
    results = []
    for claim in data["claims"]:
        current = snapshot(claim, obs, constants, rows)
        done = {"claim_review": review(claim, current), "proof": proof(claim, obs, constants),
                "pairing": pairing(claim, obs, constants)}
        checks = [done.get(c) or check(c, [], unverified=[finding("not_implemented", LATER, "unverified")])
                  for c in claim["required_checks"]]
        statuses = {c["status"] for c in checks}
        results.append({"id": claim["id"], "rule": claim["rule"], "requirements": claim["requirements"],
                        "status": "mismatch" if "mismatch" in statuses else
                                  "unverified" if "unverified" in statuses else "match",
                        "checks": checks, "observed": current})
    statuses = {r["status"] for r in results}
    return {
        "schema": 1, "check": "claim_transfer", "advisory": True,
        "status": "mismatch" if "mismatch" in statuses else "unverified" if "unverified" in statuses else "match",
        "observation": {"lean_version": obs["lean_version"], "modules": obs["modules"]},
        "claims": results,
        "limits": "Lean が展開した命題・参照・公理と記録の照合。命題が要求を表すことは人のレビューに依存し、"
                  "C/Scala 実入口・境界・ハーネスは未検査。",
    }


def baselines(report):
    """New baseline records for a reviewer to inspect and paste; approval stays a separate act."""
    return {r["id"]: {"baseline": r["observed"], "baseline_sha256": baseline_digest(r["observed"])}
            for r in report["claims"]}


def render_text(report):
    lines = []
    for claim in report["claims"]:
        lines.append(f'{claim["id"]} [{claim["rule"]}] {", ".join(claim["requirements"])}: {claim["status"]}')
        for c in claim["checks"]:
            lines.append(f'  {c["id"]}: {c["status"]}')
            for f in c["findings"]:
                lines.append(f'    {f["code"]}: {f["detail"]}')
    lines.append(f'claim_transfer: {report["status"]} (advisory); {report["limits"]}')
    return "\n".join(lines)
