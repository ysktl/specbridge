"""Claim transfer T2 (ADR 0003): judge the C and Lean entries on explicit inputs.

Pure: this module never runs a program. A trusted harness (scripts/verify_demo.py) runs the sample and
records what each entry printed in a native observation; here that record is compared with independent
expectations, with the model, with itself in another order, and with known-wrong variants of the C
entry that the harness must be able to see. A broken harness makes the comparison unverified, never a
match or a mismatch.
"""
import hashlib
import json
import random
import re

from .core import Invalid, exact, read_file, unique_dict

CASES = "specbridge.boundary-cases/1"
NATIVE = "specbridge.native-observation/1"
UINT32_MAX = 2**32 - 1
MAX_NATIVE_BYTES = 4_194_304
GRID = [(stock, request) for stock in range(17) for request in range(17)]
CANONICAL = re.compile(r"0|[1-9][0-9]*")
ANSWER = re.compile(r"(0|[1-9][0-9]{0,9}|reject|invalid)")
ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
RUNS = ("grid.lean", "grid.c", "cases.lean", "cases.c",
        "random.lean", "random.c", "random_reordered.lean", "random_reordered.c")
# Each control replaces the body of the C entry with a fixed, known-wrong body. They are written here, not
# derived from the entry, so a change to the entry cannot change what the controls test. A driver that does
# not call `reserve` (or answers from a table) gives the same answers under every control.
SIGNATURE = "static bool reserve(uint32_t stock, uint32_t request, uint32_t *remaining) {"
GUARD = "if ({})\n        return false;\n    *remaining = {};\n    return true;"
CONTROLS = {
    "bound_17": GUARD.format("stock > 17 || request == 0 || request > stock", "stock - request"),
    "remaining_plus_one": GUARD.format("stock > 16 || request == 0 || request > stock", "stock - request + 1"),
    "always_reject": "(void)stock;\n    (void)request;\n    (void)remaining;\n    return false;",
}
TOKENS = ([str(n) for n in range(21)] * 4 + ["4294967294", "4294967295", "4294967296", "18446744073709551616",
          "-1", "01", "+3", "x", ""])


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def token_class(token):
    """uint32: both sides decide; nat: only the model can (the C entry must say invalid); malformed: neither."""
    if not CANONICAL.fullmatch(token):
        return "malformed"
    return "uint32" if int(token) <= UINT32_MAX else "nat"


def input_class(stock, request):
    """Classify a pair before business rules; malformed tokens take priority over Nat overflow.

    Shared by explicit and seeded inputs so newly added cases use the same
    representation policy. Business expectations still come from the reviewed file.
    """
    classes = {token_class(stock), token_class(request)}
    if "malformed" in classes:
        return "malformed"
    return "nat" if "nat" in classes else "uint32"


def load_cases(root, relative):
    text = read_file(root, relative)
    data = exact(json.loads(text, object_pairs_hook=unique_dict),
                 "schema rule requirements note cases random", "boundary cases")
    if data["schema"] != CASES:
        raise Invalid(f"expected schema {CASES}")
    if not isinstance(data["cases"], list) or not data["cases"]:
        raise Invalid("boundary cases must be a non-empty list")
    seen = set()
    for case in data["cases"]:
        if (not isinstance(case, list) or len(case) != 4 or any(not isinstance(x, str) for x in case)
                or not ID.fullmatch(case[0]) or " " in case[1] + case[2] or not ANSWER.fullmatch(case[3])):
            raise Invalid(f"boundary case must be [ID, stock, request, answer]: {case!r}")
        if case[3] not in ("reject", "invalid") and int(case[3]) > UINT32_MAX:
            raise Invalid(f"boundary case {case[0]}: expected remaining out of uint32 range")
        if case[0] in seen:
            raise Invalid(f"duplicate boundary case {case[0]}")
        seen.add(case[0])
    spec = exact(data["random"], "seed count", "boundary random")
    if any(not isinstance(spec[k], int) or isinstance(spec[k], bool) or spec[k] < 1 for k in spec):
        raise Invalid("boundary random seed and count must be positive integers")
    return data, sha256(text)


def control_source(source, control):
    """The entry with its body replaced by CONTROLS[control], or None if the entry is not found exactly once."""
    if source.count(SIGNATURE) != 1:
        return None
    start = source.index(SIGNATURE) + len(SIGNATURE)
    depth = 1
    for end in range(start, len(source)):
        depth += {"{": 1, "}": -1}.get(source[end], 0)
        if depth == 0:
            return f"{source[:start]}\n    {CONTROLS[control]}\n{source[end:]}"
    return None


def random_cases(spec):
    rng = random.Random(spec["seed"])
    return [[f"R{i:04d}", rng.choice(TOKENS), rng.choice(TOKENS)] for i in range(spec["count"])]


def reordered(cases, spec):
    out = list(cases)
    random.Random(f'{spec["seed"]}:reorder').shuffle(out)
    return out


def case_input(cases):
    """Cases protocol v1 input: one `ID STOCK REQUEST` line per case."""
    return "".join(f"{c[0]} {c[1]} {c[2]}\n" for c in cases)


def inputs(data):
    """Every input the harness must feed, keyed like the observation's runs."""
    rand = random_cases(data["random"])
    return {"cases": case_input(data["cases"]), "random": case_input(rand),
            "random_reordered": case_input(reordered(rand, data["random"]))}


def parse_run(run, ids):
    """Strictly decodes one run. Returns ({id: answer}, problems); a problem is never a business answer."""
    problems = []
    if run["exit"] != 0:
        problems.append(f"exit {run['exit']}")
    text = run["stdout"]
    if not text:
        problems.append("no output")
        return {}, problems
    if not text.endswith("\n"):
        problems.append("output does not end with LF")
    answers, expected = {}, list(ids)
    for index, line in enumerate(text.split("\n")[:-1] if text.endswith("\n") else text.split("\n")):
        fields = line.split(" ")
        want = expected[index] if index < len(expected) else None
        if len(fields) != 2 or not ANSWER.fullmatch(fields[1]):
            problems.append(f"line {index + 1}: not a v1 answer: {line!r}")
        elif fields[0] != want:
            problems.append(f"line {index + 1}: expected id {want}, got {fields[0]!r}")
        elif fields[1] not in ("reject", "invalid") and int(fields[1]) > UINT32_MAX:
            problems.append(f"line {index + 1}: remaining out of range: {fields[1]}")
        else:
            answers[want] = fields[1]
    missing = [i for i in expected if i not in answers]
    if missing:
        problems.append(f"{len(missing)} of {len(expected)} answers missing, first {missing[0]}")
    return answers, problems


GRID_IDS = [f"{s} {r}" for s, r in GRID]


def parse_grid(run):
    """Grid protocol v1: the 289 rows `stock request (remaining|reject)` in GRID order, decoded strictly."""
    problems = [] if run["exit"] == 0 else [f"exit {run['exit']}"]
    text = run["stdout"]
    if not text.endswith("\n"):
        problems.append("output does not end with LF")
    rows = text.split("\n")[:-1] if text.endswith("\n") else text.split("\n")
    answers = {}
    for index, line in enumerate(rows):
        key = GRID_IDS[index] if index < len(GRID) else None
        fields = line.split(" ")
        if key is None or len(fields) != 3 or f"{fields[0]} {fields[1]}" != key or not ANSWER.fullmatch(fields[2]) \
                or fields[2] == "invalid":
            problems.append(f"line {index + 1}: unexpected row {line!r}")
        else:
            answers[key] = fields[2]
    if len(answers) != len(GRID):
        problems.append(f"{len(answers)} of {len(GRID)} rows")
    return answers, problems


def finding(code, detail, severity="mismatch", **extra):
    return {"code": code, "severity": severity, "detail": detail, **extra}


def compare(expected, actual, side):
    """Mismatch findings for every id answered differently; unanswered ids are the decoder's problems."""
    return [finding("independent_mismatch" if side.startswith("expected") else "model_native_mismatch",
                    f"{case_id}: {side} は {want}、観測は {actual[case_id]}", case_id=case_id)
            for case_id, want in expected.items() if case_id in actual and actual[case_id] != want]


def problems_of(name, problems):
    return [finding("harness_output", f"{name}: {p}", "unverified") for p in problems]


def load_native(path):
    if path.stat().st_size > MAX_NATIVE_BYTES:
        raise Invalid("native observation exceeds 4 MiB")
    obs = exact(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_dict),
                "schema claim cases_sha256 native_sha256 runs controls scala", "native observation")
    if obs["schema"] != NATIVE:
        raise Invalid(f"expected native observation schema {NATIVE}")
    if not isinstance(obs["claim"], str) or not isinstance(obs["runs"], dict) or not isinstance(obs["controls"], dict):
        raise Invalid("native observation: claim must be a string, runs and controls objects")
    for name, run in [*((n, obs["runs"].get(n)) for n in RUNS),
                      *((f"control {c}", r) for c, r in obs["controls"].items())]:
        if run is None:
            continue
        exact(run, "exit stdout", name)
        if not isinstance(run["exit"], int) or not isinstance(run["stdout"], str):
            raise Invalid(f"{name}: exit must be an integer and stdout a string")
    if set(obs["runs"]) - set(RUNS) or set(obs["controls"]) - set(CONTROLS):
        raise Invalid("native observation: unknown run or control")
    if obs["scala"] is not None:
        exact(obs["scala"], "grid cases", "scala")
        for name, run in obs["scala"].items():
            if run is not None:
                exact(run, "exit stdout", f"scala {name}")
                if not isinstance(run["exit"], int):
                    raise Invalid(f"scala {name}: exit must be an integer")
    return obs


def check(id_, findings, *, unverified=()):
    found = findings + list(unverified)
    status = ("mismatch" if any(f["severity"] == "mismatch" for f in found)
              else "unverified" if found else "match")
    return {"id": id_, "status": status, "findings": found}


def grid_check(obs):
    runs = obs["runs"]
    if "grid.lean" not in runs or "grid.c" not in runs:
        return check("grid", [finding("not_run", "Lean/C の全289行を観測していない。", "unverified")])
    lean, lean_problems = parse_grid(runs["grid.lean"])
    c, c_problems = parse_grid(runs["grid.c"])
    return check("grid", compare(lean, c, "model") + problems_of("grid.lean", lean_problems)
                 + problems_of("grid.c", c_problems))


def boundary_check(data, obs):
    runs, out = obs["runs"], []
    expected = {c[0]: c[3] for c in data["cases"]}
    tokens = {c[0]: (c[1], c[2]) for c in data["cases"]}
    for side in ("c", "lean"):
        run = runs.get(f"cases.{side}")
        if run is None:
            out.append(finding("not_run", f"cases.{side} を観測していない。", "unverified"))
            continue
        got, problems = parse_run(run, expected)
        out += problems_of(f"cases.{side}", problems)
        # The model's input is Nat: a value that fits Nat but not uint32 is outside the C representation
        # only, so the independent `invalid` there speaks for the C entry, not for the model.
        want = {i: a for i, a in expected.items()
                if side == "c" or input_class(*tokens[i]) != "nat"}
        out += [dict(f, side=side) for f in compare(want, got, f"expected ({side})")]
        if side == "lean":
            out += [finding("model_input_violation", f"{i}: Lean が Nat の入力を invalid とした",
                            case_id=i, side=side)
                    for i in expected if input_class(*tokens[i]) == "nat" and got.get(i) == "invalid"]
    rand = random_cases(data["random"])
    ids = [c[0] for c in rand]
    order = [c[0] for c in reordered(rand, data["random"])]
    seen = {}
    for name, keys in (("random", ids), ("random_reordered", order)):
        for side in ("lean", "c"):
            run = runs.get(f"{name}.{side}")
            if run is None:
                out.append(finding("not_run", f"{name}.{side} を観測していない。", "unverified"))
                continue
            got, problems = parse_run(run, keys)
            out += problems_of(f"{name}.{side}", problems)
            seen[(name, side)] = got
    for side in ("lean", "c"):
        a, b = seen.get(("random", side)), seen.get(("random_reordered", side))
        if a is not None and b is not None:
            out += [finding("nondeterministic", f"{side} {i}: 順序を変えると {a[i]} → {b[i]}", "unverified", case_id=i)
                    for i in ids if i in a and i in b and a[i] != b[i]]
    lean, c = seen.get(("random", "lean")), seen.get(("random", "c"))
    if lean is not None and c is not None:
        for case_id, stock, request in rand:
            if case_id not in lean or case_id not in c:
                continue
            kind = input_class(stock, request)
            if kind == "malformed":
                want_c, want_lean = "invalid", "invalid"
            elif kind == "nat":
                want_c, want_lean = "invalid", None
                if lean[case_id] == "invalid":
                    out.append(finding("model_input_violation", f"{case_id}: Lean が Nat の入力を invalid とした",
                                       case_id=case_id))
            else:
                want_c, want_lean = lean[case_id], None
            if c[case_id] != want_c:
                code = "representation_violation" if want_c == "invalid" else "model_native_mismatch"
                out.append(finding(code, f"{case_id} ({stock!r}, {request!r}): Lean {lean[case_id]}、C {c[case_id]}",
                                   case_id=case_id))
            if want_lean is not None and lean[case_id] != want_lean:
                out.append(finding("model_input_violation", f"{case_id}: Lean は {lean[case_id]}", case_id=case_id))
    return check("boundary", out)


def comparator_self_test(expected):
    """The comparison must report a planted difference and stay quiet on identical answers."""
    case_id, want = next(((i, a) for i, a in expected.items() if a != "invalid"), (None, None))
    if case_id is None:
        return False
    planted = dict(expected, **{case_id: "0" if want == "reject" else "reject"})
    return bool(compare(expected, planted, "expected (self-test)")) and not compare(expected, expected, "self-test")


def harness_check(root, native_entry, data, obs):
    """Some control must change what the C entry answers (so the driver calls it); the cases must see each."""
    out = []
    expected = {c[0]: c[3] for c in data["cases"]}
    if not comparator_self_test(expected):
        out.append(finding("comparator_blind", "比較器が埋め込んだ差を報告しない、または同一の答えに差を報告する。"))
    real = obs["runs"].get("cases.c")
    real, real_problems = parse_run(real, expected) if real is not None else ({}, ["not run"])
    if control_source(read_file(root, native_entry), next(iter(CONTROLS))) is None:
        return check("harness_control", out + [finding(
            "control_unappliable", f"{native_entry} に `{SIGNATURE}` で始まる関数が1つだけ見つからない。", "unverified")])
    controls = {}
    for control in CONTROLS:
        run = obs["controls"].get(control)
        if run is None:
            out.append(finding("control_not_run", f"{control} の置換を実行していない。", "unverified"))
            continue
        got, problems = parse_run(run, expected)
        if problems:
            out += problems_of(f"control {control}", problems)
            continue
        controls[control] = got
        if not compare(expected, got, "expected"):
            out.append(finding("cases_blind_to_control", f"{control}: 独立期待との差が出ない。"
                               "入力または期待値がこの既知の誤りを捉えない。", control=control))
    if real_problems:
        out += problems_of("cases.c", real_problems)
    elif len(controls) == len(CONTROLS) and all(got == real for got in controls.values()):
        out.append(finding("control_undetected", "C の reserve を置き換えても答えが変わらない。ドライバが対象を呼んでいない。"))
    return check("harness_control", out)


def scala_pairing(obs):
    """The Scala adapter observed the same executable through its typed port, on both inputs."""
    scala = obs["scala"]
    if scala is None:
        return [finding("adapter_not_run", "Scala adapter を実行していない。", "unverified")]
    out = []
    for name in ("grid", "cases"):
        run = scala[name]
        if run is None:
            out.append(finding("adapter_not_run", f"Scala adapter の {name} を実行していない。", "unverified"))
        elif run["exit"] == 1:
            out.append(finding("adapter_mismatch", f"Scala adapter ({name}) が不一致を報告した。"))
        elif run["exit"] != 0:
            out.append(finding("adapter_unverified", f"Scala adapter ({name}) が終了 {run['exit']}。", "unverified"))
    return out


def downgrade(result, reason):
    """A comparison made by a harness that failed its own controls is not evidence either way."""
    findings = [dict(f, severity="unverified", observed_severity=f["severity"]) if f["severity"] == "mismatch" else f
                for f in result["findings"]]
    return check(result["id"], findings, unverified=[reason])


def evaluate(root, native_entry, cases_path, obs):
    """Returns {check_id: result} for grid, boundary and harness_control, and the native pairing findings."""
    data, digest = load_cases(root, cases_path)
    native_digest = sha256(read_file(root, native_entry))
    stale = []
    if obs["cases_sha256"] != digest:
        stale.append(finding("stale_observation", f"観測は別の {cases_path} に対するもの。", "unverified"))
    if obs["native_sha256"] != native_digest:
        stale.append(finding("stale_observation", f"観測は別の {native_entry} に対するもの。", "unverified"))
    harness = harness_check(root, native_entry, data, obs)
    if stale:
        harness = check("harness_control", harness["findings"], unverified=stale)
    reason = None if harness["status"] == "match" else finding(
        "harness_unproven", "ハーネスの対照が合格していないため、この比較の一致・不一致を採らない。", "unverified")
    results = {"grid": grid_check(obs), "boundary": boundary_check(data, obs), "harness_control": harness}
    if reason is not None:
        results["grid"] = downgrade(results["grid"], reason)
        results["boundary"] = downgrade(results["boundary"], reason)
    pairing = scala_pairing(obs)
    if reason is not None:
        pairing.append(finding("native_unpaired", "C 入口の置換対照が合格していない。", "unverified"))
    return results, pairing
