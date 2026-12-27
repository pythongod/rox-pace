#!/usr/bin/env python3
"""Thin AI-assistant tool wrapper around Rox Pace benchmark data.

Exposes three structured functions for ChatGPT Actions / OpenAI tools / local
agents. Standard library only. Deep links always use https://rox-pace.com/.

  python3 rox_pace_tools.py plan_target_time --goal 1:25:00 --division men
  python3 rox_pace_tools.py rank_finish_time --time 1:25:00 --division women
  python3 rox_pace_tools.py target_splits_for_percentile --percentile 25 --division menPro
  python3 rox_pace_tools.py serve --port 8787
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# Import the pacing CLI module as a library (same folder).
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hyrox_pace as pace  # noqa: E402

SITE = "https://rox-pace.com"
SIMULATOR = f"{SITE}/"
EXPLORER = f"{SITE}/finish-time-explorer"
BENCHMARKS = f"{SITE}/benchmarks"
DEFAULT_TRANSITIONS = 65
MAX_BODY_BYTES = 64 * 1024
_INTEGER_TEXT = re.compile(r"[0-9]+$")

# Codes used by rox-pace.com short share links (?s=2.… .t65-dM).
SHARE_DIVISION_CODES = {
    "men": "M",
    "menPro": "MP",
    "women": "W",
    "womenPro": "WP",
    "eliteMen": "EM",
    "eliteWomen": "EW",
    "doublesMen": "DM",
    "doublesWomen": "DW",
    "doublesMixed": "DX",
    "doublesMenPro": "DMP",
    "doublesWomenPro": "DWP",
}


class ToolError(ValueError):
    """User-facing validation / lookup error."""


def _require_division(name: str) -> dict[str, Any]:
    try:
        return pace.division(name)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _parse_clock(text: str | int | float) -> int:
    if isinstance(text, bool):
        raise ToolError("time must be a clock string or a positive number of seconds")
    if isinstance(text, (int, float)):
        try:
            numeric = float(text)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ToolError("time must be a finite number of seconds") from exc
        if not math.isfinite(numeric):
            raise ToolError("time must be a finite number of seconds")
        try:
            seconds = int(round(numeric))
        except (OverflowError, ValueError) as exc:
            raise ToolError("time must be a finite number of seconds") from exc
        if seconds <= 0:
            raise ToolError("time must be positive")
        return seconds
    try:
        seconds = pace.parse_time(str(text))
    except (TypeError, ValueError, OverflowError, argparse.ArgumentTypeError) as exc:
        raise ToolError(str(exc)) from exc
    if seconds <= 0:
        raise ToolError("time must be positive")
    return seconds


def _parse_transitions(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        raise ToolError("transitions must be a non-negative integer")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ToolError("transitions must be a non-negative integer")
        parsed = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not _INTEGER_TEXT.fullmatch(text):
            raise ToolError("transitions must be a non-negative integer")
        parsed = int(text)
    else:
        raise ToolError("transitions must be a non-negative integer")
    if parsed < 0:
        raise ToolError("transitions must be a non-negative integer")
    return parsed


def _finite_percentile(value: float) -> float:
    if isinstance(value, bool):
        raise ToolError("percentile must be a number")
    try:
        percentile = float(value)
    except (TypeError, ValueError) as exc:
        raise ToolError("percentile must be a number") from exc
    if not math.isfinite(percentile):
        raise ToolError("percentile must be finite")
    if percentile < 1 or percentile > 99:
        raise ToolError("percentile must be between 1 and 99 (top X%)")
    return percentile


def _segment_rows(alloc: list[int], transitions: int) -> list[dict[str, Any]]:
    rows = []
    elapsed = 0
    for station, seconds in zip(pace.DATA["stations"], alloc):
        roxzone = transitions if station["category"] == "station" else 0
        elapsed += seconds + roxzone
        rows.append(
            {
                "id": station["id"],
                "name": station["name"],
                "category": station["category"],
                "seconds": seconds,
                "time": pace.fmt(seconds),
                "roxzone_seconds": roxzone,
                "cumulative_seconds": elapsed,
                "cumulative": pace.fmt(elapsed),
            }
        )
    return rows


def _summarize_plan(alloc: list[int], transitions: int, workouts: int) -> dict[str, Any]:
    stations = pace.DATA["stations"]
    run_seconds = sum(s for st, s in zip(stations, alloc) if st["category"] == "run")
    station_seconds = sum(s for st, s in zip(stations, alloc) if st["category"] == "station")
    roxzone_seconds = workouts * transitions
    return {
        "run_seconds": run_seconds,
        "run_time": pace.fmt(run_seconds),
        "station_seconds": station_seconds,
        "station_time": pace.fmt(station_seconds),
        "roxzone_seconds": roxzone_seconds,
        "roxzone_time": pace.fmt(roxzone_seconds),
        "transitions_per_station": transitions,
        "average_run_pace_per_km": pace.fmt(run_seconds / 8),
        "segments": _segment_rows(alloc, transitions),
    }


def _to_base36(n: int) -> str:
    """Encode a non-negative int as lowercase base36 (rox-pace.com short shares)."""
    n = max(0, int(n))
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    if n == 0:
        return "0"
    digits: list[str] = []
    while n:
        n, rem = divmod(n, 36)
        digits.append(alphabet[rem])
    return "".join(reversed(digits))


def short_share_url(alloc: list[int], *, transitions: int = DEFAULT_TRANSITIONS, division: str = "men") -> str:
    """Build a rox-pace.com calculator deep link with the planned splits."""
    splits = "-".join(_to_base36(seconds) for seconds in alloc)
    tokens = [f"t{int(transitions)}"]
    code = SHARE_DIVISION_CODES.get(division)
    if code:
        tokens.append(f"d{code}")
    return f"{SIMULATOR}?s=2.{splits}.{'-'.join(tokens)}"


def explorer_url(*, division: str | None = None, finish_seconds: int | None = None) -> str:
    """Deep link to the finish-time explorer (division via fragment for agents)."""
    # The public explorer has no stable query API yet; keep a canonical path and
    # append a readable fragment so assistants can still point users correctly.
    parts = []
    if division:
        parts.append(f"division={division}")
    if finish_seconds is not None:
        parts.append(f"time={pace.fmt(finish_seconds)}")
    if parts:
        return f"{EXPLORER}#{'&'.join(parts)}"
    return EXPLORER


def plan_target_time(
    goal: str | int | float,
    division: str = "men",
    transitions: int = DEFAULT_TRANSITIONS,
) -> dict[str, Any]:
    """Split a target HYROX finish into run + station + Roxzone splits."""
    transitions = _parse_transitions(transitions)
    goal_seconds = _parse_clock(goal)
    div = _require_division(division)
    try:
        alloc, workouts = pace.allocate_plan(goal_seconds, transitions)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    summary = _summarize_plan(alloc, transitions, workouts)
    rank = pace.percentile_for(goal_seconds, div["finishPercentiles"])
    deep_link = short_share_url(alloc, transitions=transitions, division=division)
    return {
        "tool": "plan_target_time",
        "goal_seconds": goal_seconds,
        "goal_time": pace.fmt(goal_seconds),
        "division": division,
        "division_label": div["label"],
        "results": div["results"],
        "approx_top_percent": None if math.isnan(rank) else round(rank, 1),
        **summary,
        "deep_link": deep_link,
        "related_links": {
            "simulator": deep_link,
            "finish_time_explorer": explorer_url(division=division, finish_seconds=goal_seconds),
            "benchmarks": BENCHMARKS,
        },
        "data_generated_at": pace.DATA["generatedAt"],
    }


def rank_finish_time(time: str | int | float, division: str = "men") -> dict[str, Any]:
    """Percentile / bracket rank for a finish time in a division."""
    finish_seconds = _parse_clock(time)
    div = _require_division(division)
    rank = pace.percentile_for(finish_seconds, div["finishPercentiles"])
    if math.isnan(rank):
        raise ToolError(f"no finish percentile data for division {division!r}")
    deep_link = explorer_url(division=division, finish_seconds=finish_seconds)
    return {
        "tool": "rank_finish_time",
        "finish_seconds": finish_seconds,
        "finish_time": pace.fmt(finish_seconds),
        "division": division,
        "division_label": div["label"],
        "results": div["results"],
        "approx_top_percent": round(rank, 1),
        "bracket": f"top {round(rank)}%",
        "deep_link": deep_link,
        "related_links": {
            "finish_time_explorer": deep_link,
            "simulator": SIMULATOR,
            "benchmarks": BENCHMARKS,
        },
        "data_generated_at": pace.DATA["generatedAt"],
        "note": "Percentiles read as top N% (lower is faster) from averaged per-event distributions.",
    }


def target_splits_for_percentile(
    percentile: float,
    division: str = "men",
    transitions: int = DEFAULT_TRANSITIONS,
) -> dict[str, Any]:
    """Target finish time and planned splits for the top X% in a division."""
    transitions = _parse_transitions(transitions)
    top = _finite_percentile(percentile)
    div = _require_division(division)
    finish_seconds = pace.time_for(top, div["finishPercentiles"])
    if math.isnan(finish_seconds):
        raise ToolError(f"no finish percentile data for division {division!r}")
    finish_seconds = int(round(finish_seconds))
    try:
        alloc, workouts = pace.allocate_plan(finish_seconds, transitions)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    summary = _summarize_plan(alloc, transitions, workouts)
    deep_link = short_share_url(alloc, transitions=transitions, division=division)
    return {
        "tool": "target_splits_for_percentile",
        "percentile": top,
        "division": division,
        "division_label": div["label"],
        "results": div["results"],
        "finish_seconds": finish_seconds,
        "finish_time": pace.fmt(finish_seconds),
        **summary,
        "deep_link": deep_link,
        "related_links": {
            "simulator": deep_link,
            "finish_time_explorer": explorer_url(division=division, finish_seconds=finish_seconds),
            "benchmarks": BENCHMARKS,
        },
        "data_generated_at": pace.DATA["generatedAt"],
        "note": (
            "Finish time comes from the division's finish-percentile table; "
            "run/station/Roxzone splits are the Rox Pace plan model for that finish "
            "(they sum to the finish time)."
        ),
    }


TOOLS = {
    "plan_target_time": plan_target_time,
    "rank_finish_time": rank_finish_time,
    "target_splits_for_percentile": target_splits_for_percentile,
}


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, indent=2).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    raw_length = handler.headers.get("Content-Length")
    if raw_length is None or raw_length == "":
        length = 0
    else:
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ToolError("invalid Content-Length") from exc
    if length < 0:
        raise ToolError("invalid Content-Length")
    if length > MAX_BODY_BYTES:
        raise ToolError(f"request body exceeds {MAX_BODY_BYTES} bytes")
    raw = handler.rfile.read(length) if length else b"{}"
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ToolError(f"invalid JSON body: {exc}") from exc
    if not isinstance(data, dict):
        raise ToolError("JSON body must be an object")
    return data


def make_handler() -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            if os.environ.get("ROX_PACE_HTTP_QUIET") == "1":
                return
            sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            try:
                self._do_GET()
            except Exception:
                _json_response(self, 500, {"error": "internal error"})

        def _do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/health"):
                _json_response(
                    self,
                    200,
                    {
                        "service": "rox-pace-ai-tools",
                        "tools": list(TOOLS),
                        "site": SITE,
                        "data_generated_at": pace.DATA["generatedAt"],
                    },
                )
                return
            if parsed.path == "/openapi.yaml":
                schema = Path(__file__).resolve().parents[1] / "schemas" / "openapi.yaml"
                self._send_bytes(200, schema.read_bytes(), "application/yaml; charset=utf-8")
                return
            if parsed.path == "/.well-known/ai-plugin.json":
                plugin = Path(__file__).resolve().parents[1] / "schemas" / "ai-plugin.json"
                self._send_bytes(200, plugin.read_bytes(), "application/json; charset=utf-8")
                return
            qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            self._dispatch(parsed.path, qs)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            try:
                payload = _read_json(self)
            except ToolError as exc:
                _json_response(self, 400, {"error": str(exc)})
                return
            except Exception:
                _json_response(self, 500, {"error": "internal error"})
                return
            self._dispatch(parsed.path, payload)

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, path: str, payload: dict[str, Any]) -> None:
            name = path.strip("/").replace("-", "_")
            if name not in TOOLS:
                _json_response(self, 404, {"error": f"unknown tool path {path!r}"})
                return
            try:
                result = TOOLS[name](**payload)
            except TypeError as exc:
                _json_response(self, 400, {"error": f"bad arguments: {exc}"})
                return
            except ToolError as exc:
                _json_response(self, 400, {"error": str(exc)})
                return
            except Exception:
                _json_response(self, 500, {"error": "internal error"})
                return
            _json_response(self, 200, result)

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8787) -> None:
    server = ThreadingHTTPServer((host, port), make_handler())
    print(f"rox-pace AI tools listening on http://{host}:{port}", file=sys.stderr)
    print(f"OpenAPI: http://{host}:{port}/openapi.yaml", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down", file=sys.stderr)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--division", default="men")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("plan_target_time", help="split a goal finish into run/station/Roxzone")
    p.add_argument("--goal", required=True, help="h:mm:ss, mm:ss, or seconds")
    p.add_argument("--transitions", type=int, default=DEFAULT_TRANSITIONS)
    _add_common(p)

    p = sub.add_parser("rank_finish_time", help="rank a finish time in a division")
    p.add_argument("--time", required=True, help="h:mm:ss, mm:ss, or seconds")
    _add_common(p)

    p = sub.add_parser("target_splits_for_percentile", help="finish + plan for top X%")
    p.add_argument("--percentile", type=float, required=True, help="top X percent, e.g. 25")
    p.add_argument("--transitions", type=int, default=DEFAULT_TRANSITIONS)
    _add_common(p)

    p = sub.add_parser("serve", help="local HTTP server for ChatGPT Actions / OpenAPI")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)

    args = parser.parse_args(argv)
    if args.command == "serve":
        serve(args.host, args.port)
        return 0

    try:
        if args.command == "plan_target_time":
            result = plan_target_time(args.goal, args.division, args.transitions)
        elif args.command == "rank_finish_time":
            result = rank_finish_time(args.time, args.division)
        else:
            result = target_splits_for_percentile(args.percentile, args.division, args.transitions)
    except ToolError as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
