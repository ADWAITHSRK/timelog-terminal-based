# timelog

Turns Git commits into timesheet entries (task details + estimated hours) using
your office's local LLM. See `TIMELOG_5DAY_PLAN.md` for the full design.

**Status:** Day 1 — setup, config and Git reader. No LLM calls yet.

## Install (development)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest
```

## Commands so far

| Command | What it does |
|---|---|
| `timelog --version` | Print the version |
| `timelog show [REF] [-C REPO] [--no-diff] [--json]` | Debug: what timelog reads from a commit (message, files, +/- counts, filtered diff) |
| `timelog config` | Show the active settings and whether the API key env var is set |
| `timelog config init` | Write a starter config file |

Config file: `~/.config/timelog/config.toml` (Windows: `%APPDATA%\timelog\config.toml`,
override with `TIMELOG_CONFIG`). The API key is read only from the env var named
in `llm.api_key_env` (default `TIMELOG_API_KEY`).

`.env`, `.env.*`, `*.pem` and `*.key` files are never included in the diff,
whatever the config says.
