import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from specbridge.__main__ import main


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        example = Path(__file__).resolve().parents[1] / "example"
        shutil.copytree(example, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        self.entry = {
            "rule": "RULE-STOCK-001", "environment": "local", "check": "boundary",
            "owner": "stock-team", "source": "CI run 123", "version": "artifact-123",
            "expires_at": "2030-01-01T00:00:00Z", "conditions": {"cases": "289"},
            "toolchain": {"cc": "compiler version"}, "files": [],
        }
        self.write_manifest()
        (self.root / "native/direct.h").write_text("/* direct */\n")
        (self.root / "native/transitive.h").write_text("/* transitive */\n")
        self.write_graph("first")
        code, registry = self.invoke("record")
        self.assertEqual(code, 0)
        (self.root / "registry.json").write_text(json.dumps(registry))

    def write_manifest(self):
        (self.root / "inputs.json").write_text(json.dumps({
            "schema": "specbridge.evidence-inputs/1", "entries": [self.entry],
        }))

    def write_graph(self, revision):
        (self.root / "graph.json").write_text(json.dumps({
            "schema": 1, "revision": revision,
            "dependencies": {"native/reserve.c": ["native/direct.h"],
                             "native/direct.h": ["native/transitive.h"]},
        }))

    def invoke(self, mode, now="2029-01-01T00:00:00Z", revision="first"):
        args = ["evidence", mode, str(self.root), "--manifest", "inputs.json",
                "--dependencies", "graph.json", "--revision", revision]
        if mode == "check":
            args.extend(["--registry", "registry.json", "--now", now])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = main(args)
        return code, json.loads(output.getvalue())

    def test_revisions_with_same_inputs_are_reusable(self):
        self.write_graph("second")
        code, report = self.invoke("check", revision="second")
        self.assertEqual((code, report["entries"][0]["reasons"]), (0, []))

    def test_changed_inputs_and_expiration_are_reported_per_check(self):
        requirement = self.root / "docs/requirements.md"
        with requirement.open("a") as stream:
            stream.write("\n追加の規範文。\n")
        (self.root / "native/transitive.h").write_text("/* changed */\n")
        self.entry["toolchain"]["cc"] = "new compiler version"
        self.write_manifest()

        code, report = self.invoke("check", now=self.entry["expires_at"])
        self.assertEqual(code, 3)
        item, = report["entries"]
        self.assertEqual((item["rule"], item["environment"], item["check"]),
                         ("RULE-STOCK-001", "local", "boundary"))
        self.assertEqual(item["reasons"], [
            {"code": "expired", "expires_at": self.entry["expires_at"]},
            {"code": "metadata_changed", "field": "toolchain"},
            {"code": "input_changed", "file": "docs/requirements.md"},
            {"code": "input_changed", "file": "native/transitive.h"},
        ])

    def test_new_environment_cannot_reuse_other_environment(self):
        self.entry["environment"] = "staging"
        self.write_manifest()
        code, report = self.invoke("check")
        self.assertEqual(code, 3)
        self.assertEqual({entry["environment"]: entry["reasons"] for entry in report["entries"]}, {
            "local": [{"code": "check_removed"}],
            "staging": [{"code": "missing_evidence"}],
        })
