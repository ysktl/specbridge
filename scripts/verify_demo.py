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
sys.path.insert(0, str(ROOT))
from specbridge import boundary, claims  # noqa: E402
CLAIM = "CT-STOCK-FR001"
CASES = "docs/boundary.json"
NATIVE = "native/reserve.c"
POLICY = {"SpecBridge.reserve_sound", "SpecBridge.reserve_complete"}
AXIOMS = {"propext", "Quot.sound"}
BOUNDARY_ERRORS = ("Not found: kyo", "value adapter is not a member of specbridge")
PROOF_LINE = re.compile(r"'(SpecBridge\.[A-Za-z_]+)' (?:depends on axioms: \[([^\]]*)\]|does not depend on any axioms)")


def run(argv, *, cwd, timeout=60):
    proc = subprocess.run(argv, cwd=cwd, timeout=timeout, check=True, capture_output=True, text=True)
    return proc.stdout


def observe(argv, *, cwd, timeout=60):
    """A run whose exit code and output are evidence, not a reason to stop."""
    proc = subprocess.run(argv, cwd=cwd, timeout=timeout, capture_output=True, text=True)
    return {"exit": proc.returncode, "stdout": proc.stdout}


def compile_c(source, out, cwd):
    run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-O2",
         str(source), "-o", str(out)], cwd=cwd)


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
    p.add_argument("--observations", type=Path, help="keep the Lean and native observations in this directory")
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
        compile_c(ROOT / "example" / NATIVE, native, temp)
        c_output = run([str(native)], cwd=temp)
        if len(lean.splitlines()) != 289 or c_output != lean:
            raise RuntimeError("Lean/C output mismatch or incomplete grid")
        print("C: all 289 rows match Lean's executable model.", flush=True)
        evidence = observe_native(formal, temp, native, lean, c_output)
        if opts.lean_c_only:
            print("Scala/Kyo: NOT RUN (explicit --lean-c-only).")
        else:
            cli = ["java", "-jar", str(opts.scala_cli_jar.resolve())] if opts.scala_cli_jar else ["scala-cli"]
            out, cases = verify_scala(cli, temp, native, oracle)
            print(out.strip())
            print(cases["stdout"].strip() or f"Scala/Kyo adapter (cases): exit {cases['exit']}", flush=True)
            evidence["scala"] = {"grid": {"exit": 0, "stdout": out}, "cases": cases}
        report_claims(formal, opts.observations or temp, evidence)


def observe_native(formal, temp, native, lean_grid, c_grid):
    """ADR 0003 T2: run the C and Lean entries on explicit inputs and on known-wrong copies of the C entry.

    Records what happened; judging it is specbridge.boundary's job, so a failed run here is evidence too."""
    example = ROOT / "example"
    data, digest = boundary.load_cases(example, CASES)
    source = (example / NATIVE).read_text(encoding="utf-8")
    files = {}
    for name, text in boundary.inputs(data).items():
        files[name] = temp / f"{name}.txt"
        files[name].write_text(text, encoding="utf-8")
    runs = {"grid.lean": {"exit": 0, "stdout": lean_grid}, "grid.c": {"exit": 0, "stdout": c_grid}}
    for name, path in files.items():
        runs[f"{name}.lean"] = observe(["lake", "exe", "oracle", "cases", str(path)], cwd=formal)
        runs[f"{name}.c"] = observe([str(native), "cases", str(path)], cwd=temp)
    controls = {}
    for control in boundary.CONTROLS:
        text = boundary.control_source(source, control)
        if text is None:
            continue  # reported as control_unappliable; never applied to a guessed location
        variant = temp / f"control-{control}.c"
        variant.write_text(text, encoding="utf-8")
        compile_c(variant, temp / f"control-{control}", temp)
        controls[control] = observe([str(temp / f"control-{control}"), "cases", str(files["cases"])], cwd=temp)
    (temp / "cases-expected.txt").write_text("".join(f"{c[0]} {c[3]}\n" for c in data["cases"]), encoding="utf-8")
    return {"schema": boundary.NATIVE, "claim": CLAIM, "cases_sha256": digest,
            "native_sha256": boundary.sha256(source), "runs": runs, "controls": controls, "scala": None}


def report_claims(formal, out, evidence):
    """ADR 0003 T1/T2, advisory: prints the claim-transfer status without changing this script's verdict."""
    out.mkdir(parents=True, exist_ok=True)
    observation = out / "lean-observation.json"
    observation.write_text(run(["lake", "exe", "claimaudit", "SpecBridge.Reservation", "Oracle"], cwd=formal),
                           encoding="utf-8")
    native = out / "native-observation.json"
    native.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        report = claims.evaluate(ROOT / "example", "docs/claim-transfer.json", observation, native)
    except (OSError, ValueError) as exc:
        print(f"Claim transfer (advisory): invalid input: {exc}", flush=True)
        return
    for claim in report["claims"]:
        summary = ", ".join(f'{c["id"]}={c["status"]}' for c in claim["checks"])
        print(f'Claim transfer (advisory): {claim["id"]} {claim["status"]}: {summary}', flush=True)
        for c in claim["checks"]:
            for f in c["findings"] if c["id"] != "claim_review" else ():
                print(f'  {c["id"]} {f["severity"]} {f["code"]}: {f["detail"]}', flush=True)


def verify_scala(cli, temp, native, oracle):
    """Run the contract alone, prove it cannot reach Kyo or the adapter, then run the adapter on both inputs."""
    scala = shutil.copytree(ROOT / "example/scala", temp / "scala",
                            ignore=shutil.ignore_patterns("target", ".scala-build", ".bsp"))
    run(cli + ["test", "--server=false", "contract"], cwd=scala, timeout=300)
    probe = shutil.copytree(scala / "contract", temp / "probe/contract")
    (probe / "src/main/scala/Probe.scala").write_text(
        "package specbridge.contract\nimport kyo.IO\nimport specbridge.adapter.Check\n", encoding="utf-8")
    # Each import must fail on its own: a Kyo dependency or adapter source added to the
    # contract's classpath (e.g. a new using directive) removes one of these two errors.
    proc = subprocess.run(cli + ["compile", "--server=false", "contract"], cwd=probe.parent,
                          timeout=300, capture_output=True, text=True)
    log = proc.stdout + proc.stderr
    if proc.returncode == 0 or not all(e in log for e in BOUNDARY_ERRORS):
        raise RuntimeError(f"contract boundary probe was not rejected as expected: {log}")
    print("Scala contract: tested alone; importing Kyo or the adapter from it does not compile.", flush=True)
    run(cli + ["test", "--server=false", "contract", "adapter"], cwd=scala, timeout=300)
    out = run(cli + ["run", "--server=false", "contract", "adapter", "--", str(native), str(oracle)],
              cwd=scala, timeout=300)
    if "Scala/Kyo adapter: 289 cases matched Lean." not in out:
        raise RuntimeError(f"missing Scala/Kyo completion marker: {out}")
    cases = observe(cli + ["run", "--server=false", "contract", "adapter", "--", "cases", str(native),
                           str(temp / "cases.txt"), str(temp / "cases-expected.txt")], cwd=scala, timeout=300)
    return out, cases


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        if isinstance(exc, subprocess.CalledProcessError):
            print(exc.stdout or "", file=sys.stderr)
            print(exc.stderr or "", file=sys.stderr)
        sys.exit(1)
