# timelog — User Guide

`timelog` reads your Git commits and asks your office's local LLM to write a
timesheet entry for each one: a task title, a description, a category,
sub-tasks and an **estimate of the hours spent**. You can view the results in the
terminal, correct them by hand, and export them to Excel, CSV, Markdown or JSON.

---

## Contents

1. [How it works](#1-how-it-works)
2. [Installation](#2-installation)
3. [Configuration](#3-configuration)
4. [Quick start (5 minutes)](#4-quick-start-5-minutes)
5. [Command reference](#5-command-reference)
6. [Everyday workflows](#6-everyday-workflows)
7. [Export formats](#7-export-formats)
8. [Automatic logging with the Git hook](#8-automatic-logging-with-the-git-hook)
9. [Where data is stored](#9-where-data-is-stored)
10. [Privacy and secrets](#10-privacy-and-secrets)
11. [Exit codes](#11-exit-codes)
12. [Troubleshooting](#12-troubleshooting)
13. [Tuning the hour estimates](#13-tuning-the-hour-estimates)
14. [Development](#14-development)

---

## 0. Two-command setup

```bash
bash scripts/setup.sh     # once
timelog day               # daily
```

`setup.sh` installs timelog (with the Google libraries), puts `timelog` on your
PATH, writes `~/.config/timelog/config.toml` pre-filled with the office LLM, model,
GitLab server and email from `scripts/setup.local.sh` (git-ignored) and the
`meet-report` Google folder, opens it for the lines marked `<-- FILL IN`
(your work email, GitLab token), then runs `timelog doctor`. Running it again
keeps your settings and only adds what is missing (a backup goes to
`config.toml.bak`).

Secrets can be written in the settings file (`llm.api_key`, `gitlab.token`) —
it is created readable only by you — or kept in the env vars `TIMELOG_API_KEY`
and `GITLAB_TOKEN`, which win when set. `timelog config` never prints them. Change one value with `timelog config set KEY [VALUE]`,
e.g. `timelog config set gitlab.token` (asks, input hidden) when the token expires.

**How the LLM is reached:** timelog sends normal HTTP requests to `llm.base_url`
using the OpenAI-compatible API (`/v1/chat/completions`, `/v1/models`) that the
office server offers, with your key as a Bearer token. Requests stay on the
office network. One request per new commit (then cached), one per `timelog day`.

---

## 1. How it works

```
 commit ID / branch / range
        │
        ▼
 git_reader.py ── reads message, author, date, file list with +/- counts, diff
        │          (lock files, build output, images and secrets are removed from the diff)
        ▼
 store.py ─────── already saved?  ──yes──► reuse it (instant, no LLM call)
        │ no
        ▼
 prompts.py ───── builds the prompt (long diffs are shortened)
        ▼
 llm.py ───────── calls the LLM (3 tries), checks the JSON, asks once to repair it
        │          invalid twice → fallback entry (commit message, 0.5 h, "needs review")
        ▼
 store.py ─────── saves the entry in SQLite
        ▼
 exporters.py ─── terminal table / CSV / Excel / Markdown / JSON
```

Key points:

- **The LLM estimates the hours.** timelog does not calculate time itself. A
  branch total is simply the sum of the per-commit hours.
- **Each commit is sent to the LLM only once.** A commit ID never changes, so the
  saved result stays valid. Running the same command again is instant.
- **Your edits are respected.** Once you correct an entry with `timelog edit`, it is
  never overwritten unless you pass `--refresh --force` together.

---

## 2. Installation

Requirements: **Python 3.11+**, **Git** on your `PATH`, and network access to an
**OpenAI-compatible** LLM endpoint (Ollama, vLLM, LM Studio, LiteLLM, llama.cpp
server and others).

```bash
git clone <this-repo> timelog
cd timelog
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e .                     # add '.[dev]' to also install the test tools
# or simply: bash scripts/install.sh  (builds .venv with the system Python)
timelog --version                    # → timelog 1.0.0
```

> **Tip:** to use `timelog` from any terminal without activating the venv, either
> install it with `pipx install .`, or add `.venv/bin` to your `PATH`.

---

## 3. Configuration

### 3.0 Fastest way: the setup script

```bash
cp scripts/setup.local.example.sh scripts/setup.local.sh   # once: your office values (git-ignored)
bash scripts/setup.sh
```
It links `timelog` into `~/.local/bin`, asks for the API key (hidden input, saved in
`~/.config/timelog/env` with mode 600 and loaded from `~/.bashrc`), writes the config,
lists the server's models so you can pick one, then runs `timelog ping` and a first
`timelog commit`. Re-run it any time; the old config is backed up to `config.toml.bak`.

### 3.1 Create the config file

```bash
timelog config init       # writes a starter file
timelog config            # shows the active settings + whether the API key is set
```

| OS | Config file location |
|---|---|
| Linux / macOS | `~/.config/timelog/config.toml` (or `$XDG_CONFIG_HOME/timelog/config.toml`) |
| Windows | `%APPDATA%\timelog\config.toml` |
| Any (override) | the path in the `TIMELOG_CONFIG` environment variable |

### 3.2 Settings

```toml
[llm]
base_url       = "http://10.0.0.15:8000/v1"   # your office LLM address (must end in /v1 for most servers)
model          = "qwen2.5-coder-14b-instruct" # model name exactly as the server knows it
api_key_env    = "TIMELOG_API_KEY"            # NAME of the env var holding the key ("" = no key needed)
timeout_sec    = 120                          # per request
temperature    = 0.2                          # low = more consistent estimates
max_diff_chars = 24000                        # longer diffs are shortened before sending

[git]
base_branch  = "main"                         # default for `timelog branch --base`
skip_merges  = true                           # leave merge commits out of branch/range timesheets
ignore_files = ["*.lock", "package-lock.json", "dist/*", "build/*",
                "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]
```

Any setting you leave out takes its default value. A typo in a setting name (for
example `modle`) is reported as an error, so mistakes don't go unnoticed.

**`ignore_files` patterns:**
- A pattern **without** `/` matches the file name in any folder: `*.lock` matches
  `poetry.lock` and `web/yarn.lock`.
- A pattern **with** `/` matches from the repository root: `dist/*` matches
  everything under the top-level `dist/` folder, but not `src/dist/`.
- Ignored files are left out of the diff, but they still appear in the file list
  with their +/- counts, so the LLM knows how large the change really was.

### 3.3 The API key

The key is read from the environment variable named in `api_key_env` or, if that
is not set, from `llm.api_key` in the config file (mode 600, outside the repo;
set it with `timelog config set llm.api_key`, input hidden):

```bash
# Linux / macOS — add to ~/.bashrc or ~/.zshrc to keep it
export TIMELOG_API_KEY="your-key"

# Windows (new terminals pick it up)
setx TIMELOG_API_KEY "your-key"
```

If your server needs no key (for example a plain local Ollama), set
`api_key_env = ""` in the config.

### 3.4 Example endpoints

| Server | `base_url` | `model` example |
|---|---|---|
| Ollama | `http://HOST:11434/v1` | `qwen2.5-coder:14b` |
| vLLM | `http://HOST:8000/v1` | `Qwen/Qwen2.5-Coder-14B-Instruct` |
| LM Studio | `http://HOST:1234/v1` | the model id shown in LM Studio |
| LiteLLM proxy | `http://HOST:4000/v1` | your proxy's model alias |

### 3.5 Test the connection

```bash
timelog models      # list the model names the server offers
timelog ping
# Connecting to http://10.0.0.15:8000/v1 (model: qwen2.5-coder-14b-instruct) ...
# OK in 0.8s — model replied: '{"ok": true}'
```

---

## 4. Quick start (5 minutes)

```bash
cd ~/work/my-project               # any Git repository

timelog ping                       # 1. is the LLM reachable?
timelog show HEAD --no-diff        # 2. (optional) see what timelog reads from a commit
timelog commit HEAD                # 3. timesheet entry for your last commit
timelog branch                     # 4. timesheet for your whole current branch vs main
timelog edit a1b2c3d --hours 2     # 5. fix an estimate you disagree with
timelog export -o timesheet.xlsx   # 6. Excel file to submit
timelog hook install               # 7. log every future commit automatically
```

Example output of `timelog commit`:

```
Commit    a1b2c3d  (Ravi Kumar, 2026-11-18 11:42)
Repo      shop-api  (branch: feature/login)
Task      Add JWT login endpoint
Category  feature
Details   Implemented /api/login which validates user credentials and returns a
          signed JWT. Added token helper functions and unit tests.
Subtasks  • Create login route
          • Add token utils
          • Write unit tests
Changes   4 files, +182 / -6
Time      2.5 hours  (complexity: medium)
Why       New endpoint plus helpers and tests across several files.
```

Example output of `timelog branch feature/login`:

```
                 Timesheet — feature/login
┏━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━┓
┃ Date       ┃ Commit  ┃ Task                      ┃ Category ┃ Hours ┃
┡━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━┩
│ 2026-11-18 │ a1b2c3d │ Add JWT login endpoint    │ feature  │  2.50 │
│ 2026-11-18 │ d4e5f6a │ Add login unit tests      │ test     │ 1.00* │
│ 2026-11-19 │ 9f8e7d6 │ Fix token expiry handling │ bugfix   │  0.75 │
├────────────┼─────────┼───────────────────────────┼──────────┼───────┤
│            │         │ TOTAL                     │          │  4.25 │
└────────────┴─────────┴───────────────────────────┴──────────┴───────┘
* edited by hand   ! LLM fallback, needs review (timelog edit)

Summary:   Adds JWT-based login with tests and an expiry fix.
Completed: JWT login endpoint; Unit tests; Expiry fix
Pending:   Refresh-token flow; Rate limiting on /login
Next:      Add refresh endpoint; Add integration tests
```

---

## 5. Command reference

Run `timelog --help` or `timelog <command> --help` for the built-in help.

### Common options

| Option | Meaning |
|---|---|
| `-C, --repo PATH` | Repository to read (default: current folder; any sub-folder works) |
| `--refresh` | Ignore the saved result and ask the LLM again |
| `--force` | With `--refresh`: also overwrite entries you edited by hand |
| `--json` | Print JSON (same as `--format json`) |
| `-f, --format` | `table` · `csv` · `xlsx` · `md` · `json` |
| `-o, --output FILE` | Write to a file; the format is taken from the extension unless `--format` is given |

---

### `timelog commit [REF]`

Creates (or shows the saved) entry for one commit. `REF` can be a full or short
SHA, `HEAD`, `HEAD~3`, a tag or a branch name. The default is `HEAD`.

```bash
timelog commit                       # HEAD
timelog commit a1b2c3d
timelog commit HEAD~2 -C ~/work/api
timelog commit HEAD --refresh        # ask the LLM again
timelog commit HEAD --json
timelog commit HEAD -o entry.md
```

Options used by the Git hook: `--quiet` (no output) and `--queue-on-fail` (if the
LLM is unreachable or the API key is missing, queue the commit for `timelog sync`
instead of failing).

---

### `timelog branch [NAME] [--base BRANCH]`

Timesheet for every commit that is on `NAME` but **not** on the base branch, from
oldest to newest, with a total row and an LLM-written summary (completed, pending,
next steps).

```bash
timelog branch                              # current branch vs git.base_branch
timelog branch feature/login --base develop
timelog branch --no-summary                 # skip the summary LLM call
timelog branch -o login.xlsx                # write Excel instead of printing
timelog branch --format csv > login.csv
```

- Merge commits are skipped (`git.skip_merges`).
- Only commits that have not been logged before are sent to the LLM. The summary is
  also saved and reused until an entry changes.
- If one commit fails (for example a Git error), the others continue and the failed
  IDs are listed at the end. If the LLM becomes unreachable, the remaining commits
  are skipped straight away instead of waiting for each one to time out. Run the
  command again later: finished commits are already saved.

---

### `timelog range A..B`

The same as `branch`, but for any commit range: commits after `A`, up to and
including `B`.

```bash
timelog range v1.2.0..v1.3.0
timelog range a1b2c3d..HEAD --format md -o sprint-12.md
timelog range main~20..main --no-summary
```

---

### `timelog edit REF [--hours H] [--title T] [--details D] [--category C]`

Corrects a saved entry. The entry is marked as **edited**, shown with `*` in tables
and `yes` in the *Edited* column of exports, and kept when you use `--refresh`.

```bash
timelog edit a1b2c3d --hours 3
timelog edit a1b2c3d --title "Implement JWT login" --category feature
timelog edit a1b2c3d --details "Pair-programmed with Anu; includes code review time."
```

- Categories: `feature`, `bugfix`, `refactor`, `test`, `docs`, `config`, `devops`, `other`.
- Hours can be from 0 to 24.
- Works outside the repository too: a short SHA is looked up in the database.
- Editing an entry that was marked **needs review** clears that mark.

---

### `timelog export [BRANCH] -o FILE`

Writes a branch timesheet from **saved** entries only. It makes no LLM calls, so it
is fast and works offline. If some commits on the branch have not been logged yet,
you get a warning to run `timelog branch` first.

```bash
timelog export -o timesheet.xlsx                     # current branch
timelog export feature/login --base develop -o login.csv
timelog export feature/login --format md             # print Markdown
```

---

### `timelog report [--author A] [--since D] [--until D] [--repo-name R]`

A personal or team timesheet across **all repositories** you have logged, built from
the database (no LLM calls).

```bash
timelog report --author ravi --since 7d                       # last 7 days
timelog report --author "Ravi Kumar" --since 2026-11-01 --until 2026-11-30 -o nov.xlsx
timelog report --since today
timelog report --repo-name shop-api --since yesterday --format csv
```

- `--author` matches part of the name, ignoring case.
- Dates can be `YYYY-MM-DD`, `today`, `yesterday` or `Nd` (N days ago). Both ends
  are inclusive.

---

### `timelog hook install | uninstall | status`

Installs a Git `post-commit` hook that logs each new commit in the background.
See [section 8](#8-automatic-logging-with-the-git-hook).

### `timelog sync`

Processes commits that were queued while the LLM was offline.

### `timelog models`

Lists the model names the server offers, and marks the one in your config. Use it
to fill in `llm.model`.

### `timelog ping`

Sends one tiny request to check that the URL, model and key are correct.

### `timelog show [REF] [--no-diff] [--json]`

Debug command: shows exactly what timelog reads from a commit (message, files,
+/- counts, which files are ignored, and the filtered diff). It does not call the
LLM.

### `timelog day [DATE]` — the daily timelog in one command

```bash
timelog day                      # today
timelog day yesterday -o day.md
timelog day 2026-11-02 --json
```

`DATE` is `YYYY-MM-DD`, `today`, `yesterday` or `Nd` (default: today). In order it:

1. **Chat** — reads every Google Chat message you sent that day.
2. **Meetings** — reads the Google Meet meetings on your calendar that day
   (declined ones are skipped).
3. **Commits** — finds every commit you authored that day, on any branch:
   - **GitLab (all projects):** when `GITLAB_TOKEN` is set, GitLab is asked which
     projects you pushed to, and each one for your commits and diffs. No clones
     needed. Commits are yours if the author email is one of your GitLab account
     emails, your chat email, or your `git config user.email`.
   - **Local clones:** also each repository in `day.repos` (or `-C PATH`,
     repeatable). Use this for commits you have not pushed yet.
   A commit found in both is counted once. `--commits gitlab|local|auto` picks
   the source (default `auto` = GitLab if the token is set, plus local repos).
   If GitLab cannot be read, the command stops with an error instead of
   printing a timelog with commits missing.
4. **Per-commit timesheet** — gets the timelog entry of each commit (saved result,
   or one LLM call per new commit, exactly like `timelog commit`).
5. **Final timelog** — sends all of the above to the LLM in one request; it merges
   related work into tasks with hours and writes a summary for the day.
6. **Stand-up** — on every *active* day (any commit, meeting or chat message) a
   fixed **"Stand-up meeting and alert checking"** task of `day.standup_hours`
   (1.5 h) is added. Meetings whose title matches `day.standup_pattern` are counted
   inside it, not twice.

Options: `--commits auto|gitlab|local`, `-e/--email`, `-a/--author`, `-C/--repo` (repeatable), `--google-dir`,
`--source auto|live|csv`, `--no-chat`, `--no-meet`, `--refresh`, `--force`,
`--json`, `--format table|csv|md|json`, `-o FILE`.

Setup, in the config:

```toml
[gitlab]
url       = "https://gitlab.com"                # or your company GitLab server
token_env = "GITLAB_TOKEN"

[day]
email      = "you@company.com"                 # work Google account (chat)
git_author = ""                                # "" = each repo's git config user.email
repos      = ["~/work/api", "~/work/scrapers"]
google_dir = "~/Study/git-commit-time-sheet/meet-report"
standup_hours = 1.5
```

Create the GitLab token under **Preferences → Access tokens** with the
`read_api` scope, then `export GITLAB_TOKEN=...` (for example in `~/.bashrc`).

`google_dir` holds the same `credentials.json` (and `token.json` /
`chat_token.json` sign-ins) as the `meet-report` scripts. Live reading needs
`pip install -e '.[google]'`. With `--source auto` (default), if live reading
fails, timelog falls back to the monthly CSVs those scripts wrote
(`meet_report_YYYY-MM.csv`, `chat_<name>_YYYY-MM.csv`) in the same folder; if
neither works, that input is skipped with a warning.

### `timelog config` / `timelog config init`

Shows the active settings, the config and database paths, and whether the API key
is set. `init` writes a starter config file.

---

## 6. Everyday workflows

### Daily: log as you go
```bash
timelog hook install            # once per repository
# ...work and commit as usual...
timelog report --since today    # what did I do today?
```

### End of a feature branch
```bash
timelog branch                  # review the entries and the summary
timelog edit 9f8e7d6 --hours 1.5
timelog export -o feature-login.xlsx
```

### Weekly / monthly timesheet
```bash
timelog report --author "$(git config user.name)" --since 7d -o week.xlsx
```

### Sprint or release report
```bash
timelog range v1.2.0..v1.3.0 -o release-1.3.md
```

### Back-fill old work
```bash
timelog branch feature/old-thing --base main   # logs everything not yet saved
timelog range HEAD~50..HEAD --no-summary       # last 50 commits on this branch
```

---

## 7. Export formats

| Format | How | Contents |
|---|---|---|
| **Excel** (`.xlsx`) | `-o file.xlsx` | Three sheets (see below) |
| **CSV** | `-o file.csv` or `--format csv` | Columns: date, author, repo, branch, commit, task, details, category, complexity, hours, edited, needs_review, plus a TOTAL row. Saved with a UTF-8 BOM so Excel shows names correctly. |
| **Markdown** | `-o file.md` or `--format md` | Table with a total row, then Summary / Completed / Pending / Next steps sections, then the full details of each entry |
| **JSON** | `--json` or `-o file.json` | `title`, `total_hours`, `entries[]`, `summary`, `failed[]` (for scripts) |
| **Table** | default | Coloured table in the terminal |

**The Excel workbook contains:**
1. **Timesheet**: one row per commit, with a bold frozen header, an autofilter and a
   `=SUM()` total row. Edited and needs-review entries are flagged in their own
   columns.
2. **Daily Total**: date × author grid of hours, with row and column totals.
3. **Branch Summary**: title, total hours (linked to the Timesheet total), commit
   count, and the LLM's summary, completed, pending and next steps.

---

## 8. Automatic logging with the Git hook

```bash
timelog hook install       # in each repository you want logged
timelog hook status
timelog hook uninstall
```

What happens:
- The hook is written to `.git/hooks/post-commit` (or to your `core.hooksPath`).
  If a hook already exists, timelog adds its own block between
  `# >>> timelog >>>` and `# <<< timelog <<<` markers and leaves the rest alone.
  `uninstall` removes only that block.
- The hook starts timelog **in the background**, so `git commit` returns
  immediately. The entry appears within a few seconds (as long as the LLM takes to
  answer).
- The hook calls the Python interpreter that installed it, so it works even when
  your virtual environment is not activated. If that interpreter is moved, the hook
  falls back to `timelog` on your `PATH`. Run `timelog hook install` again after
  moving or re-creating your venv.
- If the LLM is offline or the API key is not available to Git, the commit is
  **queued**. Run `timelog sync` later to process the queue.

> **Note:** the hook runs with the environment of whatever runs `git commit`. If
> you commit from an IDE that does not load your shell profile, `TIMELOG_API_KEY`
> may be missing there. The commit is then queued, and `timelog sync` from your
> terminal processes it.

---

## 9. Where data is stored

| OS | Database |
|---|---|
| Linux / macOS | `~/.local/share/timelog/timelog.db` (or `$XDG_DATA_HOME/timelog/timelog.db`) |
| Windows | `%LOCALAPPDATA%\timelog\timelog.db` |
| Any (override) | the path in the `TIMELOG_DB` environment variable |

It is a normal SQLite file with three tables: `entries` (one row per commit),
`summaries` (cached branch summaries) and `pending` (the offline queue). Back it up
like any other file. To start over, delete it.

```bash
sqlite3 ~/.local/share/timelog/timelog.db \
  "select date, substr(sha,1,7), hours, edited from entries order by date desc limit 10"
```

---

## 10. Privacy and secrets

- Commit data is sent **only** to the `base_url` you configure, which should be
  your office's own LLM server.
- `.env`, `.env.*`, `*.pem` and `*.key` files are **always** removed from the diff,
  whatever the config says. Add any other sensitive patterns to
  `git.ignore_files` (for example `"secrets/*"`, `"*.p12"`).
- Use `timelog show <commit>` to see exactly what would be sent.
- Secrets (`llm.api_key`, `gitlab.token`) live only in the config file (mode 600,
  outside the repo) or in env vars; Google sign-ins and all report output are
  git-ignored. See [USER_GUIDE.md §4](USER_GUIDE.md#4-where-to-put-the-secrets-and-keep-them-out-of-git).

---

## 11. Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | User or Git problem: not a repository, unknown commit, bad config, missing API key, nothing to export, or some commits failed |
| `2` | Invalid command-line usage (unknown option and so on) |
| `3` | The LLM is unreachable, or rejected the request (wrong URL, model or key) |

---

## 12. Troubleshooting

| Message / symptom | What to do |
|---|---|
| `ImportError: ... libcrypto.so.3: version 'OPENSSL_3.3.0' not found` | `.venv` was built with a Python bundled inside a snap (such as Claude Code's). Rebuild it with your system Python: `bash scripts/install.sh` |
| `Not a git repository — use --repo PATH` | `cd` into the repository or pass `-C path/to/repo` |
| `Commit 'xyz' not found` | Check the ID with `git log --oneline` |
| `Set TIMELOG_API_KEY environment variable` | `export TIMELOG_API_KEY=...` (or set `api_key_env = ""` if your server needs no key). If you used `scripts/setup.sh` and use **zsh**, add `[ -f "$HOME/.config/timelog/env" ] && . "$HOME/.config/timelog/env"` to `~/.zshrc`; on **fish** run `set -Ux TIMELOG_API_KEY <key>` |
| `LLM at ... not reachable after 3 tries` | Check `base_url` (usually ends in `/v1`), the VPN or network, and that the server is running; then try `timelog ping` |
| `LLM request failed: ... 404 ... model` | The `model` name doesn't match the server. List the models with `curl $BASE_URL/models` |
| `LLM request failed: ... 401` | Wrong or expired API key |
| An entry shows `!` / *needs review* | The LLM gave invalid JSON twice, so a fallback was saved (commit message, 0.5 h). Run `timelog commit <id> --refresh`, or correct it with `timelog edit` |
| Second run still slow | Only new commits are sent to the LLM. If you used `--refresh`, everything is sent again |
| `Invalid config file ...: llm.modle: Extra inputs are not permitted` | A typo in the config file. The message names the bad key |
| Hook doesn't log anything | Run `timelog hook status`, then `timelog sync` to see whether commits were queued. Re-run `timelog hook install` if you re-created your venv |
| Branch shows commits from other branches | Pass the right base: `--base develop` |
| Excel total looks wrong | Totals are `=SUM()` formulas; make sure Excel calculation isn't set to manual |

---

## 13. Tuning the hour estimates

The time guide the LLM follows is in `timelog/prompts.py` (`COMMIT_SYSTEM`):

```
- Tiny change (typo, config value, 1-10 lines)        : 0.25 - 0.5 h
- Small change (one function, simple fix)             : 0.5 - 1.5 h
- Medium change (feature part, several files, tests)  : 1.5 - 4 h
- Large change (new module, complex logic, many files): 4 - 8 h
```

To calibrate it for your team:
1. Have 2–3 developers log a week of work, and write down the hours they really spent.
2. Compare their numbers with the estimates (`timelog report --since 7d --format csv`).
3. Adjust the ranges in the guide, then re-estimate with `timelog branch --refresh`.
   Hand-edited entries are kept.

Other settings that help:
- `temperature = 0.1–0.2` gives more consistent estimates.
- Raise `max_diff_chars` if your model has a large context window, so less of each
  diff is cut.
- Clear commit messages give better task titles. The diff carries most of the
  meaning, but "wip" and "fix" give the LLM very little to work with.

---

## 14. Development

```bash
pip install -e '.[dev]'
pytest                    # no LLM or network needed: tests use a fake LLM client
```

| Module | Responsibility |
|---|---|
| `timelog/cli.py` | All commands (Typer) |
| `timelog/config.py` | TOML settings, defaults, API key |
| `timelog/models.py` | `CommitInfo`, `LLMResult`, `TimelogEntry`, `BranchSummary` |
| `timelog/git_reader.py` | Reads commits, branches and ranges through the `git` CLI |
| `timelog/prompts.py` | Prompt text, file list and diff shortening |
| `timelog/llm.py` | OpenAI-compatible client, retries, JSON extraction and repair |
| `timelog/store.py` | SQLite: entries, summaries, offline queue |
| `timelog/service.py` | Glue: commit → LLM → store; branch and range runs |
| `timelog/exporters.py` | Terminal table, CSV, Excel, Markdown, JSON |
| `timelog/hook.py` | Installs and removes the post-commit hook |

If your LLM server is **not** OpenAI-compatible, only `llm.py` needs to change: keep
the `LLM.ask_json()` and `LLM.ping()` methods and replace the transport in `_ask()`.
