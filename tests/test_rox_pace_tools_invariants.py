"""Deterministic property-style invariant tests for the AI tool wrapper."""

from __future__ import annotations

import importlib.util
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/hyrox-pacing/scripts/rox_pace_tools.py"
PACE = ROOT / "skills/hyrox-pacing/scripts/hyrox_pace.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tools = load("rox_pace_tools_inv", SCRIPT)
pace = load("hyrox_pace_inv", PACE)

# Prefer race divisions with enough finishers for stable percentiles.
RACE_DIVISIONS = [
    key
    for key, div in pace.DATA["divisions"].items()
    if key not in {"unknown"} and div.get("finishPercentiles") and div.get("results", 0) >= 100
]

GOALS = [
    "1:00:00",
    "1:10:00",
    "1:15:00",
    "1:20:00",
    "1:25:00",
    "1:30:00",
    "1:40:00",
    "1:50:00",
    "2:00:00",
    4500,
    5100,
    6000,
]


class PlanSumInvariants(unittest.TestCase):
    def test_plan_splits_sum_to_target_across_goals_and_divisions(self):
        for division in RACE_DIVISIONS:
            for goal in GOALS:
                with self.subTest(division=division, goal=goal):
                    result = tools.plan_target_time(goal, division=division)
                    total = (
                        result["run_seconds"]
                        + result["station_seconds"]
                        + result["roxzone_seconds"]
                    )
                    self.assertEqual(total, result["goal_seconds"])
                    self.assertEqual(len(result["segments"]), 16)
                    self.assertEqual(result["segments"][-1]["cumulative_seconds"], result["goal_seconds"])
                    self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))
                    self.assertNotIn("roxpace.app", result["deep_link"])

    def test_target_percentile_plans_also_sum(self):
        for division in RACE_DIVISIONS:
            for percentile in (5, 10, 25, 50, 75):
                with self.subTest(division=division, percentile=percentile):
                    result = tools.target_splits_for_percentile(percentile, division=division)
                    total = (
                        result["run_seconds"]
                        + result["station_seconds"]
                        + result["roxzone_seconds"]
                    )
                    self.assertEqual(total, result["finish_seconds"])
                    self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))


class RankMonotonicInvariants(unittest.TestCase):
    def test_faster_finish_never_worse_rank(self):
        rng = random.Random(20261226)
        for division in RACE_DIVISIONS:
            table = pace.DATA["divisions"][division]["finishPercentiles"]
            times = sorted(float(v) for v in table.values() if v)
            if len(times) < 4:
                continue
            lo, hi = times[0], times[-1]
            samples = sorted(rng.uniform(lo, hi) for _ in range(12))
            ranks = []
            for seconds in samples:
                result = tools.rank_finish_time(seconds, division=division)
                ranks.append(result["approx_top_percent"])
                self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))
            for earlier, later in zip(ranks, ranks[1:]):
                # Faster (smaller) time must not have a worse (higher) top-% rank.
                self.assertLessEqual(earlier, later + 1e-9)

    def test_rank_bounds_across_divisions(self):
        for division in RACE_DIVISIONS:
            with self.subTest(division=division):
                mid = tools.rank_finish_time("1:25:00", division=division)
                self.assertGreaterEqual(mid["approx_top_percent"], 1)
                self.assertLessEqual(mid["approx_top_percent"], 99)
                self.assertTrue(1 <= mid["results"])
                self.assertTrue(math.isfinite(mid["approx_top_percent"]))


class DivisionBoundInvariants(unittest.TestCase):
    def test_every_documented_division_is_callable(self):
        for division in pace.DATA["divisions"]:
            if division == "unknown":
                continue
            with self.subTest(division=division):
                plan = tools.plan_target_time("1:30:00", division=division)
                self.assertEqual(
                    plan["run_seconds"] + plan["station_seconds"] + plan["roxzone_seconds"],
                    plan["goal_seconds"],
                )
                rank = tools.rank_finish_time(plan["goal_seconds"], division=division)
                self.assertIn("approx_top_percent", rank)
                target = tools.target_splits_for_percentile(50, division=division)
                self.assertEqual(
                    target["run_seconds"] + target["station_seconds"] + target["roxzone_seconds"],
                    target["finish_seconds"],
                )


if __name__ == "__main__":
    unittest.main()
