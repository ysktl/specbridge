"""Opt-in, file-level claim review candidates; never approve or run a check.

This extends P2 impact lookup without expanding the v1 approval digest. Only
explicit paths and a supplied dependency graph are known; symbols are not resolved.
"""
from .claims import load_claims
from .impact import dependency_closure, load_graph, normalized


def lookup(root, config, paths, filename, dependencies, revision):
    project, sidecar = load_claims(root, filename, config=config)
    graph = load_graph(root, dependencies, revision)
    declared, hits = {}, {}
    for claim in sidecar["claims"]:
        rule = project.rules[claim["rule"]]
        refs = {stage: normalized(ref.split("#")[0]) for stage, ref in rule.obj["refs"].items()}
        direct = {
            "manifest": config,
            "requirements": project.manifest["requirements"],
            "architecture": project.archs[rule.obj["context"]].path,
            "rule": rule.path,
            "claim_manifest": filename,
            "expectations": claim["boundary_cases"],
            "model_entry": claim["model_entry"].split("#")[0],
            "oracle_entry": claim["oracle_entry"].split("#")[0],
            **refs,
        }
        if dependencies:
            direct["dependencies"] = dependencies
        reasons = [{"file": normalized(path), "role": role}
                   for role, path in sorted(direct.items()) if normalized(path) in paths]
        # Include expectations and the sidecar itself as graph roots: a declared
        # validator or generator dependency must not disappear from review candidates.
        sources = {normalized(path) for path in direct.values()}
        reasons += [{"file": path, "role": "indirect"}
                    for path in sorted((dependency_closure(graph, sources) - sources) & paths)]
        item = {"id": claim["id"], "rule": claim["rule"],
                "requirements": sorted(claim["requirements"]), "reasons": reasons}
        declared[claim["id"]] = item
        if reasons:
            hits[claim["id"]] = item
    return declared, hits


def affected(root, config, paths, filename, *, base, base_config, base_filename,
             dependencies, revision, base_dependencies, base_revision):
    current, hits = lookup(root, config, paths, filename, dependencies, revision)
    if base is not None:
        previous, old_hits = lookup(base, base_config or config, paths, base_filename or filename,
                                    base_dependencies, base_revision)
        for key in old_hits.keys() | hits.keys():
            if key not in current:
                hits[key] = {**old_hits[key], "change": "removed"}
            elif key not in previous:
                hits[key] = {**hits[key], "change": "added"}
            else:
                hits[key] = {**current[key], "change": "retained", "previous": previous[key]}
    return [hits[key] for key in sorted(hits)]
