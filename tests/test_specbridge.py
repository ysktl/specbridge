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
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))

    def test_impact_shared_and_exclusive_dependencies(self):
        from specbridge.impact import impact
        rule = self.root / "docs/rules/stock.md"
        other = rule.with_name("other.md")
        other.write_text(rule.read_text().replace("RULE-STOCK-001", "RULE-STOCK-002")
                         .replace("native/reserve.c", "native/other.c"))
        (self.root / "native/other.c").touch()
        manifest = json.loads((self.root / "specbridge.json").read_text())
        manifest["rules"].append("docs/rules/other.md")
        (self.root / "custom.json").write_text(json.dumps(manifest))
        report = impact(self.root, "custom.json", ["./native/reserve.c", "native/reserve.c"])
        self.assertEqual(report["affected"], [
            {"rule": "RULE-STOCK-001", "context": "stock", "requirements": ["FR-001", "FR-002"],
             "reasons": [{"role": "c", "file": "native/reserve.c"}]}])
        for path in ("custom.json", "docs/requirements.md", "docs/architecture.md", "scala/adapter/src/main/scala/Check.scala"):
            self.assertEqual(len(impact(self.root, "custom.json", [path])["affected"]), 2)

    def test_impact_cli_keeps_known_results_with_unmapped_paths(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["impact", str(self.root), "deleted.c", "docs/rules/stock.md",
                                   "--format", "json"]), 3)
        report = json.loads(out.getvalue())
        self.assertEqual(report["unmapped"], ["deleted.c"])
        self.assertEqual(report["affected"][0]["rule"], "RULE-STOCK-001")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["impact", str(self.root), "../outside"]), 2)

    def test_base_tracks_renames_and_removed_ids(self):
        from specbridge.impact import impact
        base = self.root.parent / "base"
        shutil.copytree(self.root, base)
        path = self.root / "docs/rules/stock.md"
        (self.root / "native/reserve.c").rename(self.root / "native/new.c")
        path.write_text(path.read_text().replace("native/reserve.c", "native/new.c"))
        changed = ["native/reserve.c", "native/new.c"]
        result = impact(self.root, "specbridge.json", changed, base=base)
        self.assertEqual(result["unmapped"], [])
        item, = result["affected"]
        self.assertEqual(item["previous"]["reasons"][0]["file"], changed[0])
        self.assertEqual(item["reasons"][0]["file"], changed[1])
        path.write_text(path.read_text().replace("RULE-STOCK-001", "RULE-STOCK-002"))
        result = impact(self.root, "specbridge.json", changed, base=base)
        self.assertEqual([i["change"] for i in result["affected"]], ["removed", "added"])

    def test_transitive_dependencies_with_cycle(self):
        from specbridge.impact import impact
        for name in ("shared.h", "nested.h"):
            (self.root / name).touch()
        for filename in ("docs/architecture.md", "docs/rules/stock.md"):
            file = self.root / filename
            original = file.read_text()
            other = original.replace('"context": "stock"', '"context": "orders"').replace(
                "RULE-STOCK-001", "RULE-ORDERS-001")
            file.write_text(original + "\n" + other)
        graph = {"schema": 1, "revision": "abc", "dependencies": {
            "native/reserve.c": ["shared.h"], "shared.h": ["nested.h"], "nested.h": ["shared.h"]}}
        (self.root / "deps.json").write_text(json.dumps(graph))
        result = impact(self.root, "specbridge.json", ["nested.h"], dependencies="deps.json", revision="abc")
        self.assertEqual([i["context"] for i in result["affected"]], ["orders", "stock"])
        self.assertEqual(result["affected"][0]["reasons"], [{"file": "nested.h", "role": "indirect"}])
        with self.assertRaises(Invalid):
            impact(self.root, "specbridge.json", ["nested.h"], dependencies="deps.json", revision="old")
        graph["dependencies"]["shared.h"] = ["../outside"]
        (self.root / "deps.json").write_text(json.dumps(graph))
        with self.assertRaises(Invalid):
            impact(self.root, "specbridge.json", ["nested.h"], dependencies="deps.json", revision="abc")

    def deps(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = main(["deps", str(self.root), *args])
        return code, out.getvalue()

    def test_depfile_parsing_keeps_project_files_only(self):
        from specbridge.deps import build_graph
        for name in ("native/my lib.h", "native/shared.h"):
            (self.root / name).touch()
        (self.root / "build.d").write_text(
            "build/reserve.o: native/reserve.c /usr/include/stdio.h \\\n"
            f" native/my\\ lib.h ./native/shared.h {self.root}/native/shared.h \\\n"
            " native/../native/reserve.c\n/usr/include/stdio.h:\nnative/shared.h:\n")
        graph, external = build_graph(self.root, ["build.d"], "r1")
        self.assertEqual(graph, {"schema": 1, "revision": "r1", "dependencies": {
            "native/reserve.c": ["native/my lib.h", "native/shared.h"]}})
        self.assertEqual(external, 1)
        for text in ("native/reserve.c native/shared.h\n", "a.o: /usr/src/x.c\n", "a.o: native/missing.h\n"):
            (self.root / "bad.d").write_text(text)
            with self.subTest(text=text), self.assertRaises(Invalid):
                build_graph(self.root, ["bad.d"], "r1")

    def test_lake_dependencies_can_be_checked_with_a_c_depfile(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch

        (self.root / "build.d").write_text("result.o: native/reserve.c\n")
        (self.root / "deps.json").write_text(json.dumps({
            "schema": 1, "revision": "r1",
            "dependencies": {"formal/Oracle.lean": [], "native/reserve.c": []},
        }))
        with patch("specbridge.deps.subprocess.run", return_value=CompletedProcess(
                [], 0, "/toolchain/Init.lean\n./SpecBridge/Reservation.lean\n", "")) as lean:
            code, out = self.deps("build.d", "formal/Oracle.lean", "--lake", "formal",
                                  "--revision", "r1", "--check", "deps.json", "--format", "json")
        self.assertEqual(lean.call_args.args[0][:4], ["lake", "env", "lean", "--src-deps"])
        self.assertEqual(lean.call_args.kwargs["cwd"], self.root / "formal")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["missing"], [{
            "source": "formal/Oracle.lean", "dependency": "formal/SpecBridge/Reservation.lean",
        }])

    def test_deps_check_finds_unregistered_edge_from_real_compiler(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("no C compiler")
        import subprocess
        source = self.root / "native/reserve.c"
        (self.root / "native/shared.h").write_text("#define SHARED 1\n")
        source.write_text('#include "shared.h"\n' + source.read_text())
        subprocess.run([compiler, "-std=c11", "-MD", "-MP", "-MF", "build.d", "-c", "native/reserve.c",
                        "-o", "reserve.o"], cwd=self.root, check=True)
        code, out = self.deps("build.d", "--revision", "r1")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["dependencies"], {"native/reserve.c": ["native/shared.h"]})
        (self.root / "deps.json").write_text(json.dumps(
            {"schema": 1, "revision": "r1", "dependencies": {"native/reserve.c": ["native/reserve.c"]}}))
        code, out = self.deps("build.d", "--revision", "r1", "--check", "deps.json", "--format", "json")
        report = json.loads(out)
        self.assertEqual((code, report["status"]), (1, "missing"))
        self.assertEqual(report["missing"], [{"source": "native/reserve.c", "dependency": "native/shared.h"}])
        self.assertEqual(report["unobserved"], [{"source": "native/reserve.c", "dependency": "native/reserve.c"}])
        (self.root / "deps.json").write_text(self.deps("build.d", "--revision", "r1")[1])
        self.assertEqual(self.deps("build.d", "--revision", "r1", "--check", "deps.json")[0], 0)
        self.assertEqual(self.deps("build.d", "--revision", "r2", "--check", "deps.json")[0], 2)
        from specbridge.impact import impact
        hit, = impact(self.root, "specbridge.json", ["native/shared.h"],
                      dependencies="deps.json", revision="r1")["affected"]
        self.assertEqual(hit["reasons"], [{"file": "native/shared.h", "role": "indirect"}])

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
