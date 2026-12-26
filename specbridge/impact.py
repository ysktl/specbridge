"""Reverse lookup of declared file dependencies across two project trees."""
import json
from pathlib import Path

from .core import Invalid, checked_path, exact, load_project, read_file, unique_dict


def normalized(name):
    if not isinstance(name, str) or "\\" in name or "\0" in name:
        raise Invalid(f"unsafe path: {name}")
    path = Path(name)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise Invalid(f"unsafe path: {name}")
    return path.as_posix()


def load_graph(root, filename, revision):
    if not filename:
        if revision is not None:
            raise Invalid("revision requires a dependency file")
        return {}
    data = exact(json.loads(read_file(root, filename), object_pairs_hook=unique_dict),
                 "schema revision dependencies", "dependency graph")
    if type(data["schema"]) is not int or data["schema"] != 1 or not isinstance(data["dependencies"], dict):
        raise Invalid("expected dependency graph schema 1 and dependencies object")
    if not revision or data["revision"] != revision:
        raise Invalid("dependency graph requires a matching revision")
    graph = {}
    for source, inputs in data["dependencies"].items():
        source = normalized(source)
        if source in graph or not isinstance(inputs, list):
            raise Invalid(f"duplicate source or invalid dependency list: {source}")
        checked_path(root, source)
        graph[source] = {normalized(name) for name in inputs}
        for name in graph[source]:
            checked_path(root, name)
    return graph


def dependency_closure(graph, sources):
    seen = set(sources)
    pending = list(seen)
    while pending:
        for child in graph.get(pending.pop(), ()):
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return seen


def lookup(root, config, paths, filename, revision):
    project = load_project(root, config)
    graph = load_graph(root, filename, revision)
    hits = {}
    for rule_id, rule in sorted(project.rules.items()):
        obj = rule.obj
        refs = {stage: normalized(ref.split("#")[0]) for stage, ref in obj["refs"].items()}
        dependencies = {
            "manifest": config,
            "requirements": project.manifest["requirements"],
            "architecture": project.archs[obj["context"]].path,
            "rule": rule.path,
            **refs,
        }
        if filename:
            dependencies["dependencies"] = filename
        reasons = []
        for role, name in sorted(dependencies.items()):
            path = normalized(name)
            if path in paths:
                reasons.append({"file": path, "role": role})
        seen = dependency_closure(graph, refs.values())
        for path in sorted((seen - set(refs.values())) & paths):
            reasons.append({"file": path, "role": "indirect"})
        if reasons:
            hits[rule_id] = {"rule": rule_id, "context": obj["context"],
                             "requirements": sorted(obj["requirements"]), "reasons": reasons}
    return project, hits


def impact(root, config, changed, *, base=None, base_config=None, dependencies=None,
           revision=None, base_dependencies=None, base_revision=None, claims=None, base_claims=None):
    if base_claims is not None and (base is None or claims is None):
        raise Invalid("base claims require --base and --claims")
    paths = {normalized(name) for name in changed}
    current, hits = lookup(root, config, paths, dependencies, revision)
    if base is not None:
        previous, old_hits = lookup(base, base_config or config, paths, base_dependencies, base_revision)
        for key in old_hits.keys() | hits.keys():
            old = old_hits.get(key)
            if key not in current.rules:
                hits[key] = {**old, "change": "removed"}
            elif key not in previous.rules:
                hits[key]["change"] = "added"
            else:
                rule = current.rules[key].obj
                prior = previous.rules[key].obj
                item = hits.setdefault(key, {"rule": key, "context": rule["context"],
                                             "requirements": sorted(rule["requirements"]), "reasons": []})
                item["change"] = "retained"
                item["previous"] = {"context": prior["context"], "requirements": sorted(prior["requirements"]),
                                    "reasons": old["reasons"] if old else []}
    elif any(value is not None for value in (base_config, base_dependencies, base_revision)):
        raise Invalid("base options require --base")
    claim_results = None
    if claims is not None:
        from .claim_impact import affected
        claim_results = affected(root, config, paths, claims, base=base, base_config=base_config,
                                 base_filename=base_claims, dependencies=dependencies, revision=revision,
                                 base_dependencies=base_dependencies, base_revision=base_revision)
    matched = {r["file"] for item in hits.values() for side in (item, item.get("previous", {}))
               for r in side.get("reasons", [])}
    if claim_results is not None:
        matched.update(r["file"] for item in claim_results for side in (item, item.get("previous", {}))
                       for r in side.get("reasons", []))
    report = {"schema": 1, "check": "impact", "affected": [hits[k] for k in sorted(hits)],
              "unmapped": sorted(paths - matched)}
    if claim_results is not None:
        report["affected_claims"] = claim_results
    return report
