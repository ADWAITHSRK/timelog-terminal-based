"""Prompt text sent to the LLM (plan Section 8) and the diff-shortening rule."""

from __future__ import annotations

import re

from .models import ChatMessage, CommitInfo, Meeting, TimelogEntry

COMMIT_SYSTEM = """\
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

Files marked [ignored] (lock files, build output, images, secrets) are not in
the diff; count them only lightly. Do not invent work that is not in the diff.
Return ONLY a JSON object with exactly these keys:
{
  "task_title": "short imperative title, max 12 words",
  "details": "2-4 sentences describing what was done and why",
  "category": "feature|bugfix|refactor|test|docs|config|devops|other",
  "subtasks": ["short step", "..."],
  "complexity": "low|medium|high",
  "estimated_hours": number,
  "estimate_reason": "one short sentence"
}"""

COMMIT_USER = """\
Repository: {repo}
Branch: {branch}
Author: {author}
Date: {date}

Commit message:
{message}

Files changed ({n_files}, +{added} / -{deleted}):
{file_list}

Diff:
{diff}"""

BRANCH_SYSTEM = """\
You summarise the work done on a Git branch for a project timesheet.
Use only the entries given; do not invent work.
Return ONLY a JSON object with exactly these keys:
{
  "summary": "3-5 sentences: purpose and result of this branch",
  "completed": ["..."],
  "pending": ["things that look unfinished"],
  "next_steps": ["..."]
}"""

BRANCH_USER = """\
Below are the timesheet entries for all commits on branch "{branch}".
Total estimated time: {total_hours} hours.

{lines}"""

LINES_PER_FILE = 80
_FILE_SPLIT = re.compile(r"(?m)^(?=diff --git )")


def file_list(commit: CommitInfo) -> str:
    rows = []
    for f in commit.file_changes:
        name = f"{f.old_path} -> {f.path}" if f.old_path else f.path
        size = "binary" if f.binary else f"+{f.added} -{f.deleted}"
        rows.append(f"- {name} ({size}){' [ignored]' if f.ignored else ''}")
    if not rows:                                  # older CommitInfo without file_changes
        rows = [f"- {p}" for p in commit.files]
    return "\n".join(rows) or "(none)"


def shorten_diff(diff: str, max_chars: int, lines_per_file: int = LINES_PER_FILE) -> str:
    """Plan 8.4: keep the first N lines of each file; hard-cut as a last resort."""
    if len(diff) <= max_chars:
        return diff
    parts = []
    for block in _FILE_SPLIT.split(diff):
        if not block:
            continue
        lines = block.splitlines()
        if len(lines) > lines_per_file:
            extra = len(lines) - lines_per_file
            lines = lines[:lines_per_file] + [f"... ({extra} more lines in this file)"]
        parts.append("\n".join(lines))
    out = "\n".join(parts)
    if len(out) > max_chars:
        cut = out[:max_chars]
        out = cut[: cut.rfind("\n") + 1 or max_chars] + "\n... (diff truncated; see file list for full size)"
    return out


def build_commit_prompt(commit: CommitInfo, repo: str, branch: str | None,
                        max_diff_chars: int) -> str:
    return COMMIT_USER.format(
        repo=repo, branch=branch or "(detached)", author=commit.author,
        date=f"{commit.date:%Y-%m-%d %H:%M}", message=commit.message or "(empty)",
        n_files=len(commit.files), added=commit.lines_added, deleted=commit.lines_deleted,
        file_list=file_list(commit),
        diff=shorten_diff(commit.diff, max_diff_chars) or "(no textual diff)",
    )


def build_branch_prompt(branch: str, entries: list[TimelogEntry], total: float) -> str:
    lines = "\n".join(
        f"- [{e.date:%Y-%m-%d}] ({e.hours:g} h) {e.task_title}: {e.details}" for e in entries)
    return BRANCH_USER.format(branch=branch, total_hours=f"{total:g}", lines=lines)


# ---------------------------------------------------------------- daily timelog
DAY_SYSTEM = """\
You build the final daily timelog (timesheet) of a software developer from
everything they did on one day: Git commits (each already has an estimated
time), Google Meet meetings, and the Google Chat messages they sent.

Rules:
1. One task per piece of work. Merge commits, chat messages and meetings that are
   about the same work into a single task; list its commit IDs in "commits".
2. Commit tasks: start from the given commit hours. Adjust only when the chat or
   meetings clearly show more or less effort on that work.
3. Meetings: use the scheduled duration. Merge a meeting into a task if it is
   clearly about that task.
4. Chat: messages about work that has no commit (support, reviews, debugging,
   investigation, coordination) become their own tasks with a realistic time.
   Small talk and one-word replies get no time.
5. Stand-up meeting and alert checking are logged separately by the tool. Do NOT
   create tasks for them and do not count stand-up time.
6. Use only the information given; do not invent work. Hours in steps of 0.25.

Return ONLY a JSON object with exactly these keys:
{
  "tasks": [
    {"task": "short imperative title, max 12 words",
     "details": "1-3 sentences on what was done",
     "source": "commit|meeting|chat|mixed|other",
     "hours": number,
     "commits": ["short commit IDs, or empty"]}
  ],
  "summary": "2-4 sentences summarising the day"
}"""

MAX_CHAT_CHARS = 12000


def build_day_prompt(day: str, commits: list[TimelogEntry], meetings: list[Meeting],
                     chat: list[ChatMessage], standup_hours: float,
                     max_chat_chars: int = MAX_CHAT_CHARS) -> str:
    parts = [f"Date: {day}",
             f"(Stand-up and alert checking: {standup_hours:g} h — already logged, skip it.)", ""]

    parts.append(f"## Commits ({len(commits)}, {sum(e.hours for e in commits):g} h estimated)")
    for e in commits:
        parts.append(f"- {e.short_sha} [{e.repo}{'/' + e.branch if e.branch else ''}] "
                     f"{e.date:%H:%M} ({e.hours:g} h, {e.category}) {e.task_title}: {e.details}")
    if not commits:
        parts.append("(none)")

    parts += ["", f"## Meetings ({len(meetings)})"]
    for m in meetings:
        parts.append(f"- {m.start}-{m.end} ({m.minutes} min) {m.title}")
    if not meetings:
        parts.append("(none)")

    parts += ["", f"## Chat messages sent ({len(chat)})"]
    used, shown = 0, 0
    for c in chat:
        line = f"- {c.time} [{c.chat}] {c.text}"
        if used + len(line) > max_chat_chars:
            break
        parts.append(line)
        used, shown = used + len(line) + 1, shown + 1
    if shown < len(chat):
        parts.append(f"... ({len(chat) - shown} more messages not shown)")
    if not chat:
        parts.append("(none)")
    return "\n".join(parts)
