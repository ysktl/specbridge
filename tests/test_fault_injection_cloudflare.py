"""Offline checks of the staging fault-injection harness and its committed evidence (no network)."""
import hashlib
import json
import unittest
from pathlib import Path

from scripts.inject_faults_cloudflare import fault_points, judge_run, plans

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "example/service/cloudflare/reserve_worker.js"
MUTANT = REPO / "tests/fixtures/service/cloudflare/reserve_worker_separate.js"
EVIDENCE = REPO / "example/histories/evidence"
MESSAGES = [{"id": "A", "quantity": 1}, {"id": "B", "quantity": 1}]


def delivery(at, mid, attempt, fault=None):
    return {"at": at, "business_id": mid, "attempt": attempt, "fault": fault}


def ack(mid, attempt, outcome, duplicate=0):
    return {"business_id": mid, "attempt": attempt, "outcome": outcome, "duplicate": duplicate}


class StagingHarnessTests(unittest.TestCase):
    def test_workers_declare_their_fault_points(self):
        self.assertEqual(fault_points(REFERENCE), ["received", "before_commit", "after_commit"])
        self.assertEqual(fault_points(MUTANT), ["received", "after_stock_commit", "after_commit"])

    def test_plans_cover_fault_sequences_within_the_budget(self):
        all_plans = list(plans(["x", "y", "z"], ["A", "B"], 2))
        # None; one fault on A or B; two on A, two on B, or one each.
        self.assertEqual(len(all_plans), 1 + 3 + 3 + 9 + 9 + 9)
        self.assertEqual(all_plans[0], {"A": [], "B": []})
        self.assertTrue(all(sum(map(len, p.values())) <= 2 for p in all_plans))

    def test_redelivered_after_commit_is_a_duplicate_not_a_second_effect(self):
        plan = {"A": ["after_commit"], "B": []}
        outcome, details = judge_run(1, MESSAGES, plan,
                                     [delivery(1, "A", 1, "after_commit"), delivery(2, "B", 1), delivery(3, "A", 2)],
                                     [ack("B", 1, "rejected"), ack("A", 2, "accepted", 1)],
                                     {"A": "accepted", "B": "rejected"}, 0)
        self.assertEqual(outcome, "ok")
        self.assertEqual([d["message"] for d in details["deliveries"]], ["A", "B", "A"])

    def test_double_decrement_is_a_violation(self):
        plan = {"A": ["after_stock_commit"], "B": []}
        outcome, details = judge_run(2, MESSAGES, plan,
                                     [delivery(1, "A", 1, "after_stock_commit"), delivery(2, "A", 2), delivery(3, "B", 1)],
                                     [ack("A", 2, "accepted"), ack("B", 1, "rejected")],
                                     {"A": "accepted", "B": "rejected"}, 0)
        self.assertEqual(outcome, "violation")
        self.assertIn("at_most_one_effect", details["violations"])

    def test_unreached_fault_point_is_reported_not_failed(self):
        # The mutant's duplicate path returns before after_stock_commit: the second fault cannot fire.
        plan = {"A": ["after_commit", "after_stock_commit"], "B": []}
        outcome, details = judge_run(1, MESSAGES, plan,
                                     [delivery(1, "A", 1, "after_commit"), delivery(2, "B", 1), delivery(3, "A", 2)],
                                     [ack("B", 1, "rejected"), ack("A", 2, "accepted", 1)],
                                     {"A": "accepted", "B": "rejected"}, 0)
        self.assertEqual((outcome, details["unfired"]), ("ok", {"A": ["after_stock_commit"]}))

    def test_fault_out_of_plan_or_missing_ack_is_incomplete_not_a_pass(self):
        plan = {"A": ["received"], "B": []}
        outcome, details = judge_run(1, MESSAGES, plan, [delivery(1, "A", 1, "after_commit"), delivery(2, "B", 1),
                                                         delivery(3, "A", 2)],
                                     [ack("A", 2, "accepted"), ack("B", 1, "rejected")],
                                     {"A": "accepted", "B": "rejected"}, 0)
        self.assertEqual(outcome, "incomplete")
        self.assertIn("planned faults", details["reason"])
        outcome, _ = judge_run(1, MESSAGES, {"A": [], "B": []}, [delivery(1, "A", 1)], [ack("A", 1, "accepted")],
                               {"A": "accepted"}, 0)
        self.assertEqual(outcome, "incomplete")

    def test_committed_staging_evidence_matches_the_workers(self):
        for name, worker, status in (("fault-injection-cloudflare-staging.json", REFERENCE, "no_violation_within_bounds"),
                                     ("fault-injection-cloudflare-staging-mutant.json", MUTANT, "violations")):
            evidence = json.loads((EVIDENCE / name).read_text())
            self.assertEqual(evidence["implementation"]["sha256"], hashlib.sha256(worker.read_bytes()).hexdigest(),
                             f"{worker.name} changed: rerun scripts/inject_faults_cloudflare.py and commit {name}")
            self.assertEqual(evidence["status"], status)
            self.assertEqual(evidence["runs"], 68)
            self.assertEqual(evidence["outcomes"]["incomplete"], 0)


if __name__ == "__main__":
    unittest.main()
