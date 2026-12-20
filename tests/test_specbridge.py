import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from specbridge.__main__ import Invalid, analyze, collect, main, scan_markdown
from scripts.verify_demo import audit, check_acceptance

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class CheckerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "example"
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp"))

    def test_reference_is_design_lint_only(self):
        self.assertEqual(collect(self.root), [])
        with contextlib.redirect_stdout(io.StringIO()) as s:
            self.assertEqual(main([str(self.root), "--format", "json"]), 0)
        self.assertEqual(json.loads(s.getvalue())["status"], "no_known_design_findings")

    def test_architecture_change_leaves_proof_untouched(self):
        codes = {f.code for f in collect(self.root, "specbridge-drift.json")}
        self.assertEqual(codes, {"ARCH001", "SPEC001", "ARCH002", "SPEC002",
                                 "ARCH003", "SPEC003", "BOUND001"})

    def test_bounded_model_narrower_than_intent(self):
        rule = {"id": "RULE-STOCK-001",
                "intent": {"at_most_one_effect": False, "no_lost_acknowledged": False,
                           "nonnegative_stock": False, "max_stock": 16},
                "model": {"stock_max": 15}}
        arch = {"native_stock_max": 16}
        self.assertEqual([x.code for x in analyze(rule, arch, "x", 3)], ["SPEC004"])

    def test_uncovered_requirement_is_reported(self):
        with (self.root / "docs/requirements.md").open("a") as f:
            f.write("\n## NFR-010 An unmodeled requirement\n")
        self.assertEqual([x.code for x in collect(self.root)], ["TRACE001"])

    def test_unknown_requirement_fails_closed(self):
        p = self.root / "docs/rules/stock.md"
        p.write_text(p.read_text().replace('"FR-002"', '"FR-999"'))
        with self.assertRaisesRegex(Invalid, "requirements"):
            collect(self.root)

    def test_duplicate_json_key_fails_closed(self):
        p = self.root / "specbridge.json"
        p.write_text(p.read_text().replace('"schema": 1', '"schema": 1, "schema": 1'))
        with self.assertRaisesRegex(Invalid, "duplicate key"):
            collect(self.root)

    def test_duplicate_rule_across_files_rejected(self):
        p = self.root / "specbridge.json"
        manifest = json.loads(p.read_text())
        manifest["rules"] *= 2
        p.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(Invalid, "duplicate rule"):
            collect(self.root)

    def test_symlink_pointing_outside_rejected(self):
        p = self.root / "native/reserve.c"
        p.unlink()
        p.symlink_to(EXAMPLE / "native/reserve.c")
        with self.assertRaisesRegex(Invalid, "outside repository"):
            collect(self.root)

    def test_path_traversal_rejected(self):
        p = self.root / "specbridge.json"
        p.write_text(p.read_text().replace("docs/architecture.md", "../example/docs/architecture.md"))
        with self.assertRaisesRegex(Invalid, "unsafe path"):
            collect(self.root)

    def test_only_real_fenced_contracts_and_requirement_rows(self):
        raw = """# Text
~~~~text
| FR-010 | fake |
```specbridge
{}
```
~~~~
| FR-020 | real |
  ~~~specbridge
{}
  ~~~
"""
        self.assertEqual([(k, x) for k, _, x in scan_markdown(raw)], [("requirement", "FR-020"), ("contract", "{}")])

    def test_nonrecognized_architecture_value_is_not_green(self):
        p = self.root / "docs/architecture.md"
        p.write_text(p.read_text().replace('"delivery": "once"', '"delivery": "probably_once"'))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(self.root)]), 2)

    def test_axiom_audit_rejects_sorry_and_unknown_axiom(self):
        baseline = "'SpecBridge.reserve_complete' depends on axioms: [propext]\n"
        audit(baseline + "'SpecBridge.reserve_sound' depends on axioms: [propext, Quot.sound]")
        for axiom in ("sorryAx", "Project.trustMe"):
            with self.subTest(axiom=axiom), self.assertRaisesRegex(RuntimeError, "unexpected axioms"):
                audit(baseline + f"'SpecBridge.reserve_sound' depends on axioms: [{axiom}]")

    def test_common_model_bug_fails_independent_acceptance(self):
        cases = "0 0 reject\n0 1 reject\n1 1 0\n1 2 reject\n16 1 16\n"
        with self.assertRaisesRegex(RuntimeError, "independent acceptance"):
            check_acceptance(cases)


if __name__ == "__main__":
    unittest.main()
