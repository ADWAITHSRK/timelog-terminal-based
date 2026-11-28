"""Install / remove the git post-commit hook (plan Section 10.4)."""

from __future__ import annotations

import os
import shlex
import stat
import sys
from pathlib import Path

from .git_reader import git, repo_root

BEGIN = "# >>> timelog >>>"
END = "# <<< timelog <<<"
SHEBANG = "#!/bin/sh"


def hooks_dir(repo: Path) -> Path:
    """Respects core.hooksPath and worktrees."""
    root = repo_root(repo)
    p = Path(git(["rev-parse", "--git-path", "hooks"], root).strip())
    return p if p.is_absolute() else root / p


def hook_path(repo: Path) -> Path:
    return hooks_dir(repo) / "post-commit"


def hook_block(python: str | None = None) -> str:
    """Runs in the background so `git commit` is never slowed down. Prefers the
    Python that installed the hook (works even when the venv is not active)."""
    py = shlex.quote(Path(python or sys.executable).as_posix())
    return f"""{BEGIN}
# Logs each new commit with timelog. Remove with: timelog hook uninstall
TIMELOG_SHA=$(git rev-parse HEAD 2>/dev/null)
TIMELOG_REPO=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -x {py} ]; then
  ( {py} -m timelog commit "$TIMELOG_SHA" -C "$TIMELOG_REPO" --quiet --queue-on-fail >/dev/null 2>&1 & )
elif command -v timelog >/dev/null 2>&1; then
  ( timelog commit "$TIMELOG_SHA" -C "$TIMELOG_REPO" --quiet --queue-on-fail >/dev/null 2>&1 & )
fi
{END}
"""


def _strip_block(text: str) -> str:
    if BEGIN not in text:
        return text
    head, rest = text.split(BEGIN, 1)
    tail = rest.split(END, 1)[1] if END in rest else ""
    return head + tail.lstrip("\n")


def is_installed(repo: Path) -> bool:
    p = hook_path(repo)
    return p.exists() and BEGIN in p.read_text(encoding="utf-8", errors="replace")


def install(repo: Path, python: str | None = None) -> Path:
    """Add (or refresh) the timelog block; keeps any existing hook content."""
    p = hook_path(repo)
    p.parent.mkdir(parents=True, exist_ok=True)
    block = hook_block(python)
    if p.exists():
        text = _strip_block(p.read_text(encoding="utf-8", errors="replace"))
        lines = text.splitlines(keepends=True)
        if lines and lines[0].startswith("#!"):
            # right after the shebang, so an `exit` later in the hook can't skip it
            text = lines[0] + block + "".join(lines[1:])
        else:
            text = f"{SHEBANG}\n{block}{text}"
    else:
        text = f"{SHEBANG}\n{block}exit 0\n"
    p.write_text(text, encoding="utf-8", newline="\n")
    if os.name != "nt":
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


def uninstall(repo: Path) -> bool:
    """Remove the timelog block. Deletes the file if nothing else is left."""
    p = hook_path(repo)
    if not p.exists():
        return False
    text = p.read_text(encoding="utf-8", errors="replace")
    if BEGIN not in text:
        return False
    rest = _strip_block(text)
    meaningful = [ln for ln in rest.splitlines()
                  if ln.strip() and not ln.startswith("#!") and ln.strip() != "exit 0"]
    if meaningful:
        p.write_text(rest, encoding="utf-8", newline="\n")
    else:
        p.unlink()
    return True
