"""Record and compare the declared inputs of previously acquired evidence."""
from hashlib import file_digest
import json
import re

from .core import Invalid, checked_path, exact, load_project, read_file, unique_dict
from .impact import dependency_closure, load_graph, normalized
from .runtime import parse_time, text

MANIFEST = "specbridge.evidence-inputs/1"
REGISTRY = "specbridge.evidence-registry/1"
KEY = ("rule", "environment", "check")
METADATA = ("owner", "source", "version", "expires_at", "conditions", "toolchain")
ENTRY_KEYS = " ".join((*KEY, *METADATA, "files"))


def load_entries(root, filename, schema):
    data = exact(json.loads(read_file(root, filename), object_pairs_hook=unique_dict),
                 "schema entries", filename)
    if data["schema"] != schema or not isinstance(data["entries"], list) or not data["entries"]:
        raise Invalid(f"{filename}: expected {schema} with non-empty entries")
    entries = {}
    for entry in data["entries"]:
        exact(entry, ENTRY_KEYS, filename)
        key = tuple(text(entry[field], field) for field in KEY)
        if key in entries:
            raise Invalid(f"{filename}: duplicate evidence entry {key}")
        for field in ("owner", "source", "version"):
            text(entry[field], field)
        for field in ("conditions", "toolchain"):
            values = entry[field]
            if not isinstance(values, dict) or not values:
                raise Invalid(f"{field}: expected a non-empty object")
            for name, value in values.items():
                text(name, field)
                text(value, field)
        parse_time(entry["expires_at"], "expires_at")
        entries[key] = entry
    return entries


def fingerprint(root, config, manifest, dependencies, revision):
    project = load_project(root, config)
    graph = load_graph(root, dependencies, revision)
    current = load_entries(root, manifest, MANIFEST)
    digests = {}
    for key, entry in current.items():
        rule = project.rules.get(entry["rule"])
        if rule is None:
            raise Invalid(f"unknown rule: {entry['rule']}")
        if not isinstance(entry["files"], list):
            raise Invalid("files: expected a list of extra input paths")
        sources = {normalized(ref.split("#")[0]) for ref in rule.obj["refs"].values()}
        files = dependency_closure(graph, sources | {normalized(path) for path in entry["files"]})
        files.update(normalized(path) for path in (
            config, project.manifest["requirements"], project.archs[rule.obj["context"]].path, rule.path,
        ))
        for path in files - digests.keys():
            with checked_path(root, path).open("rb") as stream:
                digests[path] = file_digest(stream, "sha256").hexdigest()
        current[key] = {**entry, "files": {path: digests[path] for path in sorted(files)}}
    return current


def compare(root, current, registry, now):
    saved = load_entries(root, registry, REGISTRY)
    for entry in saved.values():
        files = entry["files"]
        if not isinstance(files, dict) or not files or any(
            normalized(path) != path or not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
            for path, value in files.items()
        ):
            raise Invalid("registry files: expected canonical paths and SHA-256 digests")

    results = []
    for key in sorted(current.keys() | saved.keys()):
        old, new = saved.get(key), current.get(key)
        reasons = []
        if old is None:
            reasons.append({"code": "missing_evidence"})
        elif new is None:
            reasons.append({"code": "check_removed"})
        else:
            if parse_time(old["expires_at"], "expires_at") <= now:
                reasons.append({"code": "expired", "expires_at": old["expires_at"]})
            for field in METADATA:
                if old[field] != new[field]:
                    reasons.append({"code": "metadata_changed", "field": field})
            old_files, new_files = old["files"], new["files"]
            for path in sorted(old_files.keys() | new_files.keys()):
                if path not in old_files:
                    code = "input_added"
                elif path not in new_files:
                    code = "input_removed"
                elif old_files[path] != new_files[path]:
                    code = "input_changed"
                else:
                    continue
                reasons.append({"code": code, "file": path})
        results.append({**dict(zip(KEY, key)), "status": "stale" if reasons else "reusable", "reasons": reasons})
    return {"schema": 1, "check": "evidence_registry",
            "status": "stale" if any(item["reasons"] for item in results) else "reusable", "entries": results}
