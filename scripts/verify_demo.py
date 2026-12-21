"""Build only this repository's trusted sample; do not execute untrusted target repos."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
POLICY = {"SpecBridge.reserve_sound", "SpecBridge.reserve_complete"}
AXIOMS = {"propext", "Quot.sound"}
PROOF_LINE = re.compile(r"'(SpecBridge\.[A-Za-z_]+)' (?:depends on axioms: \[([^\]]*)\]|does not depend on any axioms)")


def run(argv, *, cwd, timeout=60):
    proc = subprocess.run(argv, cwd=cwd, timeout=timeout, check=True, capture_output=True, text=True)
    return proc.stdout


def audit(log):
    seen = {}
    for name, listed in PROOF_LINE.findall(log):
        if name in seen:
            raise RuntimeError(f"duplicate audit evidence for {name}")
        seen[name] = {x.strip() for x in listed.split(",") if x.strip()}
    if seen.keys() != POLICY:
        raise RuntimeError(f"unexpected proof audit inventory: {seen.keys()}")
    for name, axioms in seen.items():
        if not axioms <= AXIOMS:
            raise RuntimeError(f"{name}: unexpected axioms {axioms - AXIOMS}")


def check_acceptance(text):
    # Deliberately maintained outside Lean/C; detects some shared interpretation mistakes.
    rows = {tuple(row.split()[:2]): row.split()[2] for row in text.splitlines()}
    cases = json.loads((ROOT / "example/docs/acceptance.json").read_text(encoding="utf-8"))
    for stock, request, expected in cases:
        actual = rows.get((str(stock), str(request)))
        if actual != expected:
            raise RuntimeError(f"independent acceptance: {stock}/{request}: expected {expected}, got {actual}")


def prepare_formal(temp, incremental):
    source = ROOT / "example/formal"
    if incremental:
        return source
    return shutil.copytree(source, temp / "formal",
                           ignore=shutil.ignore_patterns(".lake", "lake-manifest.json"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scala-cli-jar", type=Path, help="use java -jar instead of a scala-cli executable")
    p.add_argument("--lean-c-only", action="store_true", help="explicitly omit Scala/Kyo verification")
    p.add_argument("--incremental", action="store_true", help="reuse Lake build outputs in example/formal")
    opts = p.parse_args()
    with TemporaryDirectory(prefix="specbridge-demo-") as tmp:
        temp = Path(tmp)
        formal = prepare_formal(temp, opts.incremental)
        native = temp / ("reserve.exe" if os.name == "nt" else "reserve")
        oracle = temp / "lean-grid.txt"
        build_log = run(["lake", "build"], cwd=formal, timeout=180)
        audit(build_log)
        print("Lean: checked 2 named theorems and their transitive axiom allowlist.", flush=True)
        lean = run(["lake", "exe", "oracle"], cwd=formal)
        check_acceptance(lean)
        print("Lean model matches 5 independently specified acceptance examples.", flush=True)
        oracle.write_text(lean, encoding="utf-8")
        run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-pedantic", "-O2", str(ROOT / "example/native/reserve.c"),
             "-o", str(native)], cwd=temp)
        c_output = run([str(native)], cwd=temp)
        if len(lean.splitlines()) != 289 or c_output != lean:
            raise RuntimeError("Lean/C output mismatch or incomplete grid")
        print("C: all 289 rows match Lean's executable model.", flush=True)
        if opts.lean_c_only:
            print("Scala/Kyo: NOT RUN (explicit --lean-c-only).")
            return
        scala = temp / "Check.scala"
        shutil.copyfile(ROOT / "example/scala/Check.scala", scala)
        cli = ["java", "-jar", str(opts.scala_cli_jar.resolve())] if opts.scala_cli_jar else ["scala-cli"]
        out = run(cli + ["run", "--server=false", str(scala), "--", str(native), str(oracle)],
                  cwd=temp, timeout=300)
        if "Scala/Kyo adapter: 289 cases matched Lean." not in out:
            raise RuntimeError(f"missing Scala/Kyo completion marker: {out}")
        print(out.strip())


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stdout or "", file=sys.stderr)
            print(exc.stderr or "", file=sys.stderr)
        sys.exit(1)
