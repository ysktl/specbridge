"""Fault injection runs real worker processes against SQLite; the harness must catch a known-bad mutant."""
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts.inject_faults import inject, judge

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "example/service/reserve_worker.py"
MUTANT = REPO / "tests/fixtures/service/reserve_worker_separate.py"
BOUNDS = "histories/stock.json"


class FaultInjectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "example"
        shutil.copytree(REPO / "example", self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        # One fault keeps the suite fast; scripts/inject_faults.py runs the full bounds file.
        p = self.root / BOUNDS
        p.write_text(json.dumps({**json.loads(p.read_text()), "initial_stock": [1], "max_faults": 1}))

    def test_reference_worker_survives_every_single_fault(self):
        report = inject(self.root, BOUNDS, REFERENCE)
        self.assertEqual(report["status"], "no_violation_within_bounds")
        self.assertEqual(report["implementation"]["fault_points"], ["received", "before_commit", "after_commit"])
        # No fault, plus each of 3 crash points and a lost ACK at deliveries 1 and 2.
        self.assertEqual(report["runs"], 1 + 4 * 2)

    def test_separate_dedup_mutant_is_caught(self):
        report = inject(self.root, BOUNDS, MUTANT)
        self.assertEqual(report["status"], "violations")
        (v,) = report["violations"]
        self.assertEqual(v["id"], "at_most_one_effect")
        self.assertEqual(v["deliveries"][0], {"delivery": 1, "message": "A", "fault": "after_stock_commit"})

    def test_report_is_deterministic_and_pins_the_implementation(self):
        first = inject(self.root, BOUNDS, REFERENCE)
        self.assertEqual(first, inject(self.root, BOUNDS, REFERENCE))
        self.assertEqual(len(first["implementation"]["sha256"]), 64)

    def test_committed_evidence_matches_the_current_worker(self):
        evidence = json.loads((REPO / "example/histories/evidence/fault-injection-reference.json").read_text())
        self.assertEqual(evidence["implementation"]["sha256"], hashlib.sha256(REFERENCE.read_bytes()).hexdigest(),
                         "worker changed: rerun scripts/inject_faults.py and commit the new evidence")
        self.assertEqual((evidence["status"], evidence["bounds"]["max_faults"]), ("no_violation_within_bounds", 2))

    def test_judge_uses_queue_view_not_worker_bookkeeping(self):
        messages = [{"id": "A", "quantity": 1}, {"id": "B", "quantity": 1}]
        honest = {"stock": 1, "reservations": {"A": "accepted", "B": "rejected"}}
        self.assertEqual(judge(1, messages, {"A": ["accepted"], "B": ["rejected"]}, {**honest, "stock": 0}), {})
        # The worker's table claims A, but ACKs disagree with each other.
        self.assertIn("at_most_one_effect", judge(2, messages, {"A": ["accepted", "rejected"]},
                                                  {"stock": 1, "reservations": {"A": "accepted"}}))
        # Stock dropped twice for one accepted reservation.
        self.assertIn("at_most_one_effect", judge(2, messages, {"A": ["accepted"]},
                                                  {"stock": 0, "reservations": {"A": "accepted"}}))
        # ACKed as accepted but nothing durable.
        self.assertIn("no_lost_acknowledged", judge(2, messages, {"A": ["accepted"]},
                                                    {"stock": 2, "reservations": {}}))


if __name__ == "__main__":
    unittest.main()
