"""Failure histories v1: bounded search over the declared architecture, cross-checked with the lint."""
import contextlib
import io
import itertools
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from specbridge import histories
from specbridge.__main__ import main
from specbridge.core import analyze, load_project

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "example"
BOUNDS = "histories/stock.json"
# Lint findings that claim an invariant can break, and the invariant the explorer checks.
LINT_TO_INVARIANT = {"ARCH001": "at_most_one_effect", "ARCH002": "no_lost_acknowledged",
                     "ARCH003": "no_oversell", "ARCH004": "at_most_one_effect"}
VALUES = {
    "delivery": ("once", "at_least_once"),
    "dedup": ("none", "separate", "atomic_with_stock"),
    "acknowledgement": ("before_commit", "after_commit"),
    "recovery": ("none", "replay"),
    "execution": ("serial", "concurrent"),
    "stock_update": ("read_write", "atomic_conditional"),
}
SAFE = {"delivery": "at_least_once", "dedup": "atomic_with_stock", "acknowledgement": "after_commit",
        "recovery": "none", "execution": "concurrent", "stock_update": "atomic_conditional"}


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "example"
        shutil.copytree(EXAMPLE, self.root, ignore=shutil.ignore_patterns(".lake", ".scala-build", ".bsp", "target"))
        self.rule = next(iter(load_project(self.root).rules.values())).obj

    def explore(self, *extra, config="specbridge.json"):
        code, out, err = run(["explore-histories", str(self.root), "--bounds", BOUNDS,
                              "--config", config, "--format", "json", *extra])
        return code, (json.loads(out) if out else None), err

    def statuses(self, report):
        return {i["id"]: i["status"] for i in report["invariants"]}

    def set_arch(self, **values):
        p = self.root / "docs/architecture.md"
        text = p.read_text()
        for key, value in values.items():
            old = next(f'"{key}": "{v}"' for v in VALUES[key] if f'"{key}": "{v}"' in text)
            text = text.replace(old, f'"{key}": "{value}"')
        p.write_text(text)

    def set_bounds(self, **values):
        p = self.root / BOUNDS
        obj = json.loads(p.read_text())
        obj.update(values)
        p.write_text(json.dumps(obj))

    def actions(self, item):
        return [(s["actor"], s["action"], s["message"], s.get("detail")) for s in item["trace"]]

    def test_reference_has_no_counterexample_within_bounds(self):
        code, report, _ = self.explore()
        self.assertEqual((code, report["status"]), (0, "no_counterexample_within_bounds"))
        self.assertEqual(set(self.statuses(report).values()), {"no_counterexample_within_bounds"})
        self.assertIn("実装・配備の検証ではない", report["limits"])

    def test_drift_finds_each_invariant_with_a_shortest_trace(self):
        code, report, _ = self.explore(config="specbridge-drift.json")
        self.assertEqual((code, report["status"]), (1, "counterexamples"))
        self.assertEqual(set(self.statuses(report).values()), {"violated"})
        by_id = {i["id"]: i for i in report["invariants"]}
        # The README / lint witness, found by search instead of written by hand.
        dup = by_id["at_most_one_effect"]
        self.assertEqual(dup["initial_stock"], 2)
        self.assertIn(("w1", "ack", "A", "ACKが失われた（障害）"), self.actions(dup))
        self.assertIn(("w1", "receive", "A", "再配信"), self.actions(dup))
        self.assertEqual(self.actions(by_id["no_lost_acknowledged"]),
                         [("w1", "receive", "A", None), ("w1", "ack", "A", None),
                          ("w1", "crash", "A", "ワーカー停止。揮発状態を失う")])
        self.assertEqual(by_id["no_oversell"]["initial_stock"], 1)

    def test_redelivery_needs_a_fault_to_duplicate(self):
        self.set_arch(delivery="at_least_once")
        code, report, _ = self.explore()
        self.assertEqual((code, self.statuses(report)["at_most_one_effect"]), (1, "violated"))
        self.set_bounds(max_faults=0)
        code, report, _ = self.explore()
        self.assertEqual((code, self.statuses(report)["at_most_one_effect"]), (0, "no_counterexample_within_bounds"))

    def test_atomic_dedup_with_conditional_update_survives_faults(self):
        self.set_arch(**SAFE)
        self.set_bounds(max_faults=3)
        code, report, _ = self.explore()
        self.assertEqual((code, report["status"]), (0, "no_counterexample_within_bounds"))
        self.assertEqual(report["bounds"]["workers"], 2)

    def test_separate_dedup_record_leaves_a_crash_window(self):
        self.set_arch(**{**SAFE, "dedup": "separate"})
        code, report, _ = self.explore()
        dup = next(i for i in report["invariants"] if i["id"] == "at_most_one_effect")
        self.assertEqual((code, dup["status"]), (1, "violated"))
        steps = [a for _, a, _, _ in self.actions(dup)]
        self.assertLess(steps.index("commit"), steps.index("crash"))
        self.assertNotIn("record_processed", steps[:steps.index("crash")])

    def test_journal_replay_duplicates_even_with_single_delivery(self):
        self.set_arch(acknowledgement="before_commit", recovery="replay")
        code, report, _ = self.explore()
        dup = next(i for i in report["invariants"] if i["id"] == "at_most_one_effect")
        self.assertEqual((code, dup["status"]), (1, "violated"))
        self.assertIn("replay", [a for _, a, _, _ in self.actions(dup)])
        self.assertEqual(self.statuses(report)["no_lost_acknowledged"], "no_counterexample_within_bounds")

    def test_lint_and_explorer_agree_on_every_declared_architecture(self):
        bounds = histories.load_bounds(self.root, BOUNDS, self.rule)
        for combo in itertools.product(*VALUES.values()):
            arch = dict(zip(VALUES, combo), kind="architecture", context="stock", native_stock_max=16)
            with self.subTest(**dict(zip(VALUES, combo))):
                lint = {LINT_TO_INVARIANT[f.code] for f in analyze(self.rule, arch, "x", 1)
                        if f.code in LINT_TO_INVARIANT}
                _, _, found, _ = histories.explore(arch, self.rule, bounds)
                self.assertEqual(lint, set(found))

    def test_invariants_not_in_intent_are_not_checked(self):
        p = self.root / "docs/rules/stock.md"
        p.write_text(p.read_text().replace('"at_most_one_effect": true', '"at_most_one_effect": false'))
        code, report, _ = self.explore(config="specbridge-drift.json")
        self.assertEqual(self.statuses(report)["at_most_one_effect"], "not_required")
        self.assertEqual(code, 1)

    def test_output_is_deterministic(self):
        first = self.explore(config="specbridge-drift.json")
        self.assertEqual(first, self.explore(config="specbridge-drift.json"))

    def test_text_output_lists_the_trace(self):
        code, out, _ = run(["explore-histories", str(self.root), "--bounds", BOUNDS, "--config", "specbridge-drift.json"])
        self.assertEqual(code, 1)
        self.assertIn("VIOLATED", out)
        self.assertIn("w1 ack A — ACKが失われた（障害）", out)

    def test_invalid_bounds_fail_closed(self):
        cases = [
            {"rule": "RULE-STOCK-999"},
            {"initial_stock": [17]},
            {"initial_stock": []},
            {"messages": [{"id": "A", "quantity": 1}, {"id": "A", "quantity": 1}]},
            {"messages": [{"id": "A", "quantity": 0}]},
            {"messages": [{"id": "A", "quantity": 1, "extra": 1}]},
            {"max_faults": 4},
            {"max_faults": True},
        ]
        original = (self.root / BOUNDS).read_text()
        for change in cases:
            with self.subTest(change=change):
                (self.root / BOUNDS).write_text(original)
                self.set_bounds(**change)
                code, report, err = self.explore()
                self.assertEqual((code, report), (2, None))
                self.assertIn("input error", err)


if __name__ == "__main__":
    unittest.main()
