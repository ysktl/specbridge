"""Claim transfer T1/T2 (ADR 0003): compare declared claims with what Lean elaborated and the entries did.

Advisory only. A claim is judged per check; a check this phase cannot perform is reported as
`unverified`, never dropped. Names, hashes and approvals are compared, but none of them is
treated as evidence that the requirement is satisfied.
"""
from datetime import date
import hashlib
import json
from pathlib import PurePosixPath
import re

from . import boundary
from .core import TABLE_REQ, Invalid, checked_path, exact, load_project, read_file, unique_dict

SCHEMA = "specbridge.claim-transfer/1"
OBSERVATION = "specbridge.lean-observation/1"
MAX_OBSERVATION_BYTES = 4_194_304
CHECKS = ("claim_review", "proof", "pairing", "grid", "boundary", "harness_control")
CLAIM_KEYS = ("id rule requirements theorems model_entry oracle_entry boundary_cases allowed_axioms required_checks "
              "baseline approval")
CONSTANT_KEYS = {"name", "kind", "module", "type", "type_exact", "axioms", "mentions", "reaches"}
EXIT = {"match": 0, "mismatch": 1, "invalid": 2, "unverified": 3}
NOT_OBSERVED = "C/Scala の実入口の観測（--native-observation）がない。"


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strings(value, where, *, empty=False):
    if not isinstance(value, list) or (not value and not empty) or any(not isinstance(x, str) or not x for x in value):
        raise Invalid(f"{where}: expected a list of non-empty strings")
    if len(set(value)) != len(value):
        raise Invalid(f"{where}: duplicate entries")
    return value


def validate_approval(approval):
    """Validate the v1 review record, not the reviewer's identity or authority.

    Keep format validation separate from review(), which binds an approval to the
    observed baseline. New approval semantics need an explicit schema revision.
    """
    if approval is None:
        return
    exact(approval, "by on baseline_sha256", "approval")
    if not isinstance(approval["by"], str) or not approval["by"].strip():
        raise Invalid("approval.by must be a non-empty reviewer name")
    on = approval["on"]
    if not isinstance(on, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", on):
        raise Invalid("approval.on must be a calendar date in YYYY-MM-DD format")
    try:
        date.fromisoformat(on)
    except ValueError as exc:
        raise Invalid("approval.on must be a valid calendar date") from exc
    digest = approval["baseline_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise Invalid("approval.baseline_sha256 must be 64 lowercase hexadecimal characters")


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


def load_claims(root, relative, *, config="specbridge.json"):
    data = exact(json.loads(read_file(root, relative), object_pairs_hook=unique_dict),
                 "schema lean_root claims", "claim transfer")
    if data["schema"] != SCHEMA:
        raise Invalid(f"expected schema {SCHEMA}")
    if not isinstance(data["lean_root"], str):
        raise Invalid("lean_root must be a path")
    lean_root = PurePosixPath(data["lean_root"])
    if not isinstance(data["claims"], list) or not data["claims"]:
        raise Invalid("claims must be a non-empty list")
    project = load_project(root, config)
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
        if not isinstance(claim["boundary_cases"], str):
            raise Invalid(f"{claim['id']}: boundary_cases must be a path")
        checked_path(root, claim["boundary_cases"])
        native = rule.obj["refs"].get("c")
        if not isinstance(native, str) or native.count("#") != 1:
            raise Invalid(f"{claim['id']}: {claim['rule']} has no C entry path#function")
        claim["_native"] = native.split("#")[0]
        checked_path(root, claim["_native"])
        if claim["baseline"] is not None:
            base = exact(claim["baseline"], "lean_version requirements declarations expectations", "baseline")
            if any(not isinstance(base[k], dict) for k in ("requirements", "declarations", "expectations")):
                raise Invalid(f"{claim['id']}: baseline requirements, declarations and expectations must be objects")
        validate_approval(claim["approval"])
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


def snapshot(root, claim, obs, constants, rows):
    """The reviewable content of a claim as observed now: statements and expectations, not names."""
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
            "declarations": declarations,
            "expectations": {claim["boundary_cases"]: sha256(read_file(root, claim["boundary_cases"]))}}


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
    for path in sorted(set(base["expectations"]) | set(current["expectations"])):
        if base["expectations"].get(path) != current["expectations"].get(path):
            out.append(finding("expectations_changed", f"{path} の独立期待値が記録と異なる。", "unverified",
                               reviewed=base["expectations"].get(path), observed=current["expectations"].get(path)))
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


def pairing(claim, obs, constants, native):
    """`native` is boundary.evaluate's pairing findings for the C/Scala entries, or None if not observed."""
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
    if native is None:
        refs = claim["_rule"]["refs"]
        pending.append(finding("native_unpaired", f"{refs['c']} と {refs['scala']}: {NOT_OBSERVED}", "unverified"))
    else:
        out += [f for f in native if f["severity"] == "mismatch"]
        pending += [f for f in native if f["severity"] != "mismatch"]
    return check("pairing", out, unverified=pending)


def evaluate(root, claims_path, observation_path, native_path=None):
    project, data = load_claims(root, claims_path)
    obs, constants = load_observation(observation_path)
    native_obs = boundary.load_native(native_path) if native_path is not None else None
    if native_obs is not None and native_obs["claim"] not in {c["id"] for c in data["claims"]}:
        raise Invalid(f"native observation is for unknown claim {native_obs['claim']!r}")
    rows = requirement_rows(root, project)
    results = []
    for claim in data["claims"]:
        current = snapshot(root, claim, obs, constants, rows)
        native, observed = None, {}
        if native_obs is not None and native_obs["claim"] == claim["id"]:
            observed, native = boundary.evaluate(root, claim["_native"], claim["boundary_cases"], native_obs)
        done = {"claim_review": review(claim, current), "proof": proof(claim, obs, constants),
                "pairing": pairing(claim, obs, constants, native), **observed}
        checks = [done.get(c) or check(c, [], unverified=[finding("not_observed", NOT_OBSERVED, "unverified")])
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
        "native": None if native_obs is None else {"claim": native_obs["claim"]},
        "limits": "Lean が展開した命題・参照・公理と記録の照合、および固定した有限入力での C/Lean/Scala 入口の観測。"
                  "命題と独立期待値が要求を表すことは人のレビューに依存し、有限入力の一致は全入力での一致を示さない。",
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
