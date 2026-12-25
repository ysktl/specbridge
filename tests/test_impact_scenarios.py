"""Compare impact candidates with independently specified review targets."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from specbridge.__main__ import main

EXAMPLE = Path(__file__).resolve().parents[1] / "example"


class ImpactScenarios(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "current"
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        rule = self.root / "docs/rules/stock.md"
        other = rule.read_text().replace("RULE-STOCK-001", "RULE-ORDERS-001").replace(
            '"context": "stock"', '"context": "orders"').replace("native/reserve.c", "native/orders.c")
        (rule.parent / "orders.md").write_text(other)
        architecture = self.root / "docs/architecture.md"
        original = architecture.read_text()
        architecture.write_text(original + "\n" + original.replace('"context": "stock"', '"context": "orders"'))
        (self.root / "native/orders.c").write_text('#include "shared.h"\n')
        source = self.root / "native/reserve.c"
        source.write_text('#include "shared.h"\n' + source.read_text())
        (self.root / "native/shared.h").write_text("/* shared */\n")
        config = self.root / "specbridge.json"
        data = json.loads(config.read_text())
        data["rules"].append("docs/rules/orders.md")
        config.write_text(json.dumps(data))
        self.graph = {"schema": 1, "revision": "r1", "dependencies": {
            "native/reserve.c": ["native/shared.h"], "native/orders.c": ["native/shared.h"]}}
        (self.root / "deps.json").write_text(json.dumps(self.graph))

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = main(list(args))
        return code, json.loads(out.getvalue()) if out.getvalue() else None

    def test_changed_files_and_fallback(self):
        # Owner routing is deliberately outside the current impact schema.
        targets = {
            "docs/requirements.md": {"RULE-ORDERS-001", "RULE-STOCK-001"},
            "docs/rules/stock.md": {"RULE-STOCK-001"},
            "native/shared.h": {"RULE-ORDERS-001", "RULE-STOCK-001"},
            "native/orders.c": {"RULE-ORDERS-001"},
        }
        code, report = self.invoke(str(self.root), "--format", "json")
        self.assertEqual((code, report["status"]), (0, "no_known_design_findings"))
        for path, expected in targets.items():
            with self.subTest(path=path):
                code, report = self.invoke("impact", str(self.root), path, "--dependencies", "deps.json",
                                           "--revision", "r1", "--format", "json")
                self.assertEqual(code, 0)
                self.assertEqual({item["rule"] for item in report["affected"]}, expected)
        code, report = self.invoke("impact", str(self.root), "unregistered.c", "native/orders.c",
                                   "--dependencies", "deps.json", "--revision", "r1", "--format", "json")
        self.assertEqual(code, 3)
        self.assertEqual(report["unmapped"], ["unregistered.c"])
        self.assertEqual([item["rule"] for item in report["affected"]], ["RULE-ORDERS-001"])
        code, _ = self.invoke("impact", str(self.root), "native/shared.h", "--dependencies", "deps.json",
                              "--revision", "wrong", "--format", "json")
        self.assertEqual(code, 2)

    def test_rename_and_delete_using_both_revisions(self):
        base = self.root.parent / "base"
        shutil.copytree(self.root, base)
        (self.root / "native/orders.c").rename(self.root / "native/new-orders.c")
        rule = self.root / "docs/rules/orders.md"
        rule.write_text(rule.read_text().replace("native/orders.c", "native/new-orders.c"))
        self.graph["revision"] = "r2"
        self.graph["dependencies"]["native/new-orders.c"] = self.graph["dependencies"].pop("native/orders.c")
        (self.root / "deps.json").write_text(json.dumps(self.graph))
        code, report = self.invoke("impact", str(self.root), "native/orders.c", "native/new-orders.c",
                                   "--base", str(base), "--dependencies", "deps.json", "--revision", "r2",
                                   "--base-dependencies", "deps.json", "--base-revision", "r1", "--format", "json")
        self.assertEqual(code, 0)
        item, = report["affected"]
        self.assertEqual((item["rule"], item["change"]), ("RULE-ORDERS-001", "retained"))
        self.assertEqual(item["previous"]["reasons"], [{"file": "native/orders.c", "role": "c"}])
        self.assertEqual(item["reasons"], [{"file": "native/new-orders.c", "role": "c"}])

    def test_missing_observed_dependency_requires_full_check(self):
        if not shutil.which("cc"):
            self.skipTest("C compiler unavailable")
        import subprocess
        subprocess.run(["cc", "-MM", "-MF", "observed.d", "native/orders.c"], cwd=self.root, check=True)
        self.graph["dependencies"]["native/orders.c"] = []
        (self.root / "deps.json").write_text(json.dumps(self.graph))
        code, report = self.invoke("deps", str(self.root), "observed.d", "--revision", "r1",
                                   "--check", "deps.json", "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(report["missing"], [{"source": "native/orders.c", "dependency": "native/shared.h"}])

    def test_sbt_cross_module_edges_reach_the_rule(self):
        # The shape `sbt specbridgeDeps` writes for the contract/adapter build.
        adapter = "scala/adapter/src/main/scala/Check.scala"
        grid, report_src = "scala/contract/src/main/scala/Grid.scala", "scala/contract/src/main/scala/Report.scala"
        (self.root / "scala.d").write_text(
            f"scala-classes: {adapter} {grid} {report_src}\n"
            f"scala-classes: {grid} {report_src}\n"
            f"scala-classes: {report_src}\n")
        code, graph = self.invoke("deps", str(self.root), "scala.d", "--revision", "r1", "--format", "json")
        self.assertEqual((code, graph["dependencies"][adapter]), (0, [grid, report_src]))
        (self.root / "scala.json").write_text(json.dumps(graph))
        code, found = self.invoke("impact", str(self.root), "--dependencies", "scala.json", "--revision", "r1",
                                  "--format", "json", report_src)
        self.assertEqual(code, 0)
        self.assertEqual({a["rule"]: a["reasons"] for a in found["affected"]},
                         {r: [{"file": report_src, "role": "indirect"}] for r in ("RULE-ORDERS-001", "RULE-STOCK-001")})
        # Without the observed graph a contract-only change maps to no rule: run everything.
        code, found = self.invoke("impact", str(self.root), "--format", "json", report_src)
        self.assertEqual((code, found["affected"], found["unmapped"]), (3, [], [report_src]))


if __name__ == "__main__":
    unittest.main()
