# timelog

Turns Git commits into timesheet entries (task details + estimated hours) using
your office's local LLM, through any OpenAI-compatible endpoint (Ollama, vLLM,
LM Studio, LiteLLM, ...).

📖 **Start here: [docs/USER_GUIDE.md](docs/USER_GUIDE.md)**: install, getting the
LLM key / GitLab token / Google credentials, and every command with examples.
Full reference: [docs/USAGE.md](docs/USAGE.md). Design: `TIMELOG_5DAY_PLAN.md`.

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest
```

## Set up

Two commands, in your own terminal:

```bash
cp scripts/setup.local.example.sh scripts/setup.local.sh   # once: your office values (git-ignored)
bash scripts/setup.sh     # once: install, create + fill the settings file, test everything
timelog day               # every day: the final timelog for today
```

Everything lives in **one settings file**, `~/.config/timelog/config.toml`
(readable only by you): office LLM, GitLab token, your email, Google folder.
`timelog config edit` opens it; `timelog doctor` tests every connection and
says how to fix what fails.

## Commands

| Command | What it does |
|---|---|
| `timelog commit [REF]` | Timelog entry for one commit (default `HEAD`) |
| `timelog branch [NAME] --base main` | Timesheet for a branch: entries, total hours, summary and plan |
| `timelog range A..B` | Entries for a range of commits |
| `timelog edit REF --hours 2 --title "..."` | Correct an entry by hand (kept on `--refresh`) |
| `timelog export [BRANCH] -o file.xlsx` | Save a branch timesheet as Excel / CSV / Markdown / JSON (no LLM calls) |
| `timelog day [DATE]` | **Final timelog for one day**: Google Chat + Meet + all your commits that day in every GitLab project, combined by the LLM (+1.5 h stand-up/alerts) |
| `timelog report --author NAME --since 7d` | Timesheet across all repos from saved entries |
| `timelog hook install` / `uninstall` / `status` | Log every new commit automatically |
| `timelog sync` | Process commits queued while the LLM was offline |
| `timelog doctor` | Test the settings, LLM, GitLab and Google sign-in; says how to fix problems |
| `timelog config edit` | Open the settings file |
| `timelog config set KEY [VALUE]` | Change one setting, e.g. `timelog config set gitlab.token` (asks, hidden) |
| `timelog ping` | Test the connection to the LLM |
| `timelog models` | List the model names the server offers |
| `timelog show [REF]` | Debug: what timelog reads from a commit |
| `timelog config` / `config init` | Show settings / write a starter config |

Common options: `-C PATH` (repository), `--refresh`, `--force`, `--json`,
`--format table|csv|xlsx|md|json`, `-o FILE`.

Results are cached in SQLite (`~/.local/share/timelog/timelog.db`), so each
commit goes to the LLM only once. `.env`, `.env.*`, `*.pem` and `*.key` files are
never sent to the LLM.
