#!/usr/bin/env bash
# =============================================================================
#  ONE-TIME SETUP — run in your own terminal:      bash scripts/setup.sh
#
#   1. installs timelog (+ Google libraries) into .venv with your system Python
#   2. makes the `timelog` command work in every terminal
#   3. creates your settings file, pre-filled with everything already known
#      (office LLM, model, Google credentials folder)
#   4. opens it so you fill in the few lines marked  <-- FILL IN
#   5. runs `timelog doctor`: tests the LLM, GitLab and Google sign-in
#
#  After this, the only daily command is:          timelog day
#  Safe to run again at any time: your existing settings are kept.
# =============================================================================
set -euo pipefail

# ---- your office values -----------------------------------------------------
# Kept OUT of git: put them in scripts/setup.local.sh (git-ignored; copy
# scripts/setup.local.example.sh), or export them before running this script.
# Anything still empty is asked for below.
SCRIPTS_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
[ -f "$SCRIPTS_DIR/setup.local.sh" ] && . "$SCRIPTS_DIR/setup.local.sh"
OFFICE_LLM="${OFFICE_LLM:-}"        # e.g. http://LLM-HOST:4000/v1
OFFICE_MODEL="${OFFICE_MODEL:-}"    # model name exactly as the server lists it
OFFICE_GITLAB="${OFFICE_GITLAB:-https://gitlab.com}"   # company GitLab server
MY_EMAIL="${MY_EMAIL:-}"            # work Google account (chat + meetings)
ask() {  # ask VAR "question" — only when VAR is empty
  local __v="$1"; [ -n "${!__v}" ] && return 0
  read -rp "$2: " "$__v"
}
ask OFFICE_LLM   "Office LLM URL (ends in /v1)"
ask OFFICE_MODEL "LLM model name (leave empty to pick later)"
ask MY_EMAIL     "Your work Google email"
# A GitLab token left in this file (mode 600, git-ignored) is moved into the
# settings file on the next run and then deleted:
PENDING_TOKEN="$SCRIPTS_DIR/.gitlab-token"
# -----------------------------------------------------------------------------

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
VENV_PY="$PROJECT/.venv/bin/python"
TL="$PROJECT/.venv/bin/timelog"
CFG="${TIMELOG_CONFIG:-$HOME/.config/timelog/config.toml}"

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[32m✓ %s\033[0m\n' "$*"; }
die()  { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

say "Step 1/5  Install timelog"
# The venv must use the system Python: one built with a snap Python (e.g. inside
# Claude Code) fails in a normal terminal with an OpenSSL error.
if [ ! -x "$TL" ] || [[ "$(readlink -f "$VENV_PY" 2>/dev/null)" == /snap/* ]] \
   || ! "$VENV_PY" -c 'import ssl, openai, googleapiclient, google_auth_oauthlib' 2>/dev/null; then
  bash "$PROJECT/scripts/install.sh"
else
  "$VENV_PY" -m pip install --quiet -e "$PROJECT[dev,google]"   # pick up new dependencies
  ok "already installed ($("$TL" --version))"
fi

say "Step 2/5  Make 'timelog' available in every terminal"
mkdir -p "$HOME/.local/bin"
ln -sf "$TL" "$HOME/.local/bin/timelog"
ok "linked $HOME/.local/bin/timelog"
if ! grep -qs 'HOME/.local/bin' "$HOME/.bashrc" && [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
  ok "added ~/.local/bin to PATH in ~/.bashrc"
fi
export PATH="$HOME/.local/bin:$PATH"
# Keys saved by the older setup script stay in use (an env var wins over the file).
# shellcheck disable=SC1091
[ -f "$HOME/.config/timelog/env" ] && . "$HOME/.config/timelog/env"

say "Step 3/5  Settings file: $CFG"
ARGS=(--gitlab-url "$OFFICE_GITLAB")
[ -n "$OFFICE_LLM" ]   && ARGS+=(--llm-url "$OFFICE_LLM")
[ -n "$OFFICE_MODEL" ] && ARGS+=(--model "$OFFICE_MODEL")
[ -n "$MY_EMAIL" ]     && ARGS+=(--email "$MY_EMAIL")
if [ -f "$PROJECT/meet-report/credentials.json" ]; then
  ARGS+=(--google-dir "$PROJECT/meet-report")
fi
if [ -f "$CFG" ]; then
  cp -p "$CFG" "$CFG.bak" && chmod 600 "$CFG.bak"
  ok "backup: $CFG.bak"
  timelog config init --upgrade "${ARGS[@]}"
else
  timelog config init "${ARGS[@]}"
fi

say "Step 4/5  GitLab token"
has_token() { "$VENV_PY" -c 'import sys; from timelog.config import load_config
sys.exit(0 if load_config().gitlab.has_token() else 1)'; }
if [ -s "$PENDING_TOKEN" ]; then
  # the path is passed, not the token, so it never shows up in `ps`
  "$VENV_PY" -c 'import sys; from timelog.config import set_value
set_value("gitlab.token", open(sys.argv[1]).read().strip())' "$PENDING_TOKEN"
  rm -f "$PENDING_TOKEN"
  ok "GitLab token saved in the settings file (and removed from $PENDING_TOKEN)"
elif has_token; then
  ok "GitLab token already set"
else
  echo "Create a personal access token (starts with glpat-, scope \"read_api\") at"
  echo "  $OFFICE_GITLAB/-/user_settings/personal_access_tokens"
  timelog config set gitlab.token       # asks; input is hidden
fi
read -rp "Review the whole settings file in your editor? [y/N] " ans
if [[ "$ans" =~ ^[Yy] ]]; then
  timelog config edit || die "the settings file has an error — run: timelog config edit"
fi

say "Step 5/5  Check everything (a browser may open once for Google sign-in)"
if ! timelog doctor; then
  printf '\n\033[33mFix the ✗ lines with:  timelog config edit   then run:  timelog doctor\033[0m\n'
  exit 1
fi

say "Done. Open a NEW terminal (or: source ~/.bashrc). Daily use:   timelog day"
