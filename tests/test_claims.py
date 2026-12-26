"""Claim transfer T1: the committed sidecar against a recorded Lean observation and its mutations."""
import contextlib
import copy
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from specbridge import claims
from specbridge.__main__ import main

HERE = Path(__file__).resolve().parent
OBSERVATION = json.loads((HERE / "fixtures/claims/observation.json").read_text(encoding="utf-8"))


class ClaimTransferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.root = self.dir / "project"
        shutil.copytree(HERE.parent / "example", self.root,
                        ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        self.sidecar = json.loads((self.root / "docs/claim-transfer.json").read_text(encoding="utf-8"))
        self.obs = copy.deepcopy(OBSERVATION)

    def constant(self, name):
        return next(c for c in self.obs["constants"] if c["name"] == name)

    def run_claims(self, *extra):
        (self.root / "docs/claim-transfer.json").write_text(json.dumps(self.sidecar, ensure_ascii=False))
        (self.dir / "obs.json").write_text(json.dumps(self.obs, ensure_ascii=False))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["claims", str(self.root), "--observation", str(self.dir / "obs.json"), "--format", "json",
                         *extra])
        return code, (json.loads(out.getvalue()) if code != 2 else err.getvalue())

    def checks(self, report):
        return {c["id"]: (c["status"], sorted({f["code"] for f in c["findings"]}))
                for c in report["claims"][0]["checks"]}

    def test_committed_sidecar_matches_observation_but_is_unapproved(self):
        code, report = self.run_claims()
        self.assertEqual((code, report["status"]), (3, "unverified"))
        checks = self.checks(report)
        self.assertEqual(checks["claim_review"], ("unverified", ["unapproved"]))
        self.assertEqual(checks["proof"], ("match", []))
        self.assertEqual(checks["pairing"], ("unverified", ["native_unpaired"]))
        for later in ("grid", "boundary", "harness_control"):
            self.assertEqual(checks[later], ("unverified", ["not_observed"]))

    def approve(self):
        digest = claims.baseline_digest(self.sidecar["claims"][0]["baseline"])
        self.sidecar["claims"][0]["approval"] = {"by": "reviewer", "on": "2026-12-26", "baseline_sha256": digest}

    def test_approval_binds_the_recorded_statements(self):
        self.approve()
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"], ("match", []))

    def test_changed_statement_is_not_covered_by_an_earlier_approval(self):
        self.approve()
        sound = self.constant("SpecBridge.reserve_sound")
        sound["type"] = sound["type"].replace("stock ≤ 16", "stock ≤ 17")
        sound["type_exact"] = sound["type_exact"].replace("16", "17")
        status, codes = self.checks(self.run_claims()[1])["claim_review"]
        self.assertEqual((status, codes), ("unverified", ["statement_changed"]))

    def test_changed_model_body_requires_review(self):
        model = self.constant("SpecBridge.reserve")
        model["value_exact"] = model["value_exact"].replace("16", "17")
        self.assertIn("statement_changed", self.checks(self.run_claims()[1])["claim_review"][1])

    def test_rebased_baseline_with_old_approval_is_stale(self):
        self.approve()
        path = self.root / "docs/requirements.md"
        path.write_text(path.read_text(encoding="utf-8").replace("0〜16", "0〜17"), encoding="utf-8")
        baseline = self.sidecar["claims"][0]["baseline"]["requirements"]
        baseline["FR-001"] = baseline["FR-001"].replace("0〜16", "0〜17")
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"], ("unverified", ["approval_stale"]))

    def test_requirement_text_change_requires_review(self):
        path = self.root / "docs/requirements.md"
        path.write_text(path.read_text(encoding="utf-8").replace("0〜16", "0〜17"), encoding="utf-8")
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"], ("unverified", ["requirement_changed"]))

    def test_other_lean_version_is_not_compared(self):
        self.obs["lean_version"] = "4.20.0"
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"],
                         ("unverified", ["comparison_unavailable"]))

    def test_missing_theorem_is_a_missing_obligation(self):
        self.obs["constants"] = [c for c in self.obs["constants"] if c["name"] != "SpecBridge.reserve_complete"]
        code, report = self.run_claims()
        self.assertEqual((code, self.checks(report)["proof"]), (1, ("mismatch", ["obligation_missing"])))

    def test_unobserved_module_is_unverified_not_missing(self):
        self.obs["modules"] = ["Oracle"]
        self.obs["constants"] = [c for c in self.obs["constants"] if c["module"] == "Oracle"]
        checks = self.checks(self.run_claims()[1])
        self.assertEqual(checks["proof"], ("unverified", ["not_observed"]))
        self.assertIn("not_observed", checks["pairing"][1])

    def test_unexpected_axiom(self):
        self.constant("SpecBridge.reserve_complete")["axioms"].append("sorryAx")
        self.assertEqual(self.checks(self.run_claims()[1])["proof"], ("mismatch", ["axiom_not_allowed"]))

    def test_theorem_about_another_definition(self):
        self.constant("SpecBridge.reserve_sound")["mentions"] = ["SpecBridge.reserveB"]
        self.assertEqual(self.checks(self.run_claims()[1])["proof"], ("mismatch", ["theorem_not_about_model"]))

    def test_declared_theorem_that_is_a_definition(self):
        self.constant("SpecBridge.reserve_sound")["kind"] = "def"
        self.assertIn("not_a_theorem", self.checks(self.run_claims()[1])["proof"][1])

    def test_driver_that_bypasses_the_model(self):
        self.constant("main")["reaches"] = ["SpecBridge.reserve2", "main.match_1"]
        self.assertEqual(self.checks(self.run_claims()[1])["pairing"],
                         ("mismatch", ["driver_bypasses_model", "native_unpaired"]))

    def test_model_entry_in_another_module(self):
        self.constant("SpecBridge.reserve")["module"] = "Oracle"
        self.assertIn("entry_moved", self.checks(self.run_claims()[1])["pairing"][1])

    def test_baseline_mode_prints_reviewable_statements_without_approving(self):
        code, out = self.run_claims("--baseline")
        self.assertEqual(code, 0)
        record = out["CT-STOCK-FR001"]
        self.assertEqual(record["baseline"], self.sidecar["claims"][0]["baseline"])
        self.assertEqual(record["baseline_sha256"], claims.baseline_digest(record["baseline"]))
        self.assertNotIn("approval", record)

    def test_approval_accepts_a_named_reviewer_and_real_leap_day(self):
        self.approve()
        self.sidecar["claims"][0]["approval"].update(by="独立レビュー担当", on="2024-02-29")
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"], ("match", []))

    def test_invalid_approval_values_are_input_errors(self):
        cases = [
            ("by", None), ("by", 7), ("by", ""), ("by", " \t\n"),
            ("on", None), ("on", 20261226), ("on", ""), ("on", "20261226"),
            ("on", "2026-2-03"), ("on", "2026-W52-6"), ("on", "2026-12-26T00:00:00Z"),
            ("on", "2026-02-29"), ("on", "2026-04-31"), ("on", "0000-01-01"),
            ("baseline_sha256", None), ("baseline_sha256", 7), ("baseline_sha256", ""),
            ("baseline_sha256", "a" * 63), ("baseline_sha256", "a" * 65),
            ("baseline_sha256", "g" * 64), ("baseline_sha256", "A" * 64),
            ("baseline_sha256", "a" * 64 + "\n"),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.approve()
                self.sidecar["claims"][0]["approval"][field] = value
                code, error = self.run_claims()
                self.assertEqual(code, 2, error)
                self.assertIn(f"approval.{field}", error)

    def test_approval_keys_are_strict(self):
        for kind in ("missing", "unknown", "not an object"):
            with self.subTest(kind=kind):
                self.approve()
                approval = self.sidecar["claims"][0]["approval"]
                if kind == "missing":
                    del approval["by"]
                elif kind == "unknown":
                    approval["authority"] = "self-declared"
                else:
                    self.sidecar["claims"][0]["approval"] = []
                self.assertEqual(self.run_claims()[0], 2)

    def test_well_formed_but_wrong_approval_digest_is_stale(self):
        self.approve()
        self.sidecar["claims"][0]["approval"]["baseline_sha256"] = "0" * 64
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"],
                         ("unverified", ["approval_stale"]))

    def test_boundary_metadata_and_format_changes_require_review(self):
        path = self.root / "docs/boundary.json"
        pristine = path.read_text(encoding="utf-8")
        original = json.loads(pristine)
        for kind in ("note", "seed", "count", "format"):
            with self.subTest(kind=kind):
                self.approve()
                data = copy.deepcopy(original)
                if kind == "note":
                    data["note"] += " Review metadata."
                elif kind in ("seed", "count"):
                    data["random"][kind] += 1
                text = json.dumps(data, ensure_ascii=False, indent=4) + "\n"
                path.write_text(text, encoding="utf-8")
                self.assertEqual(self.checks(self.run_claims()[1])["claim_review"],
                                 ("unverified", ["expectations_changed"]))
                code, candidate = self.run_claims("--baseline")
                self.assertEqual(code, 0)
                record = candidate["CT-STOCK-FR001"]
                self.assertNotIn("approval", record)
                claim = self.sidecar["claims"][0]
                before = claim["baseline"]
                claim["baseline"] = record["baseline"]
                self.assertEqual(self.checks(self.run_claims()[1])["claim_review"],
                                 ("unverified", ["approval_stale"]))
                claim["baseline"] = before
        path.write_text(pristine, encoding="utf-8")

    def test_baseline_digest_is_independent_of_object_key_order(self):
        baseline = self.sidecar["claims"][0]["baseline"]
        reordered = dict(reversed(list(baseline.items())))
        self.assertEqual(claims.baseline_digest(baseline), claims.baseline_digest(reordered))

    def test_v1_approval_does_not_claim_to_bind_check_policy(self):
        # Expanding the review scope later must be explicit, not a silent v1 digest change.
        self.approve()
        claim = self.sidecar["claims"][0]
        claim["required_checks"] = ["claim_review", "proof"]
        claim["allowed_axioms"].append("Classical.choice")
        self.assertEqual(self.checks(self.run_claims()[1])["claim_review"], ("match", []))

    def test_invalid_inputs(self):
        cases = {
            "duplicate claim": lambda: self.sidecar["claims"].append(copy.deepcopy(self.sidecar["claims"][0])),
            "unknown check": lambda: self.sidecar["claims"][0]["required_checks"].append("vibes"),
            "requirement outside rule": lambda: self.sidecar["claims"][0]["requirements"].append("FR-999"),
            "duplicate theorem": lambda: self.sidecar["claims"][0]["theorems"].append("SpecBridge.reserve_sound"),
            "entry outside lean root": lambda: self.sidecar["claims"][0].update(model_entry="native/reserve.c#reserve"),
            "duplicate constant": lambda: self.obs["constants"].append(copy.deepcopy(self.obs["constants"][0])),
            "observation schema": lambda: self.obs.update(schema="other/1"),
            "axioms not a list": lambda: self.constant("SpecBridge.reserve_sound").update(axioms="propext"),
            "rule not a string": lambda: self.sidecar["claims"][0].update(rule=["RULE-STOCK-001"]),
            "baseline shape": lambda: self.sidecar["claims"][0]["baseline"].update(requirements=[]),
        }
        pristine = (copy.deepcopy(self.sidecar), copy.deepcopy(self.obs))
        for label, mutate in cases.items():
            with self.subTest(label):
                self.sidecar, self.obs = copy.deepcopy(pristine[0]), copy.deepcopy(pristine[1])
                mutate()
                code, err = self.run_claims()
                self.assertEqual(code, 2, err)


if __name__ == "__main__":
    unittest.main()
