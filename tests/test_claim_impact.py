"""T3 first increment: opt-in review candidates, not approval or evidence reuse."""
import contextlib
import copy
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from specbridge.__main__ import main
from specbridge.impact import impact

HERE = Path(__file__).resolve().parent
CLAIMS = "docs/claim-transfer.json"


class ClaimImpactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.root = self.dir / "project"
        shutil.copytree(HERE.parent / "example", self.root,
                        ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        self.data = json.loads((self.root / CLAIMS).read_text(encoding="utf-8"))

    def write_claims(self):
        (self.root / CLAIMS).write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def evaluate(self, *paths, **kwargs):
        return impact(self.root, "specbridge.json", paths, claims=CLAIMS, **kwargs)

    def baseline(self):
        base = self.dir / "base"
        shutil.copytree(self.root, base)
        return base

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["impact", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_default_behavior_and_schema_are_unchanged(self):
        report = impact(self.root, "specbridge.json", ["docs/boundary.json"])
        self.assertEqual(set(report), {"schema", "check", "affected", "unmapped"})
        self.assertEqual(report["unmapped"], ["docs/boundary.json"])
        self.assertEqual(report["affected"], [])

    def test_explicit_review_inputs_map_to_the_claim(self):
        cases = {
            CLAIMS: "claim_manifest", "docs/boundary.json": "expectations",
            "formal/Oracle.lean": "oracle_entry",
            "formal/SpecBridge/Reservation.lean": "model_entry",
            "native/reserve.c": "c", "docs/requirements.md": "requirements",
            "docs/architecture.md": "architecture", "docs/rules/stock.md": "rule",
            "specbridge.json": "manifest",
        }
        for path, role in cases.items():
            with self.subTest(path=path):
                report = self.evaluate(path)
                claim, = report["affected_claims"]
                self.assertEqual((claim["id"], claim["rule"], claim["requirements"]),
                                 ("CT-STOCK-FR001", "RULE-STOCK-001", ["FR-001"]))
                self.assertIn({"file": path, "role": role}, claim["reasons"])
                self.assertEqual(report["unmapped"], [])

    def test_each_claim_uses_its_own_expectations(self):
        second = copy.deepcopy(self.data["claims"][0])
        second.update(id="CT-STOCK-SECOND", boundary_cases="docs/other-boundary.json")
        shutil.copyfile(self.root / "docs/boundary.json", self.root / second["boundary_cases"])
        self.data["claims"].append(second)
        self.write_claims()
        self.assertEqual([c["id"] for c in self.evaluate("docs/boundary.json")["affected_claims"]],
                         ["CT-STOCK-FR001"])
        self.assertEqual([c["id"] for c in self.evaluate(CLAIMS)["affected_claims"]],
                         ["CT-STOCK-FR001", "CT-STOCK-SECOND"])

    def test_normalized_and_duplicate_paths_are_stable(self):
        self.assertEqual(self.evaluate("./docs/boundary.json", "docs//boundary.json"),
                         self.evaluate("docs/boundary.json"))

    def test_partial_mapping_retains_known_candidates_and_exit_three(self):
        code, out, _ = self.invoke("--claims", CLAIMS, "--format", "json", "--",
                                   "unregistered.py", "docs/boundary.json")
        self.assertEqual(code, 3)
        report = json.loads(out)
        self.assertEqual(report["unmapped"], ["unregistered.py"])
        self.assertEqual(len(report["affected_claims"]), 1)

    def test_text_output_identifies_candidates_not_approval(self):
        before = (self.root / CLAIMS).read_bytes()
        code, out, _ = self.invoke("--claims", CLAIMS, "--", "docs/boundary.json")
        self.assertEqual(code, 0)
        self.assertIn("claim CT-STOCK-FR001", out)
        self.assertIn("再確認候補", out)
        self.assertIn("expectations: docs/boundary.json", out)
        self.assertEqual((self.root / CLAIMS).read_bytes(), before)
        self.assertIsNone(json.loads(before)["claims"][0]["approval"])

    def test_old_expectations_path_survives_a_rename(self):
        base = self.baseline()
        (self.root / "docs/boundary.json").rename(self.root / "docs/new-boundary.json")
        self.data["claims"][0]["boundary_cases"] = "docs/new-boundary.json"
        self.write_claims()
        report = self.evaluate("docs/boundary.json", base=base)
        claim, = report["affected_claims"]
        self.assertEqual(claim["change"], "retained")
        self.assertEqual(claim["reasons"], [])
        self.assertEqual(claim["previous"]["reasons"],
                         [{"file": "docs/boundary.json", "role": "expectations"}])
        self.assertEqual(report["unmapped"], [])

    def test_added_and_removed_claims_are_reported(self):
        base = self.baseline()
        self.data["claims"][0]["id"] = "CT-STOCK-NEW"
        self.write_claims()
        report = self.evaluate(CLAIMS, base=base)
        self.assertEqual([(c["id"], c["change"]) for c in report["affected_claims"]],
                         [("CT-STOCK-FR001", "removed"), ("CT-STOCK-NEW", "added")])

    def test_base_sidecar_path_can_be_overridden(self):
        base = self.baseline()
        (base / CLAIMS).rename(base / "docs/old-claims.json")
        report = self.evaluate("docs/old-claims.json", base=base, base_claims="docs/old-claims.json")
        claim, = report["affected_claims"]
        self.assertEqual(claim["change"], "retained")
        self.assertIn({"file": "docs/old-claims.json", "role": "claim_manifest"},
                      claim["previous"]["reasons"])
        self.assertEqual(report["unmapped"], [])

    def test_custom_project_config_is_respected(self):
        (self.root / "specbridge.json").rename(self.root / "custom.json")
        report = impact(self.root, "custom.json", ["custom.json"], claims=CLAIMS)
        self.assertEqual(len(report["affected_claims"]), 1)
        self.assertEqual(report["unmapped"], [])

    def test_claim_roots_follow_declared_transitive_dependencies(self):
        (self.root / "validator.py").write_text("# declared comparator input\n")
        (self.root / "policy.json").write_text("{}\n")
        graph = {"schema": 1, "revision": "r1", "dependencies": {
            "docs/boundary.json": ["validator.py"], "validator.py": ["policy.json"],
            "policy.json": ["validator.py"],
        }}
        (self.root / "deps.json").write_text(json.dumps(graph))
        report = self.evaluate("policy.json", dependencies="deps.json", revision="r1")
        claim, = report["affected_claims"]
        self.assertEqual(claim["reasons"], [{"file": "policy.json", "role": "indirect"}])
        self.assertEqual(report["unmapped"], [])
        self.assertEqual(self.evaluate("policy.json")["unmapped"], ["policy.json"])
        report = self.evaluate("deps.json", dependencies="deps.json", revision="r1")
        self.assertEqual(report["affected_claims"][0]["reasons"],
                         [{"file": "deps.json", "role": "dependencies"}])

    def test_input_errors_do_not_silently_disable_claim_lookup(self):
        cases = [
            ("--claims", "missing.json", "docs/boundary.json"),
            ("--claims", "../outside.json", "docs/boundary.json"),
            ("--base-claims", CLAIMS, "docs/boundary.json"),
            ("--base", str(self.baseline()), "--base-claims", CLAIMS, "docs/boundary.json"),
            ("--claims", CLAIMS, "--base-claims", CLAIMS, "docs/boundary.json"),
        ]
        for args in cases:
            with self.subTest(args=args):
                code, _, error = self.invoke(*args)
                self.assertEqual(code, 2)
                self.assertIn("input error", error)

    def test_missing_base_sidecar_is_not_assumed_to_be_reviewed(self):
        base = self.baseline()
        (base / CLAIMS).unlink()
        code, _, error = self.invoke("--claims", CLAIMS, "--base", str(base), "docs/boundary.json")
        self.assertEqual(code, 2)
        self.assertIn("input error", error)

    def test_invalid_claim_schema_is_an_input_error(self):
        self.data["schema"] = "specbridge.claim-transfer/2"
        self.write_claims()
        code, _, error = self.invoke("--claims", CLAIMS, "docs/boundary.json")
        self.assertEqual(code, 2)
        self.assertIn("input error", error)


if __name__ == "__main__":
    unittest.main()
