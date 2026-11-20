# Timelog — AI Commit Timesheet Tool
### 5-Day Build Plan

| Item | Value |
|---|---|
| Tool name | `timelog` |
| Type | Python terminal (CLI) tool |
| What it does | Reads Git commits and asks the office local LLM to write the **task details** and **estimate the time consumed** |
| Duration | **5 working days** (1 developer) |
| Language | Python 3.11+ |

---

## 1. Core Idea

```
 Commit ID ──► Read commit from Git ──► Send to local LLM ──► LLM returns:
 (or branch)   (message, files, diff)                          • task title
                                                              • task details
                                                              • category
                                                              • time consumed (hours)
                                                         ──► Save + show + export timesheet
```

- **The LLM writes every detail and estimates the hours.** The tool does no time calculation of its own.
- **Branch total** = the sum of the LLM's per-commit hours. The LLM also writes the branch summary and plan.
- The user can correct any entry by hand (`timelog edit`).

---

## 2. Commands (v1 scope)

| Command | What it does |
|---|---|
| `timelog commit <id>` | Timelog entry for one commit (`HEAD` works too) |
| `timelog branch <name> --base main` | Timesheet for every commit on a branch, plus total hours, summary and plan |
| `timelog range <A>..<B>` | Entries for a range of commits |
| `timelog edit <id> --hours 2 --title "..."` | Manually correct an entry |
| `timelog export <branch> -o file.xlsx` | Save as Excel / CSV / Markdown |
| `timelog hook install` | Log every new commit automatically |
| `timelog ping` | Test the connection to the LLM |

Common options: `--refresh` (ignore the saved result and ask the LLM again), `--json`, `--format table|csv|xlsx|md`, `-o FILE`.

---

## 3. Example Output

```
$ timelog commit a1b2c3d

 Commit      a1b2c3d  (Ravi Kumar, 2026-11-18 11:42)
 Task        Add JWT login endpoint
 Category    feature
 Details     Implemented /api/login which validates user credentials and
             returns a signed JWT. Added token helper functions and
             unit tests for valid/invalid login.
 Subtasks    • Create login route  • Add token utils  • Write unit tests
 Time        2.5 hours  (complexity: medium)
```

```
$ timelog branch feature/login --base main

               Timesheet — feature/login
┏━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━┓
┃ Date       ┃ Commit  ┃ Task                      ┃ Category ┃ Hours ┃
┡━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━┩
│ 2026-11-18 │ a1b2c3d │ Add JWT login endpoint    │ feature  │  2.50 │
│ 2026-11-18 │ d4e5f6a │ Add login unit tests      │ test     │  1.00 │
│ 2026-11-19 │ 9f8e7d6 │ Fix token expiry handling │ bugfix   │  0.75 │
├────────────┼─────────┼───────────────────────────┼──────────┼───────┤
│            │         │ TOTAL                     │          │  4.25 │
└────────────┴─────────┴───────────────────────────┴──────────┴───────┘

Summary:  Adds JWT-based login with tests and an expiry fix.
Pending:  Refresh-token flow, rate limiting on /login
Next:     Add refresh endpoint; add integration tests
```

---

## 4. Tech Stack

| Need | Library |
|---|---|
| CLI commands | `typer` |
| Tables, colours, progress bar | `rich` |
| Git data | `subprocess` + `git` CLI (no extra library) |
| LLM calls | `openai` with your office `base_url` (works for Ollama, vLLM, LM Studio, LiteLLM) |
| Checking the LLM's JSON | `pydantic` |
| Saving results | `sqlite3` (built into Python) |
| Excel export | `openpyxl` |
| Config | `tomllib` (built into Python) |
| Tests | `pytest` |

> If your office LLM is **not** OpenAI-compatible, change only `llm.py` to use `httpx`/`requests`.

---

## 5. Project Structure

```
timelog/
├── pyproject.toml
├── README.md
├── timelog/
│   ├── __init__.py
│   ├── cli.py          # all commands
│   ├── config.py       # settings + API key
│   ├── models.py       # data structures
│   ├── git_reader.py   # read commits / branch commits
│   ├── llm.py          # call LLM, check JSON, retry
│   ├── prompts.py      # prompt text
│   ├── store.py        # SQLite save/load/edit
│   ├── service.py      # glue: commit → LLM → store
│   ├── exporters.py    # table / csv / xlsx / md
│   └── hook.py         # git post-commit hook
└── tests/
    ├── conftest.py     # temp git repo + fake LLM
    └── test_*.py
```

---

## 6. Configuration

File: `~/.config/timelog/config.toml` (Windows: `%APPDATA%\timelog\config.toml`)

```toml
[llm]
base_url     = "http://10.0.0.15:8000/v1"   # office LLM address
model        = "qwen2.5-coder-14b-instruct" # model name on the server
api_key_env  = "TIMELOG_API_KEY"            # env var that holds the key
timeout_sec  = 120
temperature  = 0.2
max_diff_chars = 24000                      # larger diffs get shortened

[git]
base_branch  = "main"
skip_merges  = true
ignore_files = ["*.lock", "package-lock.json", "dist/*", "build/*",
                "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]
```

The API key lives **only** in an environment variable:
```bash
export TIMELOG_API_KEY="your-key"     # Linux/Mac
setx TIMELOG_API_KEY "your-key"       # Windows
```

---

## 7. Data Structures (`models.py`)

```python
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field

class CommitInfo(BaseModel):
    sha: str
    short_sha: str
    author: str
    email: str
    date: datetime
    message: str
    files: list[str]
    lines_added: int
    lines_deleted: int
    diff: str

class LLMResult(BaseModel):                 # what the LLM must return
    task_title: str = Field(max_length=120)
    details: str
    category: Literal["feature", "bugfix", "refactor", "test",
                      "docs", "config", "devops", "other"]
    subtasks: list[str] = []
    complexity: Literal["low", "medium", "high"]
    estimated_hours: float = Field(ge=0.25, le=12)
    estimate_reason: str                    # one line: why this many hours

class TimelogEntry(BaseModel):              # what we save and export
    sha: str
    short_sha: str
    repo: str
    branch: str | None
    author: str
    date: datetime
    files_changed: int
    lines_added: int
    lines_deleted: int
    task_title: str
    details: str
    category: str
    subtasks: list[str]
    complexity: str
    hours: float
    estimate_reason: str
    edited: bool = False

class BranchSummary(BaseModel):             # LLM output for a whole branch
    summary: str
    completed: list[str]
    pending: list[str]
    next_steps: list[str]
```

---

## 8. LLM Prompts (`prompts.py`)

### 8.1 Commit prompt — system
```
You are an assistant that writes timesheet entries for software developers
from Git commits. Read the commit message, file list and diff, then:
1. Describe the work done in clear, professional language.
2. Estimate the realistic time a developer spent on this work, including
   understanding the code, writing it, and testing it.

Time guide:
- Tiny change (typo, config value, 1-10 lines)        : 0.25 - 0.5 h
- Small change (one function, simple fix)             : 0.5 - 1.5 h
- Medium change (feature part, several files, tests)  : 1.5 - 4 h
- Large change (new module, complex logic, many files): 4 - 8 h

Do not invent work that is not in the diff.
Return ONLY a JSON object with exactly these keys:
{
  "task_title": "short imperative title, max 12 words",
  "details": "2-4 sentences describing what was done and why",
  "category": "feature|bugfix|refactor|test|docs|config|devops|other",
  "subtasks": ["short step", "..."],
  "complexity": "low|medium|high",
  "estimated_hours": number,
  "estimate_reason": "one short sentence"
}
```

### 8.2 Commit prompt — user
```
Repository: {repo}
Branch: {branch}
Author: {author}
Date: {date}

Commit message:
{message}

Files changed ({n_files}, +{added} / -{deleted}):
{file_list}

Diff:
{diff}
```

### 8.3 Branch summary prompt
```
Below are the timesheet entries for all commits on branch "{branch}".
Total estimated time: {total_hours} hours.

{one line per entry: "- [date] (hours h) task_title: details"}

Return ONLY JSON:
{
  "summary": "3-5 sentences: purpose and result of this branch",
  "completed": ["..."],
  "pending": ["things that look unfinished"],
  "next_steps": ["..."]
}
```

### 8.4 Large diffs (simple rule for v1)
1. Remove the ignored files (lock files, build output, images).
2. If the diff is still longer than `max_diff_chars`, keep the first ~80 lines of each file and add `... (N more lines in this file)`.
3. Always send the **full file list with +/- counts**, so the LLM still sees the true size of the change for the hours estimate.

---

## 9. Storage (`store.py`)

SQLite file: `~/.local/share/timelog/timelog.db`

```sql
CREATE TABLE IF NOT EXISTS entries (
    sha        TEXT PRIMARY KEY,
    repo       TEXT,
    branch     TEXT,
    author     TEXT,
    date       TEXT,
    hours      REAL,
    data_json  TEXT,        -- full TimelogEntry
    edited     INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS pending (sha TEXT, repo_path TEXT, PRIMARY KEY (sha, repo_path));
```

- Before calling the LLM, check the table. If the commit is already saved, reuse it. A commit ID never changes, so the saved result is always valid. `--refresh` asks the LLM again.
- `timelog edit` updates the row and sets `edited = 1`. Edited rows are **never** overwritten by `--refresh` unless `--force` is also given.

---

## 10. Key Code Skeletons

### 10.1 Reading a commit (`git_reader.py`)
```python
import subprocess
from pathlib import Path

SEP = "\x1f"

def git(args: list[str], cwd: Path) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise GitError(r.stderr.strip())
    return r.stdout

def get_commit(ref: str, cwd: Path, ignore: list[str]) -> CommitInfo:
    sha = git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd).strip()
    meta = git(["show", "-s", f"--format=%H{SEP}%h{SEP}%an{SEP}%ae{SEP}%aI{SEP}%B", sha], cwd)
    full, short, author, email, date, message = meta.split(SEP, 5)

    files, added, deleted = [], 0, 0
    for line in git(["show", "--numstat", "--format=", sha], cwd).splitlines():
        a, d, path = line.split("\t", 2)
        files.append(path)
        added += int(a) if a.isdigit() else 0
        deleted += int(d) if d.isdigit() else 0

    excludes = [f":(exclude){p}" for p in ignore]
    diff = git(["show", "--format=", "--no-color", sha, "--", ".", *excludes], cwd)
    return CommitInfo(sha=full, short_sha=short, author=author, email=email,
                      date=date, message=message.strip(), files=files,
                      lines_added=added, lines_deleted=deleted, diff=diff)

def branch_commits(branch: str, base: str, cwd: Path, skip_merges=True) -> list[str]:
    args = ["log", "--reverse", "--format=%H", f"{base}..{branch}"]
    if skip_merges:
        args.insert(1, "--no-merges")
    return git(args, cwd).split()
```

### 10.2 Calling the LLM (`llm.py`)
```python
import os, re, time
from openai import OpenAI, APIConnectionError, APITimeoutError
from pydantic import BaseModel, ValidationError

def _json_only(text: str) -> str:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M)
    return text[text.find("{"): text.rfind("}") + 1]

class LLM:
    def __init__(self, cfg):
        self.cfg = cfg
        self.client = OpenAI(base_url=cfg.base_url,
                             api_key=os.environ[cfg.api_key_env],
                             timeout=cfg.timeout_sec)

    def _ask(self, messages) -> str:
        for attempt in range(3):
            try:
                r = self.client.chat.completions.create(
                    model=self.cfg.model, messages=messages,
                    temperature=self.cfg.temperature)
                return r.choices[0].message.content or ""
            except (APIConnectionError, APITimeoutError):
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))

    def ask_json(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": user}]
        raw = self._ask(msgs)
        try:
            return schema.model_validate_json(_json_only(raw))
        except (ValidationError, ValueError) as e:      # one repair attempt
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": f"Invalid JSON: {e}. Return ONLY the JSON object."}]
            return schema.model_validate_json(_json_only(self._ask(msgs)))
```

### 10.3 Main flow (`service.py`)
```python
def process_commit(ref, repo_path, cfg, store, llm, refresh=False) -> TimelogEntry:
    commit = get_commit(ref, repo_path, cfg.git.ignore_files)
    if not refresh and (saved := store.get(commit.sha)):
        return saved
    user_prompt = build_commit_prompt(commit, cfg)         # includes diff shortening
    try:
        result = llm.ask_json(COMMIT_SYSTEM, user_prompt, LLMResult)
    except Exception:
        result = fallback_result(commit)                    # commit message, 0.5 h, "other"
    entry = to_entry(commit, result, repo_path)
    store.save(entry)
    return entry

def process_branch(branch, base, repo_path, cfg, store, llm):
    shas = branch_commits(branch, base, repo_path)
    entries = [process_commit(s, repo_path, cfg, store, llm) for s in track(shas)]
    total = round(sum(e.hours for e in entries), 2)
    summary = llm.ask_json(BRANCH_SYSTEM, build_branch_prompt(branch, entries, total),
                           BranchSummary)
    return entries, total, summary
```

### 10.4 Git hook (`hook.py`) — written to `.git/hooks/post-commit`
```sh
#!/bin/sh
# >>> timelog >>>
command -v timelog >/dev/null 2>&1 && ( timelog commit HEAD --quiet --queue-on-fail >/dev/null 2>&1 & )
# <<< timelog <<<
exit 0
```
It runs in the background, so `git commit` is never slowed down. If the LLM is offline, the commit is queued, and `timelog sync` processes the queue later.

---

## 11. The 5-Day Plan

### 📅 Day 1 — Setup, Config and Git Reader
**Goal:** the tool installs and reads any commit correctly.

| Time | Task |
|---|---|
| Morning | Create the project structure, `pyproject.toml` and virtual environment; `pip install -e .`; add a Typer app with `--version` |
| Morning | `config.py`: load the TOML file plus defaults, read the API key from an env var, give a clear error if it's missing |
| Afternoon | `models.py`: `CommitInfo`, `LLMResult`, `TimelogEntry`, `BranchSummary` |
| Afternoon | `git_reader.py`: `get_commit`, `branch_commits`, `range_commits`, `current_branch`, `repo_name`, ignore patterns |
| Evening | Tests: a temporary Git repo fixture with 5 commits on a feature branch |

**✅ Done when:**
- [ ] `timelog --help` works.
- [ ] A debug command prints the correct message, files, +/- counts and diff for `HEAD`.
- [ ] `branch_commits("feature", "main")` returns only the feature commits, oldest first.

---

### 📅 Day 2 — LLM Connection and `timelog commit` (MVP)
**Goal:** one command turns a commit ID into a full timelog entry from the LLM.

| Time | Task |
|---|---|
| Morning | `llm.py`: client, retry, JSON extraction, one repair attempt; `timelog ping` command |
| Morning | `prompts.py`: commit system and user prompts (Section 8); diff shortening rule (8.4) |
| Afternoon | `service.py`: `process_commit` with a fallback entry when the LLM fails |
| Afternoon | `cli.py`: `timelog commit <id>` with a `rich` panel output and a `--json` flag |
| Evening | **Test on 10 real office commits** (small, medium, large); adjust the prompt wording and time guide |

**✅ Done when:**
- [ ] `timelog ping` connects to the office LLM.
- [ ] `timelog commit HEAD` shows a title, details, category, subtasks and **estimated hours**.
- [ ] The LLM returns valid JSON for at least 9 of the 10 test commits (the fallback handles the rest).

> ⚠ **Check on Day 2:** confirm the model name, and that the endpoint is OpenAI-compatible.

---

### 📅 Day 3 — Saving, Editing and Branch Timesheet
**Goal:** results are saved, can be corrected, and whole branches work.

| Time | Task |
|---|---|
| Morning | `store.py`: SQLite tables, `get`, `save`, `update` (edit), `list_by_branch` / `list_by_author_dates` |
| Morning | Wire the store into `process_commit`; add the `--refresh` flag |
| Morning | `timelog edit <id> --hours --title --details` |
| Afternoon | `process_branch` and `process_range` with a `rich` progress bar; total = sum of LLM hours |
| Afternoon | Branch summary prompt and LLM call → `BranchSummary` |
| Evening | `timelog branch` and `timelog range` commands with a table, total row and summary, completed, pending and next steps |

**✅ Done when:**
- [ ] Running `timelog commit HEAD` a second time is instant (no LLM call).
- [ ] An edited entry keeps its edited hours.
- [ ] `timelog branch feature/x --base main` prints the full timesheet, the total hours and the plan.

---

### 📅 Day 4 — Export and Automatic Hook
**Goal:** a timesheet file you can submit, and automatic logging.

| Time | Task |
|---|---|
| Morning | `exporters.py`: CSV export (columns: date, author, branch, commit, task, details, category, hours) |
| Morning | Excel export: a `Timesheet` sheet (bold header, frozen row, autofilter, `=SUM` total), a `Daily Total` sheet (date × author hours), and a `Branch Summary` sheet |
| Afternoon | Markdown export (table plus summary sections) |
| Afternoon | `--format` / `-o` on `commit`, `branch` and `range`; `timelog export` command |
| Evening | `hook.py`: `timelog hook install` / `uninstall` (safe append with markers); `--queue-on-fail` and `timelog sync` |

**✅ Done when:**
- [ ] The `.xlsx` opens in Excel with correct totals.
- [ ] After `timelog hook install`, a new commit is logged automatically within about 30 s, and `git commit` is not slowed down.
- [ ] With the LLM offline, the commit is queued, and `timelog sync` processes it later.

---

### 📅 Day 5 — Testing, Polish and Release
**Goal:** stable, documented, and in use by the team.

| Time | Task |
|---|---|
| Morning | Unit tests with a **fake LLM**: git reader, JSON repair or fallback, store save/edit, branch total, exporters |
| Morning | Error messages and exit codes: not a repo, bad commit ID, missing API key, LLM down |
| Afternoon | Test on Windows and Linux; run a branch with 50+ commits |
| Afternoon | README: install, config, every command with examples |
| Evening | Hand to 2–3 developers; compare the LLM's hours with their real hours for a few commits; tune the time guide in the prompt; tag **v1.0.0** |

**✅ Done when:**
- [ ] All tests pass.
- [ ] Every command in Section 2 works.
- [ ] Developers rate most task details as accurate, and hour estimates feel reasonable.

---

## 12. Summary Timeline

| Day | Focus | Result |
|---|---|---|
| **1** | Setup + config + Git reader | Reads any commit or branch |
| **2** | LLM + `timelog commit` | 🎯 **Working MVP** |
| **3** | Storage + edit + branch | 🎯 **Branch timesheet with total hours and plan** |
| **4** | Excel/CSV/MD + hook | Submittable timesheet + auto-logging |
| **5** | Tests + docs + pilot | **v1.0.0 released** |

---

## 13. Error Handling (minimum for v1)

| Problem | What the tool does |
|---|---|
| Not inside a Git repo | "Not a git repository — use --repo PATH" |
| Wrong commit ID | "Commit '<id>' not found" |
| API key not set | "Set TIMELOG_API_KEY environment variable" |
| LLM offline or timeout | Retry 3 times → show an error (the hook queues the commit instead) |
| LLM gives bad JSON | One repair request → fallback entry (commit message, 0.5 h, marked for review) |
| One commit fails in a branch run | Continue with the others and list the failed IDs at the end |

---

## 14. Risks and Tips

| Risk | Tip |
|---|---|
| LLM hours too high or too low | Tune the **time guide** in the system prompt after the Day 5 pilot; use `timelog edit` for corrections |
| Vague commit messages ("fix", "wip") | The diff gives the LLM most of the meaning; encourage clear commit messages |
| Huge commits | Diff shortening plus the full file list with +/- counts keeps the estimate reasonable |
| Secrets in diffs | `.env`, `*.pem` and `*.key` are always excluded; the LLM is on the office network |
| Slow LLM on big branches | Results are saved, so only new commits are sent the next time |

---

## 15. After v1 (optional ideas)
- `timelog report --author X --since DATE`: a personal weekly or monthly timesheet.
- Read Jira ticket IDs from branch names into a column.
- `timelog wip`: details for uncommitted changes.
- Push worklogs directly to Jira or Azure DevOps.

---

## Appendix — `pyproject.toml`
```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "timelog"
version = "1.0.0"
requires-python = ">=3.11"
dependencies = ["typer>=0.12", "rich>=13.7", "openai>=1.40",
                "pydantic>=2.7", "openpyxl>=3.1"]

[project.optional-dependencies]
dev = ["pytest>=8", "pytest-mock>=3.12"]

[project.scripts]
timelog = "timelog.cli:app"
```
