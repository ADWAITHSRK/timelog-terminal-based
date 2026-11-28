# timelog: User Guide

`timelog` turns your Git commits, Google Chat messages and Google Meet meetings
into a timesheet. Your office's LLM writes the task titles, details and hour
estimates.

This guide covers:

1. [What you need](#1-what-you-need)
2. [Install](#2-install)
3. [Getting your tokens and keys](#3-getting-your-tokens-and-keys)
   - [3.1 Office LLM API key](#31-office-llm-api-key)
   - [3.2 GitLab personal access token](#32-gitlab-personal-access-token)
   - [3.3 Google credentials (Chat + Calendar/Meet)](#33-google-credentials-chat--calendarmeet)
4. [Where to put the secrets (and keep them out of Git)](#4-where-to-put-the-secrets-and-keep-them-out-of-git)
5. [Check everything: `timelog doctor`](#5-check-everything-timelog-doctor)
6. [Commands with examples](#6-commands-with-examples)
7. [Daily, weekly and monthly routines](#7-daily-weekly-and-monthly-routines)
8. [The meet-report scripts](#8-the-meet-report-scripts)
9. [Troubleshooting](#9-troubleshooting)

For the full reference (config keys, exports, internals) see [USAGE.md](USAGE.md).

---

## 1. What you need

| Need | Why | Check |
|---|---|---|
| Linux / macOS (Windows works for everything except `setup.sh`) | | |
| **Python 3.11+** (the system Python, not one bundled in a snap) | runs timelog | `python3 --version` |
| `python3-venv` | creates the `.venv` | `python3 -m venv --help` |
| **Git** | reads commits | `git --version` |
| Network access to the **office LLM** (VPN if you are remote) | writes the entries | `curl http://LLM-HOST:4000/v1/models` |
| A **GitLab** account | finds your commits in every project | |
| A **Google Workspace** work account | chat messages + meetings for `timelog day` | |

On Ubuntu/Debian: `sudo apt install python3 python3-venv git`

---

## 2. Install

### Option A: one-command setup (recommended)

```bash
git clone <this-repo-url> git-commit-time-sheet
cd git-commit-time-sheet

# 1. your office values (git-ignored, never committed)
cp scripts/setup.local.example.sh scripts/setup.local.sh
chmod 600 scripts/setup.local.sh
nano scripts/setup.local.sh          # set OFFICE_LLM, OFFICE_MODEL, OFFICE_GITLAB, MY_EMAIL

# 2. (optional) put the Google OAuth file in place, see 3.3
cp ~/Downloads/client_secret_*.json meet-report/credentials.json

# 3. run the setup
bash scripts/setup.sh
```

`setup.sh` does five things:

1. Builds `.venv` with your system Python and installs timelog with the Google libraries.
2. Links `timelog` into `~/.local/bin` so it works in every terminal.
3. Writes `~/.config/timelog/config.toml` (mode 600) pre-filled with your values.
4. Asks for the GitLab token (input is hidden).
5. Runs `timelog doctor` to test every connection.

If you skipped `setup.local.sh`, the script asks for the values. You can run it
again at any time: your settings are kept and backed up to `config.toml.bak`.

Open a **new terminal** (or run `source ~/.bashrc`) afterwards.

### Option B: manual install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[google]'           # add ,dev for the tests:  '.[dev,google]'
timelog --version                    # → timelog 1.0.0
timelog config init --llm-url http://LLM-HOST:4000/v1 --model MODEL \
                    --gitlab-url https://gitlab.example.com --email you@company.com \
                    --google-dir "$PWD/meet-report"
timelog config edit                  # fill in the lines marked <-- FILL IN
```

To use it without activating the venv, use `pipx install .` or add `.venv/bin` to your `PATH`.

---

## 3. Getting your tokens and keys

timelog needs up to three secrets. Without one of them, the commands that use it
stop with a clear error, and the rest keep working.

| Secret | Needed for | Setting | Env var (wins if set) |
|---|---|---|---|
| LLM API key | every command that writes entries | `llm.api_key` | `TIMELOG_API_KEY` |
| GitLab token | `timelog day` (commits from all projects) | `gitlab.token` | `GITLAB_TOKEN` |
| Google `credentials.json` | `timelog day` (chat + meetings) | file in `day.google_dir` | – |

### 3.1 Office LLM API key

The office LLM is an OpenAI-compatible server (LiteLLM / vLLM / Ollama).

1. Ask your admin / AI team for an **API key** for the office LLM gateway. With
   LiteLLM it is a *virtual key* that starts with `sk-`. A plain Ollama server
   usually needs no key.
2. Find the exact model name:
   ```bash
   timelog models                         # once base_url + key are set
   # or: curl -H "Authorization: Bearer $KEY" http://LLM-HOST:4000/v1/models
   ```
3. Save it, using **one** of these:
   ```bash
   timelog config set llm.api_key         # asks, input hidden → saved in config.toml
   # or, in ~/.bashrc:
   export TIMELOG_API_KEY="sk-..."
   ```
   If the server needs no key: `timelog config set llm.api_key_env ""`.
4. Test it: `timelog ping` should print `OK in 0.8s — model replied: ...`.

### 3.2 GitLab personal access token

`timelog day` uses the token to find every commit you pushed that day, in every
project, without cloning anything. Read access is enough.

1. Sign in to your GitLab (for example `https://gitlab.example.com`).
2. Click your **avatar → Preferences → Access tokens** (direct link:
   `https://<your-gitlab>/-/user_settings/personal_access_tokens`).
3. Click **Add new token**:
   - **Name:** `timelog`
   - **Expiration date:** as long as your company allows (you will renew it, see below)
   - **Scopes:** tick **`read_api`** only.
4. Click **Create personal access token** and **copy it now**, because it is shown only
   once. It starts with `glpat-`.
5. Save it:
   ```bash
   timelog config set gitlab.token        # paste when asked; input hidden
   ```
   Or `export GITLAB_TOKEN="glpat-..."` in `~/.bashrc`.
6. Check that `gitlab.url` points at your server: `timelog config set gitlab.url https://gitlab.example.com`
7. Test it: `timelog doctor` should show a ✓ next to GitLab.

> **Do not use** a *feed token* or a *project/deploy token*: they cannot list
> your events across projects. timelog tells you when the token is the wrong kind.

**When it expires:** create a new one the same way, then run `timelog config set gitlab.token` again.

### 3.3 Google credentials (Chat + Calendar/Meet)

`timelog day` reads your Google Chat messages and your calendar's Meet meetings. It
needs an OAuth **Desktop app** client file, `credentials.json`. You create this
once, and it works for both Chat and Calendar.

1. Open <https://console.cloud.google.com/> and sign in with your **work** account.
2. Top bar → project picker → **New project** (e.g. `timelog`) → **Create**, then select it.
3. **APIs & Services → Library**. Search for and **Enable** each of these:
   - **Google Calendar API**
   - **Google Chat API**
4. **Google Chat API → Configuration** (needed once, or the Chat API refuses
   requests): fill in an app name (`timelog`), avatar URL and description. Untick
   "interactive features" and **Save**.
5. **APIs & Services → OAuth consent screen** (or **Google Auth Platform → Branding**):
   - User type **Internal** if your Workspace allows it (no review needed), otherwise
     **External**, and add yourself under **Test users / Audience**.
   - App name `timelog`, your email as the support and developer contact. **Save**.
6. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type: **Desktop app**, name `timelog` → **Create**.
   - Click **Download JSON**.
7. Save the file as `credentials.json` in the Google folder:
   ```bash
   mv ~/Downloads/client_secret_*.json  meet-report/credentials.json
   chmod 600 meet-report/credentials.json
   timelog config set day.google_dir "$PWD/meet-report"
   ```
8. Sign in once:
   ```bash
   timelog doctor
   ```
   A browser opens. Choose your work account and allow **read-only** access to
   Calendar and Chat. The sign-ins are saved next to `credentials.json` as
   `token.json` (Calendar) and `chat_token.json` (Chat), and refresh on their own.

If you see *"Google hasn't verified this app"*, click **Advanced → Go to timelog**.
It is your own app.
To sign in again (other account, changed scopes), delete `token.json` /
`chat_token.json` and run `timelog doctor`.

---

## 4. Where to put the secrets (and keep them out of Git)

| What | Where it lives | In Git? |
|---|---|---|
| LLM key, GitLab token, email, URLs | `~/.config/timelog/config.toml` (mode 600, outside the repo) | **No**, outside the repo |
| Office values for `setup.sh` | `scripts/setup.local.sh` | **No**, git-ignored |
| Template for the above | `scripts/setup.local.example.sh` | Yes (placeholders only) |
| `credentials.json`, `token.json`, `chat_token.json` | `meet-report/` (or your `day.google_dir`) | **No**, git-ignored |
| A token dropped in `scripts/.gitlab-token` | moved into the config by `setup.sh`, then deleted | **No**, git-ignored |
| Chat / meeting exports (`meet-report/*.csv`, `*.txt`), `timelog_*.md`, `*.xlsx` | repo folder | **No**, git-ignored |
| `.env`, `.env.*`, `*.pem`, `*.key` | anywhere | **No**, git-ignored and never sent to the LLM |

Rules of thumb:

- Use `timelog config set KEY` (hidden input) to change a secret. Don't put it on
  the command line, where it ends up in your shell history.
- `timelog config` and `timelog doctor` never print secrets.
- Before every commit, check: `git status` must not list any of the files above.
  `git check-ignore -v meet-report/token.json` shows which rule ignores a file.
- If a secret was ever committed, **revoke it** (GitLab: *Access tokens → Revoke*;
  Google: delete the OAuth client and create a new one) and create a new one.
  Removing the file from Git does not make the old secret safe again.

---

## 5. Check everything: `timelog doctor`

```bash
timelog doctor              # settings, LLM, GitLab, Google sign-in
timelog doctor --no-google  # skip Google (no browser)
```

Each line is ✓ (ok), ! (warning) or ✗ (must fix), with the fix written next to
it. Fix the ✗ lines with `timelog config edit` or `timelog config set`, then run
`timelog doctor` again.

---

## 6. Commands with examples

Run `timelog --help` or `timelog <command> --help` any time.

### Options most commands accept

| Option | Meaning |
|---|---|
| `-C PATH` / `--repo PATH` | Repository to read (default: current folder) |
| `--refresh` | Ask the LLM again instead of using the saved result |
| `--force` | With `--refresh`: also overwrite entries you edited by hand |
| `--json` | JSON output |
| `-f table\|csv\|xlsx\|md\|json` | Output format |
| `-o FILE` | Write to a file (format taken from the extension) |

Dates accept `YYYY-MM-DD`, `today`, `yesterday` or `Nd` (N days ago).

### The daily timelog: `timelog day`

```bash
timelog day                              # today
timelog day yesterday
timelog day 2026-11-24 -o 2026-11-24.md  # save as Markdown
timelog day 3d --format csv -o day.csv
timelog day --no-chat                    # skip Google Chat
timelog day --no-meet                    # skip meetings
timelog day --source csv                 # use the saved meet-report CSVs, not the live API
timelog day --commits local -C ~/work/api -C ~/work/web   # only these local clones
timelog day --commits gitlab             # only GitLab, all projects
timelog day --refresh                    # re-ask the LLM
```

The day's report merges chats, meetings and commits into tasks with hours, and adds
`day.standup_hours` (1.5 h) for stand-up and alert checking on every active day.

### One commit: `timelog commit`

```bash
timelog commit                 # HEAD
timelog commit a1b2c3d
timelog commit HEAD~2 -C ~/work/api
timelog commit HEAD --refresh --json
```

### A whole branch: `timelog branch`

```bash
timelog branch                              # current branch vs main
timelog branch feature/login --base develop
timelog branch --no-summary                 # no summary call
timelog branch -o login.xlsx
```

### Any range: `timelog range`

```bash
timelog range v1.2.0..v1.3.0
timelog range main~20..main --format md -o sprint.md
```

### Fix an entry: `timelog edit`

```bash
timelog edit a1b2c3d --hours 2.5
timelog edit a1b2c3d --title "Implement JWT login" --category feature
timelog edit a1b2c3d --details "Includes code review time."
```
Categories: `feature bugfix refactor test docs config devops other`. Edited entries
are marked `*` and kept on `--refresh`.

### Export saved entries: `timelog export` (no LLM calls)

```bash
timelog export -o timesheet.xlsx
timelog export feature/login --base develop -o login.csv
timelog export --format md
```

### Report across all repos: `timelog report` (no LLM calls)

```bash
timelog report --since today
timelog report --author "$(git config user.name)" --since 7d -o week.xlsx
timelog report --since 2026-11-01 --until 2026-11-30 -o november.xlsx
timelog report --repo-name shop-api --since yesterday --format csv
```

### Log every commit automatically: `timelog hook`

```bash
timelog hook install     # in each repo (adds a post-commit hook, runs in background)
timelog hook status
timelog hook uninstall
timelog sync             # process commits queued while the LLM was offline
```

### Settings

```bash
timelog config                       # show settings (secrets hidden)
timelog config init                  # write a starter file
timelog config init --upgrade        # add new settings, keep yours
timelog config edit                  # open in your editor
timelog config set gitlab.token      # set a secret (hidden prompt)
timelog config set day.email you@company.com
timelog config set llm.model MODEL-NAME
timelog config set day.repos '["~/work/api", "~/work/web"]'
```

### Diagnostics

```bash
timelog doctor           # test everything
timelog ping             # test only the LLM
timelog models           # list the LLM server's model names
timelog show HEAD --no-diff   # what timelog reads from a commit (no LLM call)
```

### Exit codes

`0` ok · `1` user/Git/config problem · `2` bad command-line usage · `3` LLM unreachable or rejected the request.

---

## 7. Daily, weekly and monthly routines

```bash
# every working day, before you log off
timelog day -o ~/timesheets/$(date +%F).md

# forgot yesterday?
timelog day yesterday

# end of a feature branch
timelog branch && timelog export -o feature.xlsx

# weekly / monthly sheet
timelog report --since 7d -o week.xlsx
timelog report --since 2026-11-01 --until 2026-11-30 -o november.xlsx
```

---

## 8. The meet-report scripts

The scripts in `meet-report/` write monthly CSV reports. `timelog day --source csv`
(or `auto`, when the live API fails) reads them. They use the same `credentials.json`.

```bash
cd meet-report
python meet_monthly_report.py 2026-11               # → meet_report_2026-11.csv
python meet_monthly_report.py 2026-11 --all         # include meetings you didn't accept
python chat_messages_report.py 2026-11 you@company.com   # → chat_you_2026-11.csv / .txt
```

Their output contains private chat and meeting data and is git-ignored.

---

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| `timelog: command not found` | Open a new terminal or `source ~/.bashrc`; or run `bash scripts/setup.sh` again |
| `libcrypto.so.3 ... OPENSSL_3.3.0 not found` / `bad interpreter` | `.venv` was built with a snap Python. Rebuild it: `bash scripts/install.sh` |
| `Set TIMELOG_API_KEY ...` | `timelog config set llm.api_key` |
| `LLM ... not reachable after 3 tries` | VPN / network; check `llm.base_url` ends in `/v1`; `timelog ping` |
| `404 ... model` | Wrong model name: `timelog models`, then `timelog config set llm.model NAME` |
| `401` from the LLM | Wrong or expired API key |
| `401` / `403` from GitLab | Token expired, revoked, or missing `read_api`. Create a new one (3.2) |
| GitLab says *feed token* | You pasted the feed token; create a **personal access token** |
| `No credentials.json in ...` | Put the file in `day.google_dir` (3.3) |
| Google `access_denied` / `403 ... has not been used` | Enable the Calendar + Chat APIs in the same Cloud project; add yourself as a test user |
| Google Chat `404 ... Chat app not found` | Fill in **Google Chat API → Configuration** (3.3 step 4) |
| Wrong Google account | Delete `token.json` and `chat_token.json`, run `timelog doctor` |
| An entry shows `!` (needs review) | `timelog commit <id> --refresh`, or `timelog edit` |
| Hook logs nothing | `timelog hook status`, then `timelog sync`; reinstall after recreating the venv |
