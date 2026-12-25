"""Runtime snapshot v1: design, model and observed deployment are compared independently."""
import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from specbridge.__main__ import main
from specbridge.adapters import cloudflare_queues
from specbridge.core import Invalid
from scripts.export_cloudflare import export

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "example"
FIXTURES = REPO / "tests/fixtures/runtime"
NOW = "2026-12-21T00:00:00Z"
TARGET = "runtime/stock-staging.json"


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


class RuntimeCompareTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "example"
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))

    def compare(self, snapshot, *extra, root=None):
        code, out, err = run(["compare-runtime", str(root or self.root), "--target", TARGET,
                              "--snapshot", str(FIXTURES / snapshot), "--now", NOW, "--format", "json", *extra])
        return code, (json.loads(out) if out else None), err

    def items(self, report):
        return {i["id"]: i["status"] for i in report["items"]}

    def set_delivery(self, design=None, model=None):
        if design:
            p = self.root / "docs/architecture.md"
            p.write_text(p.read_text().replace('"delivery": "once"', f'"delivery": "{design}"'))
        if model:
            p = self.root / "docs/rules/stock.md"
            p.write_text(p.read_text().replace('"delivery": "once"', f'"delivery": "{model}"'))

    def test_batch_preserves_other_targets_when_one_is_stale_or_invalid(self):
        target = json.loads((self.root / TARGET).read_text())
        snapshot = json.loads((FIXTURES / "snapshot-once.json").read_text())
        (self.root / "runtime/prod.json").write_text(json.dumps({**target, "environment": "prod"}))
        (self.root / "runtime/staging-snapshot.json").write_text(json.dumps(snapshot))
        (self.root / "runtime/prod-snapshot.json").write_text(json.dumps({
            **snapshot, "environment": "prod", "observed_at": "2026-12-01T00:00:00Z",
        }))
        entries = [
            {"target": TARGET, "snapshot": "runtime/staging-snapshot.json"},
            {"target": "runtime/prod.json", "snapshot": "runtime/prod-snapshot.json"},
        ]
        manifest = self.root / "batch.json"
        args = ["refresh-runtime", str(self.root), "--manifest", "batch.json", "--now", NOW]
        manifest.write_text(json.dumps({"schema": 1, "targets": entries}))
        code, out, err = run(args)
        self.assertEqual(code, 3, err)
        first, second = json.loads(out)["targets"]
        self.assertEqual((first["status"], first["refresh"]), ("match", []))
        self.assertEqual((second["environment"], second["refresh"][0]["acquire"]), ("prod", "snapshot"))
        self.assertIn("stale", second["refresh"][0]["reasons"][0])

        entries[0]["snapshot"] = "../missing.json"
        manifest.write_text(json.dumps({"schema": 1, "targets": entries}))
        code, out, err = run(args)
        self.assertEqual(code, 2, err)
        first, second = json.loads(out)["targets"]
        self.assertEqual(first["status"], "invalid")
        self.assertEqual(second["status"], "unverified")

    def test_batch_clock_only_expires_shorter_lived_environment(self):
        target = json.loads((self.root / TARGET).read_text())
        prod = {**target, "environment": "prod", "max_age_seconds": 3600}
        snapshot = json.loads((FIXTURES / "snapshot-once.json").read_text())
        runtime = self.root / "runtime"
        (runtime / "prod.json").write_text(json.dumps(prod))
        (runtime / "prod-snapshot.json").write_text(json.dumps({
            **snapshot, "environment": "prod", "observed_at": "2026-12-21T03:00:00Z",
        }))
        manifest = json.loads((runtime / "refresh.json").read_text())
        manifest["targets"].append({"target": "runtime/prod.json", "snapshot": "runtime/prod-snapshot.json"})
        (runtime / "batch.json").write_text(json.dumps(manifest))
        for now, expected in [("2026-12-21T03:30:00Z", "match"), ("2026-12-21T04:30:00Z", "unverified")]:
            with self.subTest(now=now):
                code, out, err = run(["refresh-runtime", str(self.root), "--manifest",
                                      "runtime/batch.json", "--now", now])
                self.assertEqual(code, 1, err)
                staging, prod_result = json.loads(out)["targets"]
                self.assertEqual((staging["status"], staging["refresh"]), ("mismatch", []))
                self.assertEqual(prod_result["status"], expected)
                self.assertEqual(bool(prod_result["refresh"]), expected == "unverified")

    def test_all_three_agree_matches_only_observed_scope(self):
        code, report, _ = self.compare("snapshot-once.json")
        self.assertEqual((code, report["status"]), (0, "match"))
        self.assertEqual(self.items(report), {"delivery": "match"})
        self.assertIn("本番リリース許可ではない", report["limits"])

    def test_redelivery_is_mismatch_without_touching_proof_or_code(self):
        tracked = [self.root / p for p in ("formal/SpecBridge/Reservation.lean", "native/reserve.c", "scala/adapter/src/main/scala/Check.scala")]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in tracked]
        self.assertEqual(run([str(self.root)])[0], 0, "design lint alone stays green")
        code, report, _ = self.compare("snapshot-redelivery.json")
        self.assertEqual(code, 1)
        delivery = report["items"][0]
        self.assertEqual(delivery["status"], "mismatch")
        self.assertEqual(delivery["differences"], ["design=once, observed=at_least_once",
                                                   "model=once, observed=at_least_once"])
        self.assertEqual(delivery["observed"]["basis"], "provider_contract")
        self.assertEqual(delivery["observed"]["depends_on"][0]["basis"], "config")
        self.assertIn("ACKが失われる", delivery["witness"])
        self.assertEqual(self.items(report)["effect_once_under_redelivery"], "unverified")
        self.assertEqual(report["scope"]["deployed_revision"], "rev-0002")
        self.assertEqual(before, [hashlib.sha256(p.read_bytes()).hexdigest() for p in tracked])

    def test_patching_only_the_design_document_still_mismatches(self):
        self.set_delivery(design="at_least_once")
        code, report, _ = self.compare("snapshot-redelivery.json")
        self.assertEqual(code, 1)
        self.assertEqual(report["items"][0]["differences"], ["model=once, observed=at_least_once"])

    def test_changing_both_annotations_leaves_effect_unverified(self):
        self.set_delivery(design="at_least_once", model="at_least_once")
        code, report, _ = self.compare("snapshot-redelivery.json")
        self.assertEqual(code, 3)
        self.assertEqual(self.items(report), {"delivery": "match", "effect_once_under_redelivery": "unverified"})
        self.assertIn("Lean定理が配送履歴を扱うことは検証していない", report["items"][0]["model_note"])

    def test_unusable_evidence_is_never_a_match(self):
        cases = {
            "missing": ("snapshot-missing-delivery.json", ()),
            "stale": ("snapshot-stale.json", ()),
            "other environment": ("snapshot-other-environment.json", ()),
            "other revision": ("snapshot-once.json", ("--revision", "rev-9999")),
            "future": ("snapshot-once.json", ("--now", "2026-12-20T00:00:00Z")),
        }
        for label, (snapshot, extra) in cases.items():
            with self.subTest(label):
                code, report, _ = self.compare(snapshot, *extra)
                self.assertEqual((code, report["status"]), (3, "unverified"))
                self.assertNotIn("match", self.items(report).values())
        _, report, _ = self.compare("snapshot-other-environment.json")
        self.assertNotIn("observed", report["items"][0], "out-of-scope facts are not reused")

    def test_mismatch_wins_over_unverified_exit_code(self):
        code, report, _ = self.compare("snapshot-redelivery.json")
        self.assertEqual(code, 1)
        self.assertEqual(set(self.items(report).values()), {"mismatch", "unverified"})

    def test_invalid_snapshots_are_input_errors(self):
        for name in ("invalid-no-revision.json", "invalid-contract-without-config.json", "invalid-null-default.json"):
            with self.subTest(name):
                code, report, err = self.compare(name)
                self.assertEqual((code, report), (2, None))
                self.assertIn("input error", err)

    def test_same_fixture_twice_is_identical(self):
        first = run(["compare-runtime", str(self.root), "--target", TARGET, "--snapshot",
                     str(FIXTURES / "snapshot-redelivery.json"), "--now", NOW])
        second = run(["compare-runtime", str(self.root), "--target", TARGET, "--snapshot",
                      str(FIXTURES / "snapshot-redelivery.json"), "--now", NOW])
        self.assertEqual(first, second)
        self.assertEqual(self.compare("snapshot-redelivery.json"), self.compare("snapshot-redelivery.json"))

    def test_v01_lint_command_is_unchanged(self):
        self.assertEqual(run([str(self.root)])[0], 0)
        self.assertEqual(run([str(self.root), "--config", "specbridge-drift.json"])[0], 1)


class CloudflareAdapterTests(unittest.TestCase):
    def export_fixture(self):
        return json.loads((FIXTURES / "cloudflare-export.json").read_text())

    def test_normalized_export_matches_snapshot_fixture(self):
        expected = json.loads((FIXTURES / "snapshot-redelivery.json").read_text())
        self.assertEqual(cloudflare_queues.normalize(self.export_fixture(), "stock"), expected)

    def test_contract_alone_does_not_establish_delivery(self):
        data = self.export_fixture()
        data["queues"] = [q for q in data["queues"] if q["queue_name"] != "stock-reservations"]
        snapshot = cloudflare_queues.normalize(data, "stock")
        self.assertEqual(snapshot["facts"]["delivery"]["status"], "unknown")
        self.assertNotIn("queue_consumer", snapshot["facts"])

    def test_config_cannot_vouch_for_idempotency_or_durability(self):
        facts = cloudflare_queues.normalize(self.export_fixture(), "stock")["facts"]
        for key in ("acknowledgement", "dedup", "recovery"):
            self.assertEqual(facts[key]["status"], "unknown")

    def test_split_deployment_is_rejected(self):
        data = self.export_fixture()
        data["deployments"][0]["versions"] = [{"version_id": "a", "percentage": 90},
                                              {"version_id": "b", "percentage": 10}]
        with self.assertRaisesRegex(Invalid, "splits traffic"):
            cloudflare_queues.normalize(data, "stock")

    def test_export_keeps_only_whitelisted_fields(self):
        responses = {
            "/accounts/acc/queues": {"success": True, "result_info": {"total_pages": 1}, "result": [{
                "queue_name": "stock-reservations", "queue_id": "q1", "created_on": "x",
                "consumers": [{"type": "worker", "script_name": "w", "consumer_id": "c1",
                               "settings": {"max_retries": 3, "unknown_secret": "s"}}]},
                {"queue_name": "unrelated-billing", "consumers": [{"type": "worker", "script_name": "other"}]}]},
            "/accounts/acc/workers/scripts/w/deployments": {"success": True, "result": {"deployments": [{
                "id": "d1", "created_on": "2026-12-19T08:00:00Z", "author_email": "someone@example.com",
                "annotations": {"workers/message": "m"}, "source": "wrangler", "strategy": "percentage",
                "versions": [{"version_id": "v1", "percentage": 100}]}]}},
        }
        data = export("acc", "w", "staging", "token", fetch=lambda path, token, query=None: responses[path])
        raw = json.dumps(data)
        for leaked in ("someone@example.com", "unknown_secret", "token", "acc", "annotations", "consumer_id",
                       "unrelated-billing"):
            self.assertNotIn(leaked, raw)
        self.assertEqual(cloudflare_queues.normalize(data, "stock")["deployed_revision"], "v1")


class StagingEvidenceTests(unittest.TestCase):
    """Replays the committed read-only export from the Cloudflare staging deployment."""
    EVIDENCE = EXAMPLE / "runtime/evidence"

    def test_live_export_replays_to_committed_snapshot_and_report(self):
        export_data = json.loads((self.EVIDENCE / "cloudflare-staging-export.json").read_text())
        snapshot = json.loads((self.EVIDENCE / "cloudflare-staging-snapshot.json").read_text())
        self.assertEqual(cloudflare_queues.normalize(export_data, "stock"), snapshot)
        report = json.loads((self.EVIDENCE / "cloudflare-staging-report.json").read_text())
        code, out, _ = run(["compare-runtime", str(EXAMPLE), "--target", "runtime/cloudflare-staging.json",
                            "--snapshot", str(self.EVIDENCE / "cloudflare-staging-snapshot.json"),
                            "--revision", report["scope"]["deployed_revision"],
                            "--now", report["scope"]["evaluated_at"], "--format", "json"])
        self.assertEqual((code, json.loads(out)), (1, report))
        self.assertEqual(report["items"][0]["observed"]["depends_on"][0]["basis"], "config")


class FaultEvidenceTests(unittest.TestCase):
    """effect_once_under_redelivery is judged only from fault injection on the same deployed revision."""
    RUNTIME = EXAMPLE / "runtime/evidence"
    HISTORIES = EXAMPLE / "histories/evidence"
    REVISION = "dcc41b93-9eb5-401d-a557-f739cc78ea36"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def write(self, name, obj):
        path = self.tmp / name
        path.write_text(json.dumps(obj))
        return path

    def snapshot(self, **changes):
        obj = json.loads((self.RUNTIME / "cloudflare-staging-d1-snapshot.json").read_text())
        return self.write("snapshot.json", {**obj, **changes})

    def evidence(self, name="fault-injection-cloudflare-staging.json", **changes):
        return self.write("evidence.json", {**json.loads((self.HISTORIES / name).read_text()), **changes})

    def effect(self, snapshot, evidence, root=EXAMPLE):
        code, out, err = run(["compare-runtime", str(root), "--target", "runtime/cloudflare-staging.json",
                              "--snapshot", str(snapshot), "--fault-evidence", str(evidence),
                              "--now", "2026-12-21T01:03:00Z", "--format", "json"])
        if not out:
            return code, None, err
        report = json.loads(out)
        return code, next(i for i in report["items"] if i["id"] == "effect_once_under_redelivery"), err

    def test_refresh_plan_distinguishes_expiry_and_preserves_delivery_mismatch(self):
        for now, expected in [("2026-12-22T00:08:12Z", []),
                              ("2026-12-22T00:08:13Z", ["fault_injection"]),
                              ("2026-12-22T01:02:41Z", ["snapshot"])]:
            with self.subTest(now=now):
                code, out, err = run(["compare-runtime", str(EXAMPLE), "--target", "runtime/cloudflare-staging.json",
                                      "--snapshot", str(self.snapshot()), "--fault-evidence", str(self.evidence()),
                                      "--now", now, "--refresh-plan", "--format", "json"])
                self.assertEqual(code, 3 if expected == ["snapshot"] else 1, err)
                plan = json.loads(out)["refresh"]
                self.assertEqual([action["acquire"] for action in plan], expected)
                if plan:
                    self.assertIn("stale", plan[0]["reasons"][0])

    def test_live_export_and_fault_injection_replay_to_committed_report(self):
        export_data = json.loads((self.RUNTIME / "cloudflare-staging-d1-export.json").read_text())
        snapshot = json.loads((self.RUNTIME / "cloudflare-staging-d1-snapshot.json").read_text())
        self.assertEqual(cloudflare_queues.normalize(export_data, "stock"), snapshot)
        report = json.loads((self.RUNTIME / "cloudflare-staging-d1-report.json").read_text())
        code, out, _ = run(["compare-runtime", str(EXAMPLE), "--target", "runtime/cloudflare-staging.json",
                            "--snapshot", str(self.RUNTIME / "cloudflare-staging-d1-snapshot.json"),
                            "--revision", self.REVISION, "--now", report["scope"]["evaluated_at"],
                            "--fault-evidence", str(self.HISTORIES / "fault-injection-cloudflare-staging.json"),
                            "--format", "json"])
        self.assertEqual((code, json.loads(out)), (1, report))
        self.assertEqual({i["id"]: i["status"] for i in report["items"]},
                         {"delivery": "mismatch", "effect_once_under_redelivery": "match"})

    def test_evidence_from_another_revision_is_not_reused(self):
        code, item, _ = self.effect(self.snapshot(),
                                    self.HISTORIES / "fault-injection-cloudflare-staging-mutant.json")
        self.assertEqual(item["status"], "unverified")
        self.assertIn("deployed_revision", item["fault_evidence_problems"][0])
        self.assertNotIn("fault_injection", item)

    def test_violating_deployment_is_a_mismatch_with_the_observed_history(self):
        code, item, _ = self.effect(self.snapshot(deployed_revision="249be48d-b967-4156-91e3-c5b0cf1cfb69"),
                                    self.HISTORIES / "fault-injection-cloudflare-staging-mutant.json")
        self.assertEqual((code, item["status"]), (1, "mismatch"))
        self.assertIn("after_stock_commit", item["witness"])

    def test_simulated_queue_evidence_does_not_cover_a_deployment(self):
        _, item, _ = self.effect(self.snapshot(), self.HISTORIES / "fault-injection-reference.json")
        self.assertEqual(item["status"], "unverified")
        self.assertIn("模擬キュー", item["fault_evidence_problems"][0])

    def test_incomplete_or_out_of_scope_evidence_is_never_a_match(self):
        evidence = json.loads((self.HISTORIES / "fault-injection-cloudflare-staging.json").read_text())
        cases = {
            "incomplete": {"status": "incomplete", "outcomes": {"ok": 67, "violation": 0, "incomplete": 1}},
            "other environment": {"environment": "production"},
            "other component": {"deployment": {**evidence["deployment"], "script_name": "other"}},
            "smaller bounds": {"bounds": {**evidence["bounds"], "max_faults": 1}},
            "future": {"finished_at": "2026-12-22T00:00:00Z"},
        }
        for label, changes in cases.items():
            with self.subTest(label):
                _, item, _ = self.effect(self.snapshot(), self.evidence(**changes))
                self.assertEqual(item["status"], "unverified")

    def test_no_match_without_complete_unique_fault_plan_coverage(self):
        evidence = json.loads((self.HISTORIES / "fault-injection-cloudflare-staging.json").read_text())
        results = evidence["results"]
        outcomes = evidence["outcomes"]
        points = evidence["implementation"]["fault_points"]
        cases = {
            "zero executions": {"runs": 0, "results": [],
                                "outcomes": {"ok": 0, "violation": 0, "incomplete": 0}},
            "missing result list": {"results": None},
            "partial results": {"runs": len(results) - 1, "results": results[:-1],
                                "outcomes": {**outcomes, "ok": outcomes["ok"] - 1}},
            "duplicate plan": {"results": [*results[:-1], {**results[0], "run": results[-1]["run"]}]},
            "duplicate run id": {"results": [*results[:-1], {**results[-1], "run": results[0]["run"]}]},
            "invalid point": {"results": [{**results[0], "plan": {"A": ["unknown"], "B": []}}, *results[1:]]},
            "over fault budget": {"results": [{**results[0], "plan": {"A": [points[0]] * 3, "B": []}},
                                              *results[1:]]},
            "missing fault points": {"implementation": {**evidence["implementation"], "fault_points": []}},
            "duplicate fault points": {"implementation": {**evidence["implementation"],
                                                          "fault_points": [*points, points[0]]}},
            "wrong outcomes": {"outcomes": {**outcomes, "ok": 0}},
            "missing violation witness": {"results": [{**results[0], "outcome": "violation"}, *results[1:]],
                                          "outcomes": {**outcomes, "ok": outcomes["ok"] - 1, "violation": 1}},
            "missing incomplete summary": {"incomplete": None},
        }
        for label, changes in cases.items():
            with self.subTest(label):
                code, item, err = self.effect(self.snapshot(), self.evidence(**changes))
                self.assertEqual((code, item["status"]), (1, "unverified"), err)
                self.assertIn("fault coverage", item["fault_evidence_problems"][0])

        # Report ordering is irrelevant, provided the exact domain is covered.
        code, item, err = self.effect(self.snapshot(), self.evidence(results=list(reversed(results))))
        self.assertEqual((code, item["status"]), (1, "match"), err)

    def test_stale_snapshot_ignores_fault_evidence(self):
        code, out, _ = run(["compare-runtime", str(EXAMPLE), "--target", "runtime/cloudflare-staging.json",
                            "--snapshot", str(self.snapshot(observed_at="2026-12-01T00:00:00Z")),
                            "--fault-evidence", str(self.evidence()), "--now", "2026-12-21T01:03:00Z",
                            "--format", "json"])
        self.assertEqual(code, 3)
        self.assertEqual({i["status"] for i in json.loads(out)["items"]}, {"unverified"})

    def test_malformed_evidence_is_an_input_error(self):
        for changes in ({"check": "design_lint"}, {"status": "violations"}, {"deployment": {"versions": []}}):
            with self.subTest(changes):
                code, item, err = self.effect(self.snapshot(), self.evidence(**changes))
                self.assertEqual((code, item), (2, None))
                self.assertIn("input error", err)


if __name__ == "__main__":
    unittest.main()
