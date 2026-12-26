"""Unit tests for the Rox Pace AI tool wrapper."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/hyrox-pacing/scripts/rox_pace_tools.py"
SCHEMA_DIR = ROOT / "skills/hyrox-pacing/schemas"


def load_tools():
    spec = importlib.util.spec_from_file_location("rox_pace_tools", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tools = load_tools()


class RoxPaceToolsUnitTests(unittest.TestCase):
    def test_plan_target_time_sums_and_deep_links(self):
        result = tools.plan_target_time("1:25:00", division="men")
        self.assertEqual(result["tool"], "plan_target_time")
        self.assertEqual(result["goal_seconds"], 85 * 60)
        total = result["run_seconds"] + result["station_seconds"] + result["roxzone_seconds"]
        self.assertEqual(total, result["goal_seconds"])
        self.assertEqual(result["segments"][-1]["cumulative_seconds"], result["goal_seconds"])
        self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/?s=2."))
        share = result["deep_link"].split("?s=", 1)[1]
        version, split_text, option_text = share.split(".")
        self.assertEqual(version, "2")
        parts = split_text.split("-")
        self.assertEqual(len(parts), 16)
        self.assertTrue(all(1 <= len(p) <= 4 and p.isalnum() for p in parts))
        self.assertIn("t65", option_text)
        self.assertIn("dM", option_text)
        self.assertNotIn(" ", result["deep_link"])
        self.assertIn("rox-pace.com", result["related_links"]["finish_time_explorer"])
        self.assertNotIn("roxpace.app", json.dumps(result))

    def test_rank_finish_time_bracket(self):
        result = tools.rank_finish_time("1:25:00", division="women")
        self.assertEqual(result["tool"], "rank_finish_time")
        self.assertGreater(result["approx_top_percent"], 0)
        self.assertLessEqual(result["approx_top_percent"], 100)
        self.assertTrue(result["bracket"].startswith("top "))
        self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/finish-time-explorer"))

    def test_target_splits_for_percentile_sums_to_finish(self):
        result = tools.target_splits_for_percentile(25, division="menPro")
        self.assertEqual(result["tool"], "target_splits_for_percentile")
        self.assertEqual(result["percentile"], 25)
        total = result["run_seconds"] + result["station_seconds"] + result["roxzone_seconds"]
        self.assertEqual(total, result["finish_seconds"])
        self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))

    def test_unknown_division_raises(self):
        with self.assertRaises(tools.ToolError):
            tools.plan_target_time("1:20:00", division="not-a-division")

    def test_invalid_percentile_rejected(self):
        for bad in (0, 100, float("nan"), float("inf"), -5):
            with self.subTest(bad=bad):
                with self.assertRaises(tools.ToolError):
                    tools.target_splits_for_percentile(bad, division="men")

    def test_cli_json_stdout(self):
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = tools.main(["rank_finish_time", "--time", "1:30:00", "--division", "men"])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["tool"], "rank_finish_time")
        self.assertTrue(payload["deep_link"].startswith("https://rox-pace.com/"))

    def test_schemas_exist_and_name_the_three_tools(self):
        openapi = (SCHEMA_DIR / "openapi.yaml").read_text(encoding="utf-8")
        tool_defs = json.loads((SCHEMA_DIR / "tools.json").read_text(encoding="utf-8"))
        plugin = json.loads((SCHEMA_DIR / "ai-plugin.json").read_text(encoding="utf-8"))
        for name in ("plan_target_time", "rank_finish_time", "target_splits_for_percentile"):
            self.assertIn(name, openapi)
            self.assertTrue(any(t["function"]["name"] == name for t in tool_defs["tools"]))
        self.assertEqual(plugin["api"]["type"], "openapi")
        self.assertIn("rox-pace.com", plugin["logo_url"])


class RoxPaceToolsHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ROX_PACE_HTTP_QUIET"] = "1"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), tools.make_handler())
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.environ.pop("ROX_PACE_HTTP_QUIET", None)

    def _post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_http_plan_and_health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        self.assertIn("plan_target_time", health["tools"])
        result = self._post("/plan_target_time", {"goal": "1:25:00", "division": "men"})
        self.assertEqual(result["goal_seconds"], 5100)
        self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))

    def test_http_bad_request(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/rank_finish_time",
            data=json.dumps({"time": "1:10:00", "division": "nope"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)


class ClaudeGuardrailTests(unittest.TestCase):
    def test_settings_deny_and_stop_hook(self):
        settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
        deny = "\n".join(settings["permissions"]["deny"])
        self.assertIn(".env", deny)
        self.assertIn("force", deny)
        self.assertIn("deploy", deny)
        self.assertIn("publish", deny)
        stop = settings["hooks"]["Stop"][0]["hooks"][0]
        self.assertIn("stop-run-tests.sh", stop["command"])
        hook = ROOT / ".claude/hooks/stop-run-tests.sh"
        self.assertTrue(hook.is_file())
        text = hook.read_text(encoding="utf-8")
        self.assertIn("stop_hook_active", text)
        self.assertIn("exit 2", text)


if __name__ == "__main__":
    unittest.main()
