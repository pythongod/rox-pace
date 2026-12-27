import argparse
import importlib.util
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACE = ROOT / "skills/hyrox-pacing/scripts/hyrox_pace.py"


def load_pace():
    spec = importlib.util.spec_from_file_location("hyrox_pace", PACE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pace(*args, check=True):
    result = subprocess.run(
        [sys.executable, "-I", str(PACE), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def seconds(clock):
    parts = [int(p) for p in clock.split(":")]
    total = 0
    for part in parts:
        total = total * 60 + part
    return total


class HyroxPaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hp = load_pace()

    def test_plan_ends_exactly_on_the_goal_with_the_default_roxzone(self):
        out = pace("plan", "1:25:00").stdout
        lines = [line for line in out.splitlines() if "cumulative" in line]
        self.assertEqual(len(lines), 16)
        self.assertEqual(seconds(lines[-1].split("cumulative")[1].strip()), 85 * 60)
        self.assertIn("transitions 65s", out.splitlines()[0])

    def test_percentile_and_divisions(self):
        self.assertIn("men", pace("divisions").stdout)
        self.assertRegex(pace("percentile", "1:25:00", "--division", "men").stdout, r"\d")

    def test_parse_time_accepts_common_clock_forms(self):
        self.assertEqual(self.hp.parse_time("90"), 90)
        self.assertEqual(self.hp.parse_time("1:30"), 90)
        self.assertEqual(self.hp.parse_time("1:25:00"), 5100)
        self.assertEqual(self.hp.parse_time("1:25:00.6"), 5101)

    def test_parse_time_rejects_invalid_input_with_a_clear_error(self):
        for text in ("", ":", "abc", "1:2:3:4", "-1:00", "1:-1", "inf", "nan", "1:nan", "1:inf", "-inf"):
            with self.subTest(text=text):
                with self.assertRaises(argparse.ArgumentTypeError):
                    self.hp.parse_time(text)
        for cmd in (
            ("plan", "inf"),
            ("percentile", "inf"),
            ("station", "wall-balls", "inf"),
            ("plan", "nan"),
            ("percentile", "nan"),
        ):
            with self.subTest(cmd=cmd):
                result = pace(*cmd, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("invalid time", result.stderr)

    def test_parse_percentile_rejects_nan_and_out_of_range(self):
        self.assertEqual(self.hp.parse_percentile("25"), 25.0)
        self.assertEqual(self.hp.parse_percentile("0"), 0.0)
        self.assertEqual(self.hp.parse_percentile("100"), 100.0)
        for text in ("nan", "-1", "101", "inf", "nope"):
            with self.subTest(text=text):
                with self.assertRaises(argparse.ArgumentTypeError):
                    self.hp.parse_percentile(text)

    def test_parse_transitions_rejects_negatives(self):
        self.assertEqual(self.hp.parse_transitions("65"), 65)
        with self.assertRaises(argparse.ArgumentTypeError):
            self.hp.parse_transitions("-1")
        result = pace("plan", "1:25:00", "--transitions", "-1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("non-negative", result.stderr)

    def test_percentile_interpolation_and_empty_tables(self):
        data = {"10": 300, "25": 400, "50": 500, "75": 600, "90": 700}
        self.assertEqual(self.hp.percentile_for(400, data), 25.0)
        self.assertEqual(self.hp.percentile_for(450, data), 37.5)
        self.assertEqual(self.hp.percentile_for(100, data), 10.0)
        self.assertEqual(self.hp.percentile_for(9999, data), 90.0)
        self.assertEqual(self.hp.time_for(25, data), 400.0)
        self.assertEqual(self.hp.time_for(37.5, data), 450.0)
        self.assertTrue(math.isnan(self.hp.percentile_for(100, {})))
        self.assertTrue(math.isnan(self.hp.time_for(50, {})))
        self.assertTrue(math.isnan(self.hp.percentile_for(100, {"50": None})))
        self.assertTrue(math.isnan(self.hp.time_for(50, {"50": None})))

    def test_target_rejects_invalid_percentiles_on_the_cli(self):
        for value in ("nan", "-10", "200"):
            with self.subTest(value=value):
                result = pace("target", value, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("percentile", result.stderr)

    def test_sparse_division_prints_a_sample_size_caveat(self):
        out = pace("percentile", "1:00:00", "--division", "eliteMen").stdout
        self.assertIn("only", out.lower())
        self.assertIn("finishers", out.lower())

    def test_station_and_target_smoke(self):
        station_out = pace("station", "wall-balls", "6:30", "--division", "women").stdout
        self.assertIn("wall-balls", station_out)
        self.assertIn("median", station_out)
        target_out = pace("target", "25", "--division", "men").stdout
        self.assertIn("Top 25%", target_out)
        self.assertIn("do not sum", target_out)

    def test_missing_data_formats_as_na(self):
        self.assertEqual(self.hp.fmt(math.nan), "n/a")
        self.assertEqual(self.hp.fmt(math.inf), "n/a")
        self.assertEqual(self.hp.fmt_top_percent(math.nan), "n/a (no percentile data)")
        self.assertEqual(self.hp.fmt_top_percent(math.inf), "n/a (no percentile data)")

    def test_target_exits_cleanly_when_finish_percentiles_are_empty(self):
        original = self.hp.DATA
        try:
            self.hp.DATA = {
                **original,
                "divisions": {
                    **original["divisions"],
                    "men": {
                        **original["divisions"]["men"],
                        "finishPercentiles": {},
                    },
                },
            }
            with self.assertRaises(SystemExit) as raised:
                self.hp.target(argparse.Namespace(percentile=25, division="men"))
            self.assertIn("no finish-time data", str(raised.exception))
        finally:
            self.hp.DATA = original


if __name__ == "__main__":
    unittest.main()
