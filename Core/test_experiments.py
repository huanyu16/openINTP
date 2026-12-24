"""Offline checks for the synthetic queue study. Run python3 -B test_experiments.py."""
import json
import unittest
from copy import deepcopy
from statistics import mean

import experiments as ex


class QueueMechanics(unittest.TestCase):
    def test_exact_wait_includes_late_service_and_warmup_queue(self):
        person = (0.0, 0.0, 0.0)
        # Two service slots. A fifth position waits two ticks even at the horizon.
        self.assertEqual(ex._wait([[person] * 5], (2,), ex.SHARED, 0), 0 + 0 + 1 + 1 + 2)
        # Five in warmup, three remain. The next two wait one and two ticks.
        self.assertEqual(ex._wait([[person] * 5, [person] * 2], (2,), ex.SHARED, 1), 3)
        self.assertEqual(ex._wait([[person] * 5, [], [], [], [person]], (2,), ex.SHARED, 1), 0)

    def test_same_snapshot_different_ties_and_refresh(self):
        rows = [[(0.2, 0.0, 0.8), (0.7, 0.9, 0.0)]]
        # Both desks start empty. Shared sends both to desk 2, even though
        # the second person's own draw for a common recommendation is 0.
        for policy, expected in [(ex.SHARED, 1), (ex.RANDOM, 0), (ex.DIVIDED, 0),
                                 (ex.UPDATED, 0), (ex.Policy("half", uptake=0.5), 1)]:
            with self.subTest(policy=policy):
                self.assertEqual(ex._wait(rows, (1, 1), policy, 0), expected)

    def test_lag_uses_the_previous_queue_and_ignores_future_arrivals(self):
        person = (0, 0, 0)
        rows = [[person] * 3, [person]]
        # Warmup leaves two people at desk 1. The delayed snapshot shows two empty desks.
        self.assertEqual(ex._wait(rows, (1, 1), ex.DIVIDED, 1), 0)
        self.assertEqual(ex._wait(rows, (1, 1), ex.Policy("late", split=True, lag=1), 1), 2)

    def test_heterogeneity_changes_wait_but_not_capacity(self):
        person = (0, 0, 0)
        rows = [[person] * 4]
        # A length-only policy alternates. A time-aware policy uses all four slots.
        self.assertEqual(ex._wait(rows, (1, 3), ex.UPDATED, 0), 1)
        timed = ex.Policy("timed", refresh=1, by_wait=True)
        self.assertEqual(ex._wait(rows, (1, 3), timed, 0), 0)


class ResearchLoop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = []
        for _ in range(12):
            record = ex.next_experiment(cls.history)
            if record is None:
                break
            cls.history.append(json.loads(json.dumps(record, allow_nan=False)))
        else:
            raise AssertionError("The study did not stop.")
        cls.index = {r["key"]: r for r in cls.history}

    def test_replay_order_and_stop(self):
        self.assertEqual(len(self.history), len(self.index))
        history = []
        for row in self.history:
            if history:
                self.assertEqual(history[-1]["next"], row["title"])
            self.assertIn("模拟", row["result"])
            self.assertIn("模拟", row["limit"])
            self.assertIs(type(row["meaningful"]), bool)
            original = deepcopy(history)
            self.assertEqual(ex.next_experiment(history), row)
            self.assertEqual(history, original)
            history.append(row)
        self.assertIn("真实场景", history[-1]["next"])
        self.assertFalse(history[-1]["meaningful"])
        self.assertIsNone(ex.next_experiment(history))

    def test_report_recalculates_from_integers_and_independent_streams(self):
        used = set()
        for row in self.history:
            d = row["data"]
            seeds = set(range(d["seed_start"], d["seed_start"] + d["runs"]))
            self.assertTrue(used.isdisjoint(seeds))
            used.update(seeds)
            self.assertEqual(len(d["counts"]), d["runs"])
            self.assertTrue(all(x > 0 for x in d["counts"]))
            for name, totals in d["wait_totals"].items():
                self.assertEqual(len(totals), d["runs"])
                self.assertTrue(all(isinstance(x, int) and x >= 0 for x in totals))
                avg = mean(w / n for w, n in zip(totals, d["counts"]))
                self.assertEqual(d["means"][name], avg)
                self.assertIn(f"{avg:.3f}", row["result"])
            for effect in d["effects"].values():
                delta = d["means"][effect["b"]] - d["means"][effect["a"]]
                self.assertAlmostEqual(effect["delta"], delta)
                if effect["sign"]:
                    self.assertGreaterEqual(effect["agree"], d["runs"] * d["rule"]["min_agreement"])
                    self.assertGreaterEqual(abs(delta), d["rule"]["min_ticks"])

    def test_observed_reversal_triggers_finer_grid_and_holdout(self):
        self.assertTrue(all(r["meaningful"] for r in self.history[:2]))
        pair = self.index["ties"]["data"]["effects"]
        self.assertEqual((pair[ex.ONE]["sign"], pair[ex.SPLIT]["sign"]), (1, -1))
        lo, hi = self.index["uptake"]["data"]["bracket"]
        tested = [a["uptake"] for a in self.index["zoom"]["data"]["arms"] if a["uptake"]]
        self.assertEqual((min(tested), max(tested)), (lo, hi))
        self.assertIn((lo + hi) / 2, tested)
        self.assertEqual(self.index["verify"]["data"]["replication"], dict(checked=2, matched=2))

    def test_ambiguous_signal_retries_then_stops(self):
        first = deepcopy(self.history[0])
        first["data"]["effects"][ex.ONE]["sign"] = 0
        self.assertEqual(ex.next_experiment([first])["key"], "retry")
        retry = dict(first, key="retry")
        self.assertIsNone(ex.next_experiment([first, retry]))

    def test_changed_results_skip_unjustified_questions(self):
        records = deepcopy(self.history[:2])
        records[1]["data"]["effects"][ex.SPLIT]["sign"] = 1
        self.assertEqual(ex.next_experiment(records)["key"], "refresh")
        records = deepcopy(self.history[:3])
        for effect in records[2]["data"]["effects"].values():
            effect["sign"] = 0
        self.assertEqual(ex.next_experiment(records)["key"], "refresh")

    def test_small_or_inconsistent_differences_are_not_clear(self):
        for b in ([101] * 10, [200] * 7 + [50] * 3):
            effect = ex._compare({"a": [100] * 10, "b": b}, [100] * 10, "a", "b")
            self.assertEqual(effect["sign"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
