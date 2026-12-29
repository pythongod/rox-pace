# Rox Pace: HYROX pacing skill

The **hyrox-pacing** agent skill brings the split model and race-result percentiles behind [rox-pace.com](https://rox-pace.com) to AI assistants that support Agent Skills, such as Claude Code and OpenClaw.

- **Goal splits.** Ask for a 1:25:00 plan and get all 8 runs and 8 stations, including the Roxzone.
- **Rankings.** Ask whether a finish or station time is good for your division: Open, Pro, Elite, Doubles or Relay.
- **Targets.** Ask what splits a top-25 % finish needs.
- **No account or API key.** The skill runs locally with Python's standard library and the data in `skills/hyrox-pacing/references/benchmarks.json`.

## Install

**Claude Code.** Add this repo as a marketplace once, then install the plugin:

```
/plugin marketplace add pythongod/rox-pace
/plugin install hyrox-pacing@rox-pace
```

From a terminal, the same in one line:

```bash
claude plugin marketplace add pythongod/rox-pace && claude plugin install hyrox-pacing@rox-pace
```

**Claude desktop app.** Go to Settings → Plugins → Add, add the marketplace `pythongod/rox-pace`, then install **hyrox-pacing**. The plugin search only finds plugins from marketplaces you have added.

**Other agents.** Copy `skills/hyrox-pacing` into your agent's skills folder.

## Use it directly

```bash
python3 skills/hyrox-pacing/scripts/hyrox_pace.py plan 1:25:00
python3 skills/hyrox-pacing/scripts/hyrox_pace.py percentile 1:25:00 --division women
python3 skills/hyrox-pacing/scripts/hyrox_pace.py station wall-balls 6:30 --division men
python3 skills/hyrox-pacing/scripts/hyrox_pace.py target 25 --division doublesMen
python3 skills/hyrox-pacing/scripts/hyrox_pace.py divisions
```

## AI tool wrapper (ChatGPT / OpenAPI)

Structured JSON tools for assistants, backed by the same `benchmarks.json`:

```bash
python3 skills/hyrox-pacing/scripts/rox_pace_tools.py plan_target_time --goal 1:25:00 --division men
python3 skills/hyrox-pacing/scripts/rox_pace_tools.py rank_finish_time --time 1:25:00 --division women
python3 skills/hyrox-pacing/scripts/rox_pace_tools.py target_splits_for_percentile --percentile 25 --division menPro
python3 skills/hyrox-pacing/scripts/rox_pace_tools.py serve --port 8787
```

Schemas live in `skills/hyrox-pacing/schemas/` (`openapi.yaml`, `tools.json`, `ai-plugin.json`). Every response includes a `https://rox-pace.com/…` deep link.

## Claude Code guardrails

Project `.claude/settings.json` denies reading `.env*` and running force-push / deploy / publish commands, and registers a Stop hook that runs `python3 -m unittest discover -s tests` (exit 2 on failure; exits 0 when `stop_hook_active` is set).

## Data

The percentiles come from public HYROX results and are aggregated only, with no individual athletes. rox-pace.com refreshes them every week. The **Sync benchmarks** workflow then pulls them from `https://rox-pace.com/data/skill-benchmarks.json` and commits any change with a new patch version.

Not affiliated with or endorsed by HYROX. HYROX is a trademark of its owner.

## License

MIT
