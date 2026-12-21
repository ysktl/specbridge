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
    parser.add_argument("--fault-evidence", type=Path,
                        help="fault-injection report for the same deployed revision (scripts/inject_faults_cloudflare.py)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        project, target = load_project(root, args.config), runtime.load_target(root, args.target)
        fault = bounds = None
        if args.fault_evidence:
            from .histories import load_bounds
            fault = runtime.load_fault_evidence(args.fault_evidence)
            rule = project.rules.get(target["rule"])
            if rule is None:
                raise Invalid(f'target.rule: unknown rule {target["rule"]}')
            if fault["rule"] == target["rule"]:
                bounds = load_bounds(root, fault["bounds"]["file"], rule.obj)
        report = runtime.compare_runtime(project, target, runtime.load_snapshot(args.snapshot),
                                         runtime.now_from(args.now), args.revision, fault, bounds)
    except ERRORS as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(runtime.render_text(report))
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


COMMANDS = {"compare-runtime": compare_runtime_cmd, "normalize-cloudflare": normalize_cloudflare_cmd,
            "explore-histories": explore_histories_cmd}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] in COMMANDS:
        return COMMANDS[argv[0]](argv[1:])
    return lint(argv)


if __name__ == "__main__":
    sys.exit(main())
