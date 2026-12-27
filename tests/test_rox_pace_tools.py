"""Unit tests for the Rox Pace AI tool wrapper."""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import re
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
        with self.assertRaises(tools.ToolError) as raised:
            tools.plan_target_time("1:20:00", division="not-a-division")
        message = str(raised.exception)
        self.assertTrue(message.startswith("unknown division "))
        self.assertFalse(message.startswith('"'))
        self.assertIn("not-a-division", message)

    def test_bool_and_non_finite_inputs_are_rejected(self):
        with self.assertRaises(tools.ToolError):
            tools.rank_finish_time(True, division="men")
        with self.assertRaises(tools.ToolError):
            tools.plan_target_time("1:25:00", transitions=True)
        with self.assertRaises(tools.ToolError):
            tools.plan_target_time("1:25:00", transitions=65.5)
        with self.assertRaises(tools.ToolError):
            tools.plan_target_time("inf")
        with self.assertRaises(tools.ToolError):
            tools.plan_target_time(float("nan"))
        with self.assertRaises(tools.ToolError):
            tools.target_splits_for_percentile(True, division="men")
        self.assertEqual(tools.plan_target_time("1:25:00", transitions="60")["transitions_per_station"], 60)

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
        enum_block = openapi.split("DivisionId:", 1)[1].split("PlanTargetTimeRequest:", 1)[0]
        documented = re.findall(r"^\s+- ([A-Za-z]+)\s*$", enum_block, flags=re.MULTILINE)
        live = {key for key in tools.pace.DATA["divisions"] if key != "unknown"}
        self.assertEqual(set(documented), live)
        self.assertRegex(openapi, r"/plan_target_time:[\s\S]*name: transitions[\s\S]*minimum: 0")
        self.assertRegex(
            openapi,
            r"/target_splits_for_percentile:[\s\S]*name: percentile[\s\S]*minimum: 1[\s\S]*maximum: 99",
        )
        self.assertRegex(
            openapi,
            r"operationId: target_splits_for_percentile_get[\s\S]*name: transitions[\s\S]*minimum: 0",
        )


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

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as resp:
            return resp.status, resp.headers, resp.read()

    def _post_raw(self, path, body, content_length=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def _http_error(self, path, payload=None, method="GET"):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method=method,
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        return ctx.exception.code, json.loads(ctx.exception.read().decode("utf-8"))

    def test_http_plan_and_health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        self.assertIn("plan_target_time", health["tools"])
        result = self._post("/plan_target_time", {"goal": "1:25:00", "division": "men"})
        self.assertEqual(result["goal_seconds"], 5100)
        self.assertTrue(result["deep_link"].startswith("https://rox-pace.com/"))

    def test_http_get_tool_routes_accept_query_transitions(self):
        status, _, body = self._get("/plan_target_time?goal=1:25:00&transitions=60")
        self.assertEqual(status, 200)
        plan = json.loads(body.decode("utf-8"))
        self.assertEqual(plan["transitions_per_station"], 60)
        status, _, body = self._get("/rank_finish_time?time=1:25:00&division=women")
        self.assertEqual(status, 200)
        rank = json.loads(body.decode("utf-8"))
        self.assertEqual(rank["tool"], "rank_finish_time")
        status, _, body = self._get("/target_splits_for_percentile?percentile=25&transitions=60")
        self.assertEqual(status, 200)
        target = json.loads(body.decode("utf-8"))
        self.assertEqual(target["transitions_per_station"], 60)
        self.assertEqual(
            target["run_seconds"] + target["station_seconds"] + target["roxzone_seconds"],
            target["finish_seconds"],
        )

    def test_http_openapi_and_plugin_manifest_include_cors(self):
        status, headers, body = self._get("/openapi.yaml")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        self.assertIn(b"plan_target_time", body)
        status, headers, body = self._get("/.well-known/ai-plugin.json")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        plugin = json.loads(body.decode("utf-8"))
        self.assertEqual(plugin["api"]["type"], "openapi")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("OPTIONS", "/plan_target_time")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.getheader("Access-Control-Allow-Origin"), "*")
            resp.read()
        finally:
            conn.close()

    def test_http_bad_request(self):
        code, payload = self._http_error(
            "/rank_finish_time",
            {"time": "1:10:00", "division": "nope"},
            method="POST",
        )
        self.assertEqual(code, 400)
        self.assertTrue(payload["error"].startswith("unknown division "))
        self.assertFalse(payload["error"].startswith('"'))

    def test_http_rejects_non_finite_bool_and_malformed_bodies(self):
        cases = [
            ("/plan_target_time", {"goal": "inf"}),
            ("/plan_target_time", {"goal": "1:25:00", "transitions": 65.5}),
            ("/plan_target_time", {"goal": "1:25:00", "transitions": True}),
            ("/rank_finish_time", {"time": True}),
        ]
        for path, payload in cases:
            with self.subTest(path=path, payload=payload):
                code, body = self._http_error(path, payload, method="POST")
                self.assertEqual(code, 400)
                self.assertIn("error", body)
        for raw in (b'{"goal": NaN}', b'{"goal": Infinity}', b"\xff\xfe{}"):
            with self.subTest(raw=raw):
                status, body = self._post_raw("/plan_target_time", raw)
                self.assertEqual(status, 400)
                self.assertIn("error", body)
        status, body = self._post_raw("/plan_target_time", b'{"goal":"1:25:00"}', content_length="abc")
        self.assertEqual(status, 400)
        self.assertIn("Content-Length", body["error"])
        status, body = self._post_raw("/plan_target_time", b'{"goal":"1:25:00"}', content_length="-1")
        self.assertEqual(status, 400)
        self.assertIn("Content-Length", body["error"])
        status, body = self._post_raw(
            "/plan_target_time",
            b"{" + b"a" * (tools.MAX_BODY_BYTES + 10),
            content_length=tools.MAX_BODY_BYTES + 1,
        )
        self.assertEqual(status, 400)
        self.assertIn("exceeds", body["error"])


def _bash_rule_matches(pattern: str, command: str) -> bool:
    """Match Claude Code Bash deny rules using the documented wildcard rules."""
    stars = pattern.count("*")
    if stars == 0:
        return command == pattern
    if stars == 1 and pattern.endswith(" *") and command == pattern[:-2]:
        return True
    regex = "^" + re.escape(pattern).replace(r"\*", ".*") + "$"
    return re.match(regex, command) is not None


def _denied_bash(command: str, deny_rules: list[str]) -> bool:
    for rule in deny_rules:
        if rule.startswith("Bash(") and rule.endswith(")"):
            if _bash_rule_matches(rule[5:-1], command):
                return True
    return False


class ClaudeGuardrailTests(unittest.TestCase):
    def test_settings_deny_force_push_and_publish_commands(self):
        settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
        deny = settings["permissions"]["deny"]
        self.assertTrue(any(rule.startswith("Read(") and ".env" in rule for rule in deny))
        self.assertTrue(any(rule.startswith("Edit(") and ".env" in rule for rule in deny))
        self.assertNotIn("Bash(* deploy *)", deny)
        self.assertNotIn("Bash(* publish *)", deny)
        blocked = (
            "git push --force",
            "git push -f",
            "git push --force-with-lease",
            "git push origin main --force",
            "git push origin main -f",
            "npm publish",
            "pnpm publish",
            "yarn publish",
            "vercel --prod",
            "wrangler publish",
            "wrangler deploy",
            "fly deploy",
        )
        allowed = (
            "git push origin main",
            'git commit -m "fix deploy docs"',
            "rg publish README.md",
            "python3 -m unittest discover -s tests -v",
        )
        for command in blocked:
            with self.subTest(command=command):
                self.assertTrue(_denied_bash(command, deny), command)
        for command in allowed:
            with self.subTest(command=command):
                self.assertFalse(_denied_bash(command, deny), command)
        stop = settings["hooks"]["Stop"][0]["hooks"][0]
        self.assertIn("stop-run-tests.sh", stop["command"])
        hook = ROOT / ".claude/hooks/stop-run-tests.sh"
        self.assertTrue(hook.is_file())


if __name__ == "__main__":
    unittest.main()
