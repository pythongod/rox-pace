"""Behavioral tests for the Claude Code stop-hook guardrail."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude/hooks/stop-run-tests.sh"


class StopHookTests(unittest.TestCase):
    def hook_env(self, project_dir: Path) -> dict:
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)}
        # Clear the recursion guard so these tests exercise the real hook path
        # even when invoked from inside a stop-hook test run.
        env.pop("ROX_PACE_IN_STOP_HOOK", None)
        return env

    def test_passes_when_tests_are_green(self):
        # Use an isolated passing suite so this test does not re-enter the full tree.
        with tempfile.TemporaryDirectory() as tmp:
            green = Path(tmp)
            (green / "tests").mkdir()
            (green / "tests" / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [str(HOOK)],
                input=json.dumps({"stop_hook_active": False}),
                text=True,
                capture_output=True,
                env=self.hook_env(green),
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_exits_zero_when_stop_hook_active(self):
        # Even if we point at a broken test tree, stop_hook_active must short-circuit.
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp)
            (broken / "tests").mkdir()
            (broken / "tests" / "test_fail.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["bash", str(HOOK)],
                input=json.dumps({"stop_hook_active": True}),
                text=True,
                capture_output=True,
                env=self.hook_env(broken),
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_exit_code_2_when_tests_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp)
            (broken / "tests").mkdir()
            (broken / "tests" / "test_fail.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self):\n        self.fail('boom')\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["bash", str(HOOK)],
                input=json.dumps({"stop_hook_active": False}),
                text=True,
                capture_output=True,
                env=self.hook_env(broken),
            )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Tests failed", result.stderr)

    def test_non_object_json_stdin_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            green = Path(tmp)
            (green / "tests").mkdir()
            (green / "tests" / "test_ok.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            for payload in ("null", "[]", '"hello"', "123"):
                with self.subTest(payload=payload):
                    result = subprocess.run(
                        [str(HOOK)],
                        input=payload,
                        text=True,
                        capture_output=True,
                        env=self.hook_env(green),
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertNotIn("AttributeError", result.stderr)


if __name__ == "__main__":
    unittest.main()
