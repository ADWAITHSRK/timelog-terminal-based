"""Read commits and commit lists from Git using the `git` CLI."""

from __future__ import annotations

import fnmatch
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .models import CommitInfo, FileChange

SEP = "\x1f"

# Never sent to the LLM, whatever the config says (plan Section 14).
ALWAYS_IGNORE = [".env", ".env.*", "*.pem", "*.key"]

# Merge commits are diffed against their first parent so that numstat and the
# diff text describe the same change.
_DIFF_OPTS = ["--diff-merges=first-parent", "-M", "--no-color", "--no-ext-diff"]


class GitError(Exception):
    """Any failure talking to Git."""


class NotARepoError(GitError):
    pass


class CommitNotFoundError(GitError):
    pass


def git(args: list[str], cwd: Path) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise GitError("git executable not found on PATH") from None
    if r.returncode != 0:
        raise GitError(r.stderr.strip() or f"git {args[0]} failed (exit {r.returncode})")
    return r.stdout


# ---------------------------------------------------------------- repo info

def repo_root(cwd: Path) -> Path:
    cwd = Path(cwd)
    if not cwd.is_dir():
        raise NotARepoError(f"Not a git repository — use --repo PATH ({cwd} does not exist)")
    try:
        return Path(git(["rev-parse", "--show-toplevel"], cwd).strip())
    except GitError:
        raise NotARepoError("Not a git repository — use --repo PATH") from None


def repo_name(cwd: Path) -> str:
    return repo_root(cwd).name


def current_branch(cwd: Path) -> str | None:
    """Checked-out branch name, or None when HEAD is detached."""
    repo_root(cwd)
    try:
        return git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd).strip() or None
    except GitError:
        return None


def resolve_commit(ref: str, cwd: Path) -> str:
    repo_root(cwd)
    try:
        return git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd).strip()
    except GitError:
        raise CommitNotFoundError(f"Commit '{ref}' not found") from None


# ---------------------------------------------------------- ignore patterns

def effective_ignore(patterns: list[str]) -> list[str]:
    """Configured patterns plus the always-excluded secret files, de-duplicated."""
    out: list[str] = []
    for p in [*patterns, *ALWAYS_IGNORE]:
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out


def is_ignored(path: str, patterns: list[str]) -> bool:
    """Pattern without '/' matches the file name at any depth (`*.lock`, `.env`).
    Pattern with '/' matches the whole path from the repo root; `*` may cross
    directories, so `dist/*` covers everything under dist/."""
    name = path.rsplit("/", 1)[-1]
    for p in patterns:
        target = path if "/" in p else name
        if fnmatch.fnmatchcase(target, p):
            return True
    return False


def _exclude_pathspecs(patterns: list[str]) -> list[str]:
    """Git pathspecs with the same meaning as `is_ignored`."""
    specs = []
    for p in patterns:
        if "/" in p:
            specs.append(f":(top,exclude){p}")          # fnmatch, * crosses '/'
        else:
            specs.append(f":(top,exclude,glob)**/{p}")  # file name at any depth
    return specs


# ------------------------------------------------------------- commit data

def _parse_numstat_z(out: str) -> list[FileChange]:
    """Parse `--numstat -z` output. Renames come as `A\\tD\\t\\0old\\0new\\0`."""
    tokens = out.split("\0")
    changes: list[FileChange] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i].lstrip("\n")
        i += 1
        if not tok:
            continue
        a, d, path = tok.split("\t", 2)
        old = None
        if path == "":                       # rename / copy
            old, path = tokens[i], tokens[i + 1]
            i += 2
        binary = a == "-" and d == "-"
        changes.append(FileChange(
            path=path, old_path=old,
            added=int(a) if a.isdigit() else 0,
            deleted=int(d) if d.isdigit() else 0,
            binary=binary,
        ))
    return changes


def get_commit(ref: str, cwd: Path, ignore: list[str] | None = None) -> CommitInfo:
    sha = resolve_commit(ref, cwd)
    patterns = effective_ignore(ignore or [])

    meta = git(["show", "-s", f"--format=%H{SEP}%h{SEP}%an{SEP}%ae{SEP}%aI{SEP}%P{SEP}%B", sha], cwd)
    full, short, author, email, date, parents, message = meta.split(SEP, 6)

    changes = _parse_numstat_z(
        git(["show", *_DIFF_OPTS, "--numstat", "-z", "--format=", sha], cwd))
    for c in changes:
        c.ignored = is_ignored(c.path, patterns)

    diff = git(["show", *_DIFF_OPTS, "--format=", sha, "--", ":(top)",
                *_exclude_pathspecs(patterns)], cwd)

    return CommitInfo(
        sha=full, short_sha=short, author=author, email=email, date=date,
        message=message.strip(),
        files=[c.path for c in changes],
        file_changes=changes,
        lines_added=sum(c.added for c in changes),
        lines_deleted=sum(c.deleted for c in changes),
        diff=diff.lstrip("\n"),
        is_merge=len(parents.split()) > 1,
    )


# ------------------------------------------------------------ commit lists

def _rev_list(spec: list[str], cwd: Path, skip_merges: bool) -> list[str]:
    args = ["rev-list", "--reverse"]
    if skip_merges:
        args.append("--no-merges")
    return git([*args, *spec, "--"], cwd).split()


def branch_commits(branch: str, base: str, cwd: Path, skip_merges: bool = True) -> list[str]:
    """Commits on `branch` that are not on `base`, oldest first."""
    resolve_commit(branch, cwd)
    resolve_commit(base, cwd)
    return _rev_list([f"{base}..{branch}"], cwd, skip_merges)


def range_commits(spec: str, cwd: Path, skip_merges: bool = True) -> list[str]:
    """Commits in `A..B` (reachable from B, not from A), oldest first."""
    if ".." not in spec or "..." in spec:
        raise GitError(f"Range '{spec}' must look like A..B")
    a, b = spec.split("..", 1)
    resolve_commit(a or "HEAD", cwd)
    resolve_commit(b or "HEAD", cwd)
    return _rev_list([spec], cwd, skip_merges)


def day_commits(day: date, cwd: Path, author: str | None = None,
                skip_merges: bool = True) -> list[str]:
    """Commits on any local branch or remote-tracking ref whose *author date* falls
    on `day` (local time), oldest first. `author` is matched like `git log --author`."""
    repo_root(cwd)
    tz = datetime.now().astimezone().tzinfo
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    # Committer date >= author date, so --since on it never drops a match.
    args = ["log", "--all", "--reverse", f"--since={start.isoformat()}", "--format=%H %aI"]
    if skip_merges:
        args.append("--no-merges")
    if author:
        args.append(f"--author={author}")
    out = []
    for line in git(args, cwd).splitlines():
        sha, _, when = line.partition(" ")
        if sha and start <= datetime.fromisoformat(when) < end and sha not in out:
            out.append(sha)
    return out


def git_email(cwd: Path) -> str:
    """`git config user.email` for this repo, or "" if unset / not a repo."""
    return git_setting("user.email", cwd)


def git_setting(key: str, cwd: Path) -> str:
    """`git config <key>` as seen from `cwd` (repo, else global), or ""."""
    try:
        return git(["config", key], cwd).strip()
    except GitError:
        return ""
