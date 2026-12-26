"""CLI: design lint (default), runtime comparison, and snapshot normalization."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .core import Invalid, analyze, collect, load_project, scan_markdown  # noqa: F401  (public API)

ERRORS = (Invalid, OSError, ValueError, RecursionError)


def lint(argv):
    parser = argparse.ArgumentParser(description="Architecture/specification lint (not a proof/release gate)")
    parser.add_argument("root", type=Path, help="project root")
    parser.add_argument("--config", default="specbridge.json")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        findings = collect(args.root.resolve(strict=True), args.config)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    status = "findings" if findings else "no_known_design_findings"
    if args.format == "json":
        print(json.dumps({"schema": 1, "check": "design_lint", "status": status,
                          "findings": [asdict(f) for f in findings]}, ensure_ascii=False, indent=2))
    else:
        for f in findings:
            print(f"{f.file}:{f.line}: {f.code} {f.rule}: {f.reason}\n  反例候補: {f.witness}\n  提案: {f.proposal}")
        print(f"design_lint: {status}; proof and runtime are not verified here")
    return 1 if findings else 0


def compare_runtime_cmd(argv):
    from . import runtime
    parser = argparse.ArgumentParser(
        prog="specbridge compare-runtime",
        description="Compare design, model and an observed deployment snapshot (not a release gate). "
                    "Exit: 0 match, 1 mismatch, 2 invalid input, 3 unverified.")
    parser.add_argument("root", type=Path, help="project root")
    parser.add_argument("--target", required=True, help="repository-relative runtime target file")
    parser.add_argument("--snapshot", required=True, type=Path, help="runtime snapshot v1 (local file)")
    parser.add_argument("--config", default="specbridge.json")
    parser.add_argument("--revision", help="expected deployed revision; a different snapshot is not compared")
    parser.add_argument("--now", help="evaluation clock (RFC 3339); defaults to the current time")
    parser.add_argument("--refresh-plan", action="store_true", help="list evidence to reacquire")
    parser.add_argument("--fault-evidence", type=Path,
                        help="fault-injection report for the same deployed revision (scripts/inject_faults_cloudflare.py)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        project, target = load_project(root, args.config), runtime.load_target(root, args.target)
        report = runtime.compare_files(root, project, target, args.snapshot, runtime.now_from(args.now),
                                       args.revision, args.fault_evidence)
        if args.refresh_plan:
            report["refresh"] = runtime.refresh_plan(report)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(runtime.render_text(report))
    return runtime.EXIT[report["status"]]


def refresh_runtime_cmd(argv):
    from . import runtime
    parser = argparse.ArgumentParser(prog="specbridge refresh-runtime",
                                     description="Plan evidence refresh for multiple runtime targets.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--manifest", required=True, help="root-relative batch manifest")
    parser.add_argument("--config", default="specbridge.json")
    parser.add_argument("--now", help="evaluation clock (RFC 3339)")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        project = load_project(root, args.config)
        report = runtime.refresh_batch(root, project, args.manifest, runtime.now_from(args.now))
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return runtime.EXIT[report["status"]]


def normalize_cloudflare_cmd(argv):
    from .adapters import cloudflare_queues
    parser = argparse.ArgumentParser(
        prog="specbridge normalize-cloudflare",
        description="Convert a read-only Cloudflare Workers + Queues export into a runtime snapshot v1.")
    parser.add_argument("export", type=Path, help="export written by scripts/export_cloudflare.py")
    parser.add_argument("--context", required=True, help="bounded context the worker implements")
    args = parser.parse_args(argv)
    try:
        snapshot = cloudflare_queues.normalize(cloudflare_queues.load_export(args.export), args.context)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    return 0


def explore_histories_cmd(argv):
    from . import histories
    parser = argparse.ArgumentParser(
        prog="specbridge explore-histories",
        description="Search failure histories (redelivery, lost ACK, crash, replay, concurrency) of the declared "
                    "architecture within bounds. Exit: 0 none within bounds, 1 counterexample, 2 invalid input.")
    parser.add_argument("root", type=Path, help="project root")
    parser.add_argument("--bounds", required=True, help="repository-relative history bounds file")
    parser.add_argument("--config", default="specbridge.json")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        report = histories.explore_histories(load_project(root, args.config), args.bounds, root)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(histories.render_text(report))
    return 1 if report["status"] == "counterexamples" else 0


def impact_cmd(argv):
    from .impact import impact
    parser = argparse.ArgumentParser(prog="specbridge impact",
                                     description="List rules to revisit from declared file dependencies.")
    parser.add_argument("root", type=Path)
    parser.add_argument("--base", type=Path, help="previous project root")
    parser.add_argument("--base-config")
    parser.add_argument("--dependencies", help="dependency graph relative to root")
    parser.add_argument("--revision", help="expected graph revision")
    parser.add_argument("--base-dependencies")
    parser.add_argument("--base-revision")
    parser.add_argument("--claims", help="opt-in claim sidecar relative to root (and base, when given)")
    parser.add_argument("--base-claims", help="previous claim sidecar path; defaults to --claims")
    parser.add_argument("changed", nargs="+", help="changed repository-relative paths")
    parser.add_argument("--config", default="specbridge.json")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        report = impact(args.root.resolve(strict=True), args.config, args.changed,
                        base=args.base.resolve(strict=True) if args.base else None, base_config=args.base_config,
                        dependencies=args.dependencies, revision=args.revision,
                        base_dependencies=args.base_dependencies, base_revision=args.base_revision,
                        claims=args.claims, base_claims=args.base_claims)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["affected"]:
            print(f'{item["rule"]} [{item["context"]}] {", ".join(item["requirements"])}')
            if "change" in item:
                print(f'  {item["change"]}')
            if "previous" in item:
                prior = item["previous"]
                print(f'  base [{prior["context"]}] {", ".join(prior["requirements"])}')
                for reason in prior["reasons"]:
                    print(f'    {reason["role"]}: {reason["file"]}')
            for reason in item["reasons"]:
                print(f'  {reason["role"]}: {reason["file"]}')
        for item in report.get("affected_claims", []):
            print(f'claim {item["id"]} [{item["rule"]}] {", ".join(item["requirements"])} (再確認候補)')
            if "change" in item:
                print(f'  {item["change"]}')
            for side, prefix in ((item, ""), (item.get("previous", {}), "base ")):
                for reason in side.get("reasons", []):
                    print(f'  {prefix}{reason["role"]}: {reason["file"]}')
        for path in report["unmapped"]:
            print(f"unmapped (未評価): {path}")
    return 3 if report["unmapped"] else 0


def deps_cmd(argv):
    from . import deps
    parser = argparse.ArgumentParser(
        prog="specbridge deps",
        description="Build a dependency graph from Make depfiles and Lean sources, or check a registered one. "
                    "Exit: 0 generated or covered, 1 registered graph misses observed edges, 2 invalid input.")
    parser.add_argument("root", type=Path)
    parser.add_argument("depfiles", nargs="+", help="root-relative Make depfiles or Lean sources with --lake")
    parser.add_argument("--revision", required=True, help="revision the build was made from")
    parser.add_argument("--lake", metavar="DIR", help="use Lake in this root-relative directory")
    parser.add_argument("--check", metavar="GRAPH", help="registered graph (root-relative) to compare")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        if not args.check:
            graph, _ = deps.build_graph(root, args.depfiles, args.revision, lake_dir=args.lake)
            print(json.dumps(graph, ensure_ascii=False, indent=2))
            return 0
        report = deps.check(root, args.depfiles, args.revision, args.check, lake_dir=args.lake)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for edge in report["missing"]:
            print(f'missing: {edge["source"]} -> {edge["dependency"]}')
        for edge in report["unobserved"]:
            print(f'unobserved: {edge["source"]} -> {edge["dependency"]}')
        print(f'dependencies: {report["status"]}; {len(report["sources"])} sources observed, '
              f'{report["external"]} files outside the project ignored')
    return 1 if report["missing"] else 0


def evidence_cmd(argv):
    from . import evidence
    from .runtime import now_from

    parser = argparse.ArgumentParser(prog="specbridge evidence")
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("record", "check"):
        command = commands.add_parser(mode)
        command.add_argument("root", type=Path)
        command.add_argument("--manifest", required=True, help="root-relative evidence input manifest")
        command.add_argument("--config", default="specbridge.json")
        command.add_argument("--dependencies", help="root-relative dependency graph")
        command.add_argument("--revision", help="revision of the dependency graph")
        if mode == "check":
            command.add_argument("--registry", required=True, help="root-relative recorded evidence registry")
            command.add_argument("--now", help="evaluation clock (RFC 3339)")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        current = evidence.fingerprint(root, args.config, args.manifest, args.dependencies, args.revision)
        if args.mode == "record":
            report = {"schema": evidence.REGISTRY, "entries": [current[key] for key in sorted(current)]}
        else:
            report = evidence.compare(root, current, args.registry, now_from(args.now))
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 3 if report.get("status") == "stale" else 0


def claims_cmd(argv):
    from . import claims
    parser = argparse.ArgumentParser(
        prog="specbridge claims",
        description="Advisory claim-transfer report (ADR 0003 T1/T2): declared claims against Lean's observed "
                    "statements and, if given, the C/Scala entries' observed answers. Exit: 0 match, 1 mismatch, 2 invalid input, 3 unverified.")
    parser.add_argument("root", type=Path, help="project root")
    parser.add_argument("--observation", required=True, type=Path,
                        help="output of `lake exe claimaudit MODULE...` (local file)")
    parser.add_argument("--native-observation", type=Path,
                        help="native observation written by scripts/verify_demo.py (local file)")
    parser.add_argument("--claims", default="docs/claim-transfer.json", help="root-relative claim sidecar")
    parser.add_argument("--baseline", action="store_true",
                        help="print the observed statements as new baselines for review (does not approve)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        report = claims.evaluate(args.root.resolve(strict=True), args.claims, args.observation.resolve(strict=True),
                                 args.native_observation and args.native_observation.resolve(strict=True))
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.baseline:
        print(json.dumps(claims.baselines(report), ensure_ascii=False, indent=2))
        return 0
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(claims.render_text(report))
    return claims.EXIT[report["status"]]


COMMANDS = {"deps": deps_cmd, "claims": claims_cmd, "impact": impact_cmd, "evidence": evidence_cmd,
            "compare-runtime": compare_runtime_cmd,
            "refresh-runtime": refresh_runtime_cmd, "normalize-cloudflare": normalize_cloudflare_cmd,
            "explore-histories": explore_histories_cmd}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in COMMANDS:
        return COMMANDS[argv[0]](argv[1:])
    return lint(argv)


if __name__ == "__main__":
    sys.exit(main())
