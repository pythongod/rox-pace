#!/usr/bin/env bash
# Stop hook: run the repo test suite before Claude ends a turn.
# Exit 2 on failure so Claude keeps working. Exit 0 when stop_hook_active is
# already set (Claude Code is continuing from a prior stop-hook block).
set -euo pipefail

ROOT="${CLAUDE_PROJECT_DIR:-}"
if [[ -z "$ROOT" ]]; then
  ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
fi

INPUT=""
if [[ ! -t 0 ]]; then
  INPUT="$(cat || true)"
fi

ACTIVE="$(
  printf '%s' "$INPUT" | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
if not raw:
    print("0")
    raise SystemExit
try:
    data = json.loads(raw)
except json.JSONDecodeError:
    print("0")
    raise SystemExit
active = data.get("stop_hook_active") if isinstance(data, dict) else False
print("1" if active in (True, "true", "True", 1, "1") else "0")
'
)"

if [[ "$ACTIVE" == "1" ]]; then
  exit 0
fi

# Avoid recursive stop-hook invocations if a test exercises this script.
if [[ "${ROX_PACE_IN_STOP_HOOK:-}" == "1" ]]; then
  exit 0
fi

cd "$ROOT"
export ROX_PACE_IN_STOP_HOOK=1
if ! python3 -m unittest discover -s tests -q; then
  echo "Tests failed. Fix failing tests before stopping." >&2
  exit 2
fi

exit 0
