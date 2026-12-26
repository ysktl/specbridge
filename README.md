# SpecBridge v0.3.0.dev0

English · [日本語](README.ja.md)

## First draft

| Module | Expression | Tool | Responsibility |
| --- | --- | --- | --- |
| Requirements | Direct instructions | Markdown | Human |
| Domain rules | Modularized responsibilities<br>Clearly separated dependencies | Lean 4 | Human → AI |
| Execution and interpretation (errors) | Track effects with intersection types | Scala 3 (Kyo) | AI |

**An open-source starter for detecting inconsistencies in large design documents and tracking Lean 4 proofs separately from C and Scala 3 (Kyo) evidence.** A successful Lean build does not eliminate misunderstood requirements or missing assumptions about the execution environment. SpecBridge checks this gap first. It is neither an automatic prover for natural language nor a general-purpose code generator.

## Quick start

Python 3.11 or later is required. Design linting depends only on the standard library and does not execute the target project's code.

```sh
python3 -m unittest discover -s tests -v

# Reference design with no intentional inconsistencies. Exit 0 applies only to design linting.
python3 -m specbridge example

# Change only the assumed architecture, keeping the requirements, Lean, C, and Scala the same. Expect exit 1.
python3 -m specbridge example --config specbridge-drift.json --format json
```

Exit codes: 0 = no known design differences, 1 = findings, 2 = invalid or unsupported input. Exit 0 does not mean “proved” or “production-ready.” JSON output uses `schema: 1`. Diagnostics contain `code`, `rule`, `file`, `line`, `reason`, `witness`, and `proposal`; reporting does not modify source files.

| Detected difference | Example |
| --- | --- |
| Delivery and duplicate handling | A theorem assumes single delivery, but the queue redelivers and no business ID is recorded atomically. |
| ACK, commit, and recovery order | A crash after a successful response but before commit is outside the model; journal replay duplicates an effect. |
| Concurrency and update atomicity | Multiple workers replace a serial model while reads and updates remain separate operations. |
| Numeric bounds and requirements | A declared C or model limit is narrower than the required range. |
| Traceability | No rule connects to a requirement ID. A nonexistent linked path is invalid input. |

### Find rules related to changed files

```sh
python3 -m specbridge impact example native/reserve.c
```

This displays inventory reservation rule `RULE-STOCK-001`, related requirements `FR-001` and `FR-002`, and the types of references. Multiple paths and `--format json` are supported. Use `--base OLD_ROOT` to track deletions and renames, and `--dependencies deps.json --revision REV` to follow registered indirect dependencies. Undeclared paths are unevaluated (exit 3). The `deps` command can generate dependency lists from C, Lean, and Scala build information; `--check` detects omissions (exit 1). See the [change impact specification](docs/specs/impact-v1.md) for its scope.

Record conditions for reusing collected evidence with `evidence record` and check them with `evidence check`. Expiration and input or toolchain changes can be checked per rule, environment, and check. See the [evidence registry specification](docs/specs/evidence-registry-v1.md).

### Compare deployment facts (v0.2 preview)

Compare design documents and Lean assumptions independently with facts collected from a deployment. Results are reported separately from design linting.

```sh
# Deployment with redelivery (a normalized Cloudflare Queues export fixture). Expect exit 1.
python3 -m specbridge compare-runtime example --target runtime/stock-staging.json \
  --snapshot tests/fixtures/runtime/snapshot-redelivery.json --now 2026-12-21T00:00:00Z

# Read-only export → snapshot (no network connection)
python3 -m specbridge normalize-cloudflare tests/fixtures/runtime/cloudflare-export.json --context stock
```

Exit codes: 0 = consistent within the observed scope, 1 = mismatch, 2 = invalid input, 3 = unevaluated (missing or expired facts, or wrong environment or revision). Updating only the Markdown design to match the deployment leaves a mismatch if the Lean model still declares single delivery. Even after updating both, “one effect on redelivery” remains unevaluated. See [Runtime snapshot v1](docs/specs/runtime-snapshot-v1.md). This was also checked against one read-only export from a staging deployment (Cloudflare Workers + Queues). Evidence is in [example/runtime/evidence/](example/runtime/evidence/); pass its recording time to `--now` to reproduce the result. Passing fault-injection evidence from the same deployment revision via `--fault-evidence` evaluates “one effect on redelivery” against that evidence (consistent within scope in staging).

`compare-runtime --refresh-plan` shows the evidence needed for unevaluated items. The deployment target's validity period also applies to the fault injection end time.

### Explore failure histories (v0.3 preview)

Map declared architecture values to a state machine and exhaustively explore bounded histories including redelivery, lost ACKs, crashes, lease expiry, journal replay, and concurrency. The command reports a shortest counterexample for each `intent` invariant.

```sh
python3 -m specbridge explore-histories example --bounds histories/stock.json                                # exit 0
python3 -m specbridge explore-histories example --bounds histories/stock.json --config specbridge-drift.json   # exit 1
```

Run `python3 scripts/inject_faults.py` to inject faults in the same scope (crash points and lost ACKs) into a real reference worker process using SQLite and one transaction for duplicate recording and subtraction. Exit codes: 0 = no counterexample within bounds, 1 = counterexample found, 2 = invalid input. In staging (Cloudflare Queues + D1), `scripts/inject_faults_cloudflare.py` sends faults in the same scope through a real queue; evidence is in [example/histories/evidence/](example/histories/evidence/). Tests confirm that findings agree with design lint rules `ARCH001`–`ARCH004` for all 96 combinations of architecture values. See [Failure histories v1](docs/specs/failure-histories-v1.md).

Use `refresh-runtime ROOT --manifest PATH` to check evidence expiration across environments in one batch. See [deployment snapshots](docs/specs/runtime-snapshot-v1.md#複数環境の一括実行) for the input format.

### Trace Lean → C → Scala/Kyo

The demo targets Linux. The Lean 4 version is specified in `example/formal/lean-toolchain`. A C11 compiler, JDK 21, and Scala CLI are required. Dependency versions are pinned in `example/scala/*/project.scala` and `example/scala/build.sbt`.

```sh
python3 scripts/verify_demo.py
# If Scala CLI was downloaded as a JAR
python3 scripts/verify_demo.py --scala-cli-jar /path/to/scala-cli.jar
# Explicit reduced mode without Scala/Kyo
python3 scripts/verify_demo.py --lean-c-only
```

1. Build two theorems in an independent Lake project. Audit their transitive axioms, rejecting `sorryAx` and custom axioms.
2. Compare **five acceptance examples not generated from Lean** with the executable model.
3. Run Lean as an oracle and compare C output for all 289 combinations of stock and request quantities from 0 to 16.
4. Test the Scala `contract` module (protocol decoder and typed results; no Kyo) on its own, and confirm that importing Kyo or the adapter from it does not compile.
5. Have the Kyo `adapter` launch the same C binary as a separate process with a timeout and output budget, and compare every row with Lean; then run it on the 24 independent cases and compare with their expected answers. Unusable output is `unverified` (exit 3), never a rejection or a match.

At the end the script also prints an advisory claim-transfer report ([ADR 0003](docs/adr/ADR_0003_claim-transfer-and-trust-boundary.md), T1/T2). It does not change the script's exit code. For T2 the script also runs the C and Lean entries on explicit inputs: the 24 cases in `example/docs/boundary.json`, written from FR-001 and not generated from Lean or C, and 256 inputs from a fixed seed, run twice in different orders. It also runs three copies of the C entry with known-wrong bodies. `--observations DIR` keeps what was run, and the report can then be produced on its own:

```sh
python3 scripts/verify_demo.py --observations /tmp/specbridge-obs
python3 -m specbridge claims example --observation /tmp/specbridge-obs/lean-observation.json \
  --native-observation /tmp/specbridge-obs/native-observation.json   # exit 3 until a reviewer approves
```

`claimaudit` (`lake exe claimaudit SpecBridge.Reservation Oracle`) prints what Lean actually elaborated: each statement, each definition body, transitive axioms, and which package constants a statement mentions or a driver reaches. `specbridge claims` compares that with `example/docs/claim-transfer.json`. A changed statement, model body, requirement row, or expectations file means the claim must be reviewed again; an earlier approval is not carried over. A missing theorem, an axiom outside the allowlist, a theorem about another definition, or an oracle that does not call the model is a `mismatch`.

See [Claim transfer v1](docs/specs/claim-transfer-v1.md) (Japanese) for the agreed expectations, human approval scope, update procedure, and incremental extension policy. Approval reviews the baseline content; it does not approve the entire verification policy or a release. Use `specbridge impact example --claims docs/claim-transfer.json -- docs/boundary.json` to list claim-level review candidates ([impact contract](docs/specs/impact-v1.md)).

With `--native-observation`, it also judges the entries. `boundary` compares each entry's answers with the independent expectations, and Lean with C on the seeded inputs. A value that is not a canonical uint32 decimal must be `invalid` in C, never a rejection; Lean, whose input is `Nat`, is not held to that representation. `harness_control` checks two things: a known-wrong `reserve` body must change C's answers (proving the driver calls it), and each wrong body must be seen by the expectations. If the harness fails, `grid` and `boundary` become `unverified` and keep their findings. Unusable output is `unverified`, never a rejection. Without the native observation, those checks are `unverified`.

This is execution comparison over a finite domain. It does not prove general C correctness, FFI safety, or distributed worker durability. The demo deliberately separates the provable pure computation core from boundaries requiring separate operational evidence.

## Relationship to docs-template

- Manage FR/NFR IDs and acceptance criteria in `requirements.md` from [docs-template Large](https://github.com/ysktl/docs-template/tree/main/large). The tool reads the first column of existing template tables or headings beginning with an ID.
- Manage declarations in `architecture.md`, rules in `docs/rules/`, and evidence in `traceability.md` separately. Put implementation details in `docs/specs/` and design decisions in `docs/adr/`.
- As in the original idea document, make `formal/` an independent Lake project and connect stable IDs to Lean theorems, C functions, and Scala entry points. The CLI currently checks only that referenced **files exist**. General symbol lookup is not implemented; only the demo's two theorems receive a separate audit.
- `example/` is a minimal example ready to adopt; it does not replace the full Large template.

[Design and production roadmap](docs/architecture.md) · [Input contract and diagnostics](docs/specs/contract-v1.md) · [Deployment snapshots](docs/specs/runtime-snapshot-v1.md) · [Failure histories](docs/specs/failure-histories-v1.md) · [ADR](docs/adr/ADR_0001_separate-evidence.md)

## Non-goals and adoption notes

- The tool does not guarantee complete semantic understanding or automatic code generation from Markdown. Design linting is limited to **structured, declared facts** and built-in rules; anything outside that scope is unevaluated.
- Running deployments are handled only through snapshots normalized from read-only exports (one Cloudflare Workers + Queues adapter, comparing delivery mode only). Change-impact candidates can be calculated, but skipping checks based on them, notifying owners, enforcing reviews, and SARIF are not implemented.
- `scripts/verify_demo.py` is specific to the bundled example. Do not execute Lean macros, build configuration, C, or Scala from untrusted repositories. In large-project PR CI, separate design linting from builds.
- [Unlicense](LICENSE). This preview can be started as a separate repository; it does not modify the existing docs-template.

### CI and periodic evidence checks

On PRs and pushes to main, CI runs all unit tests and design linting, and runs the demo in a separate job. The demo uses `python3 scripts/verify_demo.py --incremental` to reuse the Lean toolchain, Lake build results, and Coursier dependency cache. The axiom audit, acceptance examples, and 289 comparisons run every time. Omit the option for a local clean build.

When Actions change, update the lockfile with `gh actions-lock` and verify it with `gh actions-lock --verify`.

Runtime evidence in the [manifest](example/runtime/refresh.json) is evaluated against the current time daily at 09:17 JST, on manual runs, and on PRs. Each target's status and reasons for reacquisition appear in the job summary; details are saved in `refresh.json` in the `runtime-refresh` artifact. The sample has a known delivery mismatch, so mismatches and unevaluated results are reported, while invalid input or execution errors fail the job. This does not connect to a live environment or inject faults.
