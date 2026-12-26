"""Claim transfer T2: the recorded C/Lean/Scala run of the sample, and the mutations TR05-TR10 name."""
import contextlib
import copy
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from specbridge import boundary
from specbridge.__main__ import main

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures/claims"
LEAN = json.loads((FIXTURES / "observation.json").read_text(encoding="utf-8"))
NATIVE = json.loads((FIXTURES / "native-observation.json").read_text(encoding="utf-8"))


def answers(text):
    return dict(line.split(" ") for line in text.splitlines())


def render(mapping):
    return "".join(f"{k} {v}\n" for k, v in mapping.items())


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.root = self.dir / "project"
        shutil.copytree(HERE.parent / "example", self.root,
                        ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        self.native = copy.deepcopy(NATIVE)

    def run_claims(self):
        (self.dir / "lean.json").write_text(json.dumps(LEAN, ensure_ascii=False))
        (self.dir / "native.json").write_text(json.dumps(self.native, ensure_ascii=False))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["claims", str(self.root), "--observation", str(self.dir / "lean.json"),
                         "--native-observation", str(self.dir / "native.json"), "--format", "json"])
        return code, (json.loads(out.getvalue()) if code != 2 else err.getvalue())

    def checks(self):
        code, report = self.run_claims()
        self.assertNotEqual(code, 2, report)
        return {c["id"]: c for c in report["claims"][0]["checks"]}

    def codes(self, check):
        return check["status"], sorted({f["code"] for f in check["findings"]})

    def edit(self, run, **changes):
        target = self.native["controls"] if run in boundary.CONTROLS else self.native["runs"]
        target[run]["stdout"] = render(answers(target[run]["stdout"]) | changes)

    def random_ids(self, predicate):
        cases = boundary.random_cases(boundary.load_cases(self.root, "docs/boundary.json")[0]["random"])
        return [c[0] for c in cases if predicate(*map(boundary.token_class, c[1:]))]

    def test_recorded_run_matches_everywhere_but_review(self):
        checks = self.checks()
        for name in ("proof", "pairing", "grid", "boundary", "harness_control"):
            self.assertEqual(self.codes(checks[name]), ("match", []), name)
        self.assertEqual(self.codes(checks["claim_review"]), ("unverified", ["unapproved"]))

    def test_random_inputs_reach_every_input_class(self):
        self.assertTrue(all(self.random_ids(lambda s, r, k=k: k in (s, r)) for k in ("uint32", "nat", "malformed")))
        self.assertTrue(self.random_ids(lambda s, r: s == r == "uint32"))

    def test_tr05_c_entry_against_independent_answers(self):
        self.edit("cases.c", B10="16")  # bound 17 in C only: (17,1) accepted
        boundary_ = self.checks()["boundary"]
        self.assertEqual(self.codes(boundary_), ("mismatch", ["independent_mismatch"]))
        self.assertEqual([(f["side"], f["case_id"]) for f in boundary_["findings"]], [("c", "B10")])

    def test_tr05_values_outside_uint32_are_input_errors_not_rejections(self):
        self.edit("cases.c", B15="reject", B17="reject")  # wrapped or clamped instead of refused
        self.assertEqual({f["case_id"] for f in self.checks()["boundary"]["findings"]}, {"B15", "B17"})
        nat = self.random_ids(lambda s, r: "nat" in (s, r) and "malformed" not in (s, r))[0]
        self.native = copy.deepcopy(NATIVE)
        self.edit("random.c", **{nat: "reject"})
        self.edit("random_reordered.c", **{nat: "reject"})
        self.assertEqual(self.codes(self.checks()["boundary"]), ("mismatch", ["representation_violation"]))

    def test_tr05_model_is_not_held_to_the_c_representation(self):
        lean = answers(self.native["runs"]["cases.lean"]["stdout"])
        self.assertEqual((lean["B15"], lean["B17"], lean["B18"]), ("reject", "reject", "invalid"))

    def test_explicit_nat_input_cannot_be_invalid_in_the_model(self):
        self.edit("cases.lean", B15="invalid")
        self.assertEqual(self.codes(self.checks()["boundary"]), ("mismatch", ["model_input_violation"]))

    def test_added_case_checks_malformed_tokens_even_with_nat_overflow(self):
        # Adding a case must not mistake malformed + Nat overflow for a valid Nat pair.
        data = boundary.load_cases(self.root, "docs/boundary.json")[0]
        data["cases"].append(["B25", "4294967296", "-1", "invalid"])
        for side in ("c", "lean"):
            self.native["runs"][f"cases.{side}"]["stdout"] += "B25 invalid\n"
        self.assertEqual(self.codes(boundary.boundary_check(data, self.native)), ("match", []))
        self.edit("cases.lean", B25="reject")
        result = boundary.boundary_check(data, self.native)
        self.assertEqual(self.codes(result), ("mismatch", ["independent_mismatch"]))
        self.assertEqual([(f["side"], f["case_id"]) for f in result["findings"]], [("lean", "B25")])

    def test_tr06_shared_weakening_agrees_across_entries_but_not_with_independent_answers(self):
        for run in ("cases.c", "cases.lean"):
            self.edit(run, B10="16", B11="0")  # Lean and C both moved the bound to 17
        boundary_ = self.checks()["boundary"]
        self.assertEqual(self.codes(boundary_), ("mismatch", ["independent_mismatch"]))
        self.assertEqual(sorted((f["side"], f["case_id"]) for f in boundary_["findings"]),
                         [("c", "B10"), ("c", "B11"), ("lean", "B10"), ("lean", "B11")])

    def test_tr07_model_only_change_is_caught_by_model_comparison(self):
        rid = self.random_ids(lambda s, r: s == r == "uint32")[0]
        for run in ("random.lean", "random_reordered.lean"):
            self.edit(run, **{rid: "9"})
        self.assertEqual(self.codes(self.checks()["boundary"]), ("mismatch", ["model_native_mismatch"]))

    def test_tr08_driver_that_ignores_the_entry_fails_the_harness(self):
        self.edit("cases.c", B07="1")  # a real mismatch, made by a harness that cannot be trusted
        for control in boundary.CONTROLS:  # a table driver answers the same whatever `reserve` does
            self.native["controls"][control]["stdout"] = self.native["runs"]["cases.c"]["stdout"]
        checks = self.checks()
        self.assertEqual(self.codes(checks["harness_control"]), ("mismatch", ["control_undetected"]))
        self.assertEqual(self.codes(checks["boundary"]), ("unverified", ["harness_unproven", "independent_mismatch"]))
        self.assertEqual({f.get("observed_severity") for f in checks["boundary"]["findings"]}, {"mismatch", None})
        self.assertEqual(self.codes(checks["pairing"]), ("unverified", ["native_unpaired"]))

    def test_tr08_always_reject_driver_fails_the_harness(self):
        for run in ("cases.c", *boundary.CONTROLS):
            self.edit(run, **{k: "reject" for k, v in answers(NATIVE["runs"]["cases.c"]["stdout"]).items()
                              if v != "invalid"})
        checks = self.checks()
        self.assertEqual(self.codes(checks["harness_control"]), ("mismatch", ["control_undetected"]))
        self.assertEqual(checks["boundary"]["status"], "unverified")

    def test_tr06_entry_that_equals_a_control_keeps_its_mismatch(self):
        # The C entry itself moved the bound to 17: the bound_17 control answers like it, the others do not.
        self.edit("cases.c", B10="16", B11="0")
        self.native["controls"]["bound_17"]["stdout"] = self.native["runs"]["cases.c"]["stdout"]
        checks = self.checks()
        self.assertEqual(self.codes(checks["harness_control"]), ("match", []))
        self.assertEqual(self.codes(checks["boundary"]), ("mismatch", ["independent_mismatch"]))

    def test_tr08_cases_that_cannot_see_a_control(self):
        self.native["controls"]["bound_17"]["stdout"] = self.native["runs"]["cases.c"]["stdout"]
        self.assertEqual(self.codes(self.checks()["harness_control"]), ("mismatch", ["cases_blind_to_control"]))

    def test_tr08_blind_comparator_fails_the_harness(self):
        with mock.patch.object(boundary, "compare", return_value=[]):
            status, codes = self.codes(self.checks()["harness_control"])
        # A blind comparator also hides every control; both say the harness cannot be trusted.
        self.assertEqual((status, codes), ("mismatch", ["cases_blind_to_control", "comparator_blind"]))

    def test_tr08_missing_control_is_unverified(self):
        del self.native["controls"]["always_reject"]
        checks = self.checks()
        self.assertEqual(self.codes(checks["harness_control"]), ("unverified", ["control_not_run"]))
        self.assertEqual(self.codes(checks["boundary"]), ("unverified", ["harness_unproven"]))

    def test_tr09_broken_output_is_unverified_never_a_rejection(self):
        good = self.native["runs"]["cases.c"]["stdout"]
        lines = good.splitlines(keepends=True)
        broken = {
            "unknown word": good.replace("B01 reject", "B01 refuse"),
            "extra column": good.replace("B01 reject", "B01 reject x"),
            "non-canonical number": good.replace("B07 0", "B07 00"),
            "duplicate line": lines[0] + good,
            "reordered": lines[1] + lines[0] + "".join(lines[2:]),
            "truncated": good[:-5],
            "no output": "",
            "CR": good.replace("\n", "\r\n"),
            "huge remaining": good.replace("B07 0", "B07 4294967296"),
        }
        for label, text in broken.items():
            with self.subTest(label):
                self.native = copy.deepcopy(NATIVE)
                self.native["runs"]["cases.c"]["stdout"] = text
                # The controls are judged against this run, so the harness is unproven as well.
                self.assertEqual(self.codes(self.checks()["boundary"]),
                                 ("unverified", ["harness_output", "harness_unproven"]))
        with self.subTest("exit status"):
            self.native = copy.deepcopy(NATIVE)
            self.native["runs"]["cases.lean"]["exit"] = 2
            self.assertEqual(self.codes(self.checks()["boundary"]), ("unverified", ["harness_output"]))

    def test_tr09_unrun_side_is_unverified(self):
        del self.native["runs"]["cases.lean"]
        self.assertEqual(self.codes(self.checks()["boundary"]), ("unverified", ["not_run"]))

    def test_tr10_order_dependent_answer_is_diagnosed(self):
        rid = self.random_ids(lambda s, r: s == r == "uint32")[0]
        self.edit("random_reordered.c", **{rid: "9"})
        self.assertEqual(self.codes(self.checks()["boundary"]), ("unverified", ["nondeterministic"]))

    def test_tr10_inputs_are_reproducible_from_the_seed(self):
        data = boundary.load_cases(self.root, "docs/boundary.json")[0]
        first, again = boundary.inputs(data), boundary.inputs(copy.deepcopy(data))
        self.assertEqual(first, again)
        self.assertEqual(sorted(first["random"].splitlines()), sorted(first["random_reordered"].splitlines()))
        self.assertNotEqual(first["random"], first["random_reordered"])

    def test_grid_difference_between_model_and_c(self):
        self.native["runs"]["grid.c"]["stdout"] = self.native["runs"]["grid.c"]["stdout"].replace(
            "16 1 15\n", "16 1 16\n")
        self.assertEqual(self.codes(self.checks()["grid"]), ("mismatch", ["model_native_mismatch"]))

    def test_observation_of_another_source_is_stale(self):
        path = self.root / "native/reserve.c"
        path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        checks = self.checks()
        self.assertEqual(self.codes(checks["harness_control"]), ("unverified", ["stale_observation"]))
        self.assertEqual(self.codes(checks["boundary"]), ("unverified", ["harness_unproven"]))

    def test_control_that_no_longer_applies_is_not_guessed(self):
        path = self.root / "native/reserve.c"
        path.write_text(path.read_text(encoding="utf-8").replace("uint32_t *remaining) {", "uint32_t *out) {"), encoding="utf-8")
        self.assertIn("control_unappliable", self.codes(self.checks()["harness_control"])[1])

    def test_changed_expectations_require_review(self):
        path = self.root / "docs/boundary.json"
        path.write_text(path.read_text(encoding="utf-8").replace('"B10", "17", "1", "reject"',
                                                               '"B10", "17", "1", "16"'), encoding="utf-8")
        checks = self.checks()
        self.assertEqual(self.codes(checks["claim_review"]), ("unverified", ["expectations_changed"]))
        self.assertIn("stale_observation", self.codes(checks["harness_control"])[1])

    def test_scala_adapter(self):
        self.native["scala"]["cases"]["exit"] = 1
        self.assertEqual(self.codes(self.checks()["pairing"]), ("mismatch", ["adapter_mismatch"]))
        self.native["scala"] = None
        self.assertEqual(self.codes(self.checks()["pairing"]), ("unverified", ["adapter_not_run"]))

    def test_invalid_native_observations(self):
        cases = {
            "schema": lambda: self.native.update(schema="other/1"),
            "unknown run": lambda: self.native["runs"].update({"extra.c": {"exit": 0, "stdout": ""}}),
            "unknown control": lambda: self.native["controls"].update({"x": {"exit": 0, "stdout": ""}}),
            "unknown claim": lambda: self.native.update(claim="CT-OTHER"),
            "exit not int": lambda: self.native["runs"]["cases.c"].update(exit="0"),
            "missing key": lambda: self.native.pop("scala"),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                self.native = copy.deepcopy(NATIVE)
                mutate()
                self.assertEqual(self.run_claims()[0], 2)

    def test_invalid_boundary_cases(self):
        path = self.root / "docs/boundary.json"
        pristine = path.read_text(encoding="utf-8")
        for label, old, new in (("duplicate id", '"B02", "0", "1"', '"B01", "0", "1"'),
                                ("unknown answer", '"B01", "0", "0", "reject"', '"B01", "0", "0", "no"'),
                                ("space in token", '"B01", "0", "0"', '"B01", "0 0", "0"'),
                                ("expected remaining overflow", '"B07", "16", "16", "0"',
                                 '"B07", "16", "16", "4294967296"'),
                                ("unknown schema", 'specbridge.boundary-cases/1', 'specbridge.boundary-cases/2'),
                                ("unknown field", '"note":', '"extension": true, "note":')):
            with self.subTest(label):
                path.write_text(pristine.replace(old, new), encoding="utf-8")
                self.assertEqual(self.run_claims()[0], 2)


class InputClassificationTests(unittest.TestCase):
    def test_representation_classes_and_precedence(self):
        cases = [
            ("0", "4294967295", "uint32"),
            ("4294967296", "1", "nat"),
            ("18446744073709551617", "4294967296", "nat"),
            ("01", "1", "malformed"), ("+1", "1", "malformed"),
            ("1.0", "1", "malformed"), ("0x10", "1", "malformed"),
            ("", "1", "malformed"), ("١", "1", "malformed"),
            ("4294967296", "-1", "malformed"),
        ]
        for stock, request, expected in cases:
            with self.subTest(stock=stock, request=request):
                self.assertEqual(boundary.input_class(stock, request), expected)
                self.assertEqual(boundary.input_class(request, stock), expected)


if __name__ == "__main__":
    unittest.main()
