#!/usr/bin/env bash
# (Re)create .venv with the SYSTEM Python and install timelog into it.
# Run in your own terminal:  bash scripts/install.sh
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$PROJECT/.venv"

ok()  { printf '\033[32m✓ %s\033[0m\n' "$*"; }
die() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

# Pick a Python >= 3.11 that is NOT bundled inside a snap (e.g. Claude Code's).
PY=""
for cand in python3.14 python3.13 python3.12 python3.11 python3; do
  p="$(command -v "$cand" 2>/dev/null)" || continue
  real="$(readlink -f "$p")"
  [[ "$real" == /snap/* ]] && continue
  if "$p" -c 'import sys, ssl; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    PY="$p"; break
  fi
done
[ -n "$PY" ] || die "No usable system Python 3.11+ found. Install it with: sudo apt install python3 python3-venv"
ok "using $PY ($("$PY" --version))"

"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || die "Python's venv module is missing. Install it with: sudo apt install python3-venv  (then run this again)"

if [ -d "$VENV" ]; then
  rm -rf "$VENV"
  ok "removed old .venv"
fi
"$PY" -m venv "$VENV"
ok "created .venv"

"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -e "$PROJECT[dev,google]"
ok "installed timelog + dependencies"

"$VENV/bin/python" -c 'import ssl, openai, openpyxl, typer, rich, pydantic, googleapiclient, google_auth_oauthlib' \
  || die "import check failed — see the error above"
"$VENV/bin/timelog" --version
ok "timelog works with $PY"
