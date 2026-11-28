"""Glue: commit → LLM → store (plan Section 10.3)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

from .config import Config
from .gitlab import GitLab, GitLabError
from .git_reader import (GitError, branch_commits, current_branch, day_commits,
                         get_commit, git_email, range_commits, repo_name,
                         resolve_commit)
from .llm import LLM, LLMError, LLMResponseError, LLMUnavailableError
from .models import (BranchSummary, ChatMessage, CommitInfo, DayLLMResult, DayTask,
                     DayTimelog, LLMResult, Meeting, TimelogEntry)
from .prompts import (BRANCH_SYSTEM, COMMIT_SYSTEM, DAY_SYSTEM, build_branch_prompt,
                      build_commit_prompt, build_day_prompt)
from .store import Store

FALLBACK_HOURS = 0.5

ProgressFn = Callable[[int, int, str], None]      # (done, total, short_sha)


@dataclass
class RunResult:
    label: str                                    # branch name or A..B
    repo: str
    entries: list[TimelogEntry] = field(default_factory=list)
    summary: BranchSummary | None = None
    failed: list[tuple[str, str]] = field(default_factory=list)   # (sha, reason)
    warnings: list[str] = field(default_factory=list)
    llm_calls: int = 0

    @property
    def total(self) -> float:
        return total_hours(self.entries)


def total_hours(entries: list[TimelogEntry]) -> float:
    return round(sum(e.hours for e in entries), 2)


def fallback_result(commit: CommitInfo) -> LLMResult:
    first = (commit.message.splitlines() or [""])[0].strip()
    return LLMResult(
        task_title=(first or f"Commit {commit.short_sha}")[:120],
        details=commit.message or "(no commit message)",
        category="other", subtasks=[], complexity="low",
        estimated_hours=FALLBACK_HOURS,
        estimate_reason="Fallback: the LLM answer was not valid JSON — please review",
    )


def to_entry(commit: CommitInfo, r: LLMResult, repo: str, branch: str | None,
             needs_review: bool = False) -> TimelogEntry:
    return TimelogEntry(
        sha=commit.sha, short_sha=commit.short_sha, repo=repo, branch=branch,
        author=commit.author, date=commit.date, files_changed=len(commit.files),
        lines_added=commit.lines_added, lines_deleted=commit.lines_deleted,
        task_title=r.task_title, details=r.details, category=r.category,
        subtasks=r.subtasks, complexity=r.complexity,
        hours=round(r.estimated_hours, 2), estimate_reason=r.estimate_reason,
        needs_review=needs_review,
    )


STANDUP_TASK = "Stand-up meeting and alert checking"


def is_standup(m: Meeting, pattern: str) -> bool:
    return bool(re.search(pattern, m.title, re.IGNORECASE))


def standup_task(hours: float) -> DayTask:
    return DayTask(task=STANDUP_TASK, source="standup", hours=hours,
                   details="Daily stand-up meeting and checking monitoring alerts (default allowance).")


def fallback_day_tasks(commits: list[TimelogEntry], meetings: list[Meeting],
                       chat: list[ChatMessage]) -> list[DayTask]:
    """Used when the LLM's day answer is unusable: one task per commit / meeting."""
    tasks = [DayTask(task=e.task_title[:160], details=e.details, source="commit",
                     hours=e.hours, commits=[e.short_sha]) for e in commits]
    tasks += [DayTask(task=m.title[:160], details=f"Meeting {m.start}-{m.end}", source="meeting",
                      hours=round(m.minutes / 60 * 4) / 4) for m in meetings]
    if chat:
        tasks.append(DayTask(task="Team communication on chat", source="chat", hours=0.5,
                             details=f"{len(chat)} chat messages — please review"))
    return tasks


def signature(entries: list[TimelogEntry]) -> str:
    text = "\n".join(f"{e.sha}:{e.hours}:{e.task_title}" for e in entries)
    return hashlib.sha256(text.encode()).hexdigest()


class Timelog:
    """One object per CLI run. The LLM client is created only when needed, so
    cached results work even without an API key or network."""

    def __init__(self, cfg: Config, store: Store,
                 llm_factory: Callable[[], LLM] | None = None):
        self.cfg = cfg
        self.store = store
        self._llm_factory = llm_factory or (lambda: LLM(cfg.llm))
        self._llm: LLM | None = None
        self.llm_calls = 0

    @property
    def llm(self) -> LLM:
        if self._llm is None:
            self._llm = self._llm_factory()
        return self._llm

    # ------------------------------------------------------------ one commit
    def commit(self, ref: str, repo_path: Path, *, refresh: bool = False,
               force: bool = False, branch: str | None = None
               ) -> tuple[TimelogEntry, bool]:
        """Return (entry, from_cache). Raises GitError / LLMUnavailableError / ConfigError."""
        sha = resolve_commit(ref, repo_path)
        return self.log_commit(
            sha, lambda: get_commit(sha, repo_path, self.cfg.git.ignore_files),
            repo_name(repo_path), branch or current_branch(repo_path),
            refresh=refresh, force=force)

    def log_commit(self, sha: str, load: Callable[[], CommitInfo], repo: str,
                   branch: str | None, *, refresh: bool = False, force: bool = False
                   ) -> tuple[TimelogEntry, bool]:
        """Saved entry for `sha`, or ask the LLM. `load()` reads the commit (message,
        files, diff) and is only called when the LLM is needed."""
        saved = self.store.get(sha)
        if saved and (not refresh or (saved.edited and not force)):
            if saved.branch is None and branch:
                saved = self.store.update(sha, mark_edited=False, branch=branch)
            return saved, True

        c = load()
        prompt = build_commit_prompt(c, repo, branch, self.cfg.llm.max_diff_chars)
        self.llm_calls += 1
        try:
            result, review = self.llm.ask_json(COMMIT_SYSTEM, prompt, LLMResult), False
        except LLMResponseError:
            result, review = fallback_result(c), True
        entry = to_entry(c, result, repo, branch, needs_review=review)
        self.store.save(entry, force=True)          # edited rows reach here only with force
        return entry, False

    # ------------------------------------------------------------ many commits
    def run(self, label: str, shas: list[str], repo_path: Path, *, branch: str | None,
            refresh: bool = False, force: bool = False, with_summary: bool = True,
            progress: ProgressFn | None = None) -> RunResult:
        res = RunResult(label=label, repo=repo_name(repo_path))
        calls_before = self.llm_calls
        for i, sha in enumerate(shas):
            try:
                entry, _ = self.commit(sha, repo_path, refresh=refresh, force=force,
                                       branch=branch)
                res.entries.append(entry)
            except LLMUnavailableError as e:
                # The server is down: don't wait out retries for every remaining commit.
                res.failed += [(s, str(e)) for s in shas[i:]]
                res.warnings.append(f"LLM unavailable — skipped {len(shas) - i} commit(s)")
                break
            except GitError as e:
                res.failed.append((sha, str(e)))
            if progress:
                progress(i + 1, len(shas), sha[:7])

        if with_summary and res.entries and not res.failed:
            res.summary = self.summary(label, res.entries, refresh=refresh, warnings=res.warnings)
        elif with_summary and res.entries:
            res.warnings.append("Branch summary skipped because some commits failed")
        res.llm_calls = self.llm_calls - calls_before
        return res

    def summary(self, label: str, entries: list[TimelogEntry], *, refresh: bool = False,
                warnings: list[str] | None = None) -> BranchSummary | None:
        repo, sig = entries[0].repo, signature(entries)
        if not refresh and (cached := self.store.get_summary(repo, label, sig)):
            return cached
        self.llm_calls += 1
        try:
            s = self.llm.ask_json(BRANCH_SYSTEM,
                                  build_branch_prompt(label, entries, total_hours(entries)),
                                  BranchSummary)
        except LLMError as e:
            if warnings is not None:
                warnings.append(f"Branch summary unavailable: {e}")
            return None
        self.store.save_summary(repo, label, sig, s)
        return s

    def branch(self, name: str, base: str, repo_path: Path, **kw) -> RunResult:
        shas = branch_commits(name, base, repo_path, self.cfg.git.skip_merges)
        return self.run(name, shas, repo_path, branch=name, **kw)

    def range(self, spec: str, repo_path: Path, **kw) -> RunResult:
        shas = range_commits(spec, repo_path, self.cfg.git.skip_merges)
        return self.run(spec, shas, repo_path, branch=None, **kw)

    # ------------------------------------------------------------ read-only
    def saved_branch(self, name: str, base: str, repo_path: Path) -> tuple[RunResult, list[str]]:
        """Saved entries for a branch, no LLM calls. Returns (result, unlogged shas)."""
        shas = branch_commits(name, base, repo_path, self.cfg.git.skip_merges)
        res = RunResult(label=name, repo=repo_name(repo_path))
        missing = []
        for sha in shas:
            e = self.store.get(sha)
            if e:
                res.entries.append(e)
            else:
                missing.append(sha)
        if res.entries:
            res.summary = (self.store.get_summary(res.repo, name, signature(res.entries))
                           or self.store.latest_summary(res.repo, name))
        return res, missing

    # ------------------------------------------------------------ one day
    def day_entries(self, day: date, repo_paths: list[Path], author: str | None, *,
                    gitlab: GitLab | None = None, extra_emails: list[str] = (),
                    extra_names: list[str] = (),
                    refresh: bool = False, force: bool = False,
                    progress: ProgressFn | None = None) -> RunResult:
        """Timesheet entries (cached or new) for every commit you made on `day`:
        from GitLab (all projects) and/or local clones. Local `author` None → each
        repo's own `git config user.email`. A commit found in both is logged once."""
        jobs: list[tuple[str, Callable[[], tuple[TimelogEntry, bool]]]] = []
        res = RunResult(label=f"{day}", repo=", ".join(str(p) for p in repo_paths) or "gitlab")

        if gitlab is not None:          # GitLabError here propagates: a timelog silently
            me = gitlab.me([author or "", *extra_emails], extra_names)  # missing commits is worse
            for gc in gitlab.day_commits(day, me, self.cfg.git.skip_merges):
                def job(gc=gc):
                    return self.log_commit(
                        gc.sha, lambda: gitlab.commit_info(gc, self.cfg.git.ignore_files),
                        gc.repo, None if self.store.get(gc.sha) else gitlab.branch_of(gc),
                        refresh=refresh, force=force)
                jobs.append((gc.sha, job))

        found: list[tuple[str, Path]] = []
        for path in repo_paths:
            who = author or git_email(path)
            if not who:
                res.warnings.append(f"{path}: no commit author — set day.git_author or "
                                    "git config user.email; repo skipped")
                continue
            try:
                found += [(sha, path) for sha in
                          day_commits(day, path, who, self.cfg.git.skip_merges)]
            except GitError as e:
                res.warnings.append(f"{path}: {e}")
        for sha, path in found:
            jobs.append((sha, lambda sha=sha, path=path:
                         self.commit(sha, path, refresh=refresh, force=force)))

        seen: set[str] = set()
        jobs = [(s, j) for s, j in jobs if not (s in seen or seen.add(s))]
        for i, (sha, job) in enumerate(jobs):
            try:
                entry, _ = job()
                res.entries.append(entry)
            except (GitError, GitLabError) as e:
                res.failed.append((sha, str(e)))
            if progress:
                progress(i + 1, len(jobs), sha[:7])
        res.entries.sort(key=lambda e: e.date)
        return res

    def day(self, day: date, email: str, commits: list[TimelogEntry],
            meetings: list[Meeting], chat: list[ChatMessage],
            warnings: list[str] | None = None) -> DayTimelog:
        """Combine commits + meetings + chat into the final timelog for `day`."""
        dc = self.cfg.day
        standups = [m for m in meetings if is_standup(m, dc.standup_pattern)]
        others = [m for m in meetings if not is_standup(m, dc.standup_pattern)]
        out = DayTimelog(day=day.isoformat(), email=email, commits=commits, meetings=meetings,
                         chat_count=len(chat), warnings=list(warnings or []),
                         active=bool(commits or meetings or chat))
        if not out.active:
            return out
        if dc.standup_hours > 0:
            su = standup_task(dc.standup_hours)
            if standups:
                su.details += " Includes: " + "; ".join(f"{m.title} {m.start}-{m.end}"
                                                       for m in standups) + "."
            out.tasks.append(su)
        if not (commits or others or chat):          # only the stand-up happened
            out.summary = "Stand-up and alert checking only."
            return out

        prompt = build_day_prompt(out.day, commits, others, chat, dc.standup_hours)
        self.llm_calls += 1
        try:
            r = self.llm.ask_json(DAY_SYSTEM, prompt, DayLLMResult)
            tasks, out.summary = r.tasks, r.summary
        except LLMResponseError as e:
            tasks, out.needs_review = fallback_day_tasks(commits, others, chat), True
            out.warnings.append(f"Day timelog built without the LLM ({e}) — please review")

        def resolve(ref: str) -> str | None:
            ref = ref.strip().lower()
            hits = [e.short_sha for e in commits if len(ref) >= 4 and e.sha.startswith(ref)]
            return hits[0] if len(hits) == 1 else None

        covered: set[str] = set()
        for t in tasks:
            if t.source == "standup" or t.task.strip().lower() == STANDUP_TASK.lower():
                continue                             # the LLM was told not to; drop duplicates
            t.commits = list(dict.fromkeys(r for c in t.commits if (r := resolve(c))))
            covered.update(t.commits)
            out.tasks.append(t)
        missing = [e.short_sha for e in commits if e.short_sha not in covered]
        if missing:
            out.warnings.append(f"Commits not linked to any task: {', '.join(missing)}")
        return out
