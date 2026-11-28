"""Find every commit you made on a day across all GitLab projects (REST API v4).

How: your push events show which projects you pushed to around that day; each of
those projects is then asked for its commits (all branches), and the ones you
authored on that day are kept. Diffs come from the API too, so nothing needs to be
cloned. Needs a personal access token with the `read_api` scope.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

from .config import GitLabConfig
from .git_reader import effective_ignore, is_ignored
from .models import CommitInfo, FileChange

PUSH_WINDOW_DAYS = 14          # commits authored on the day may be pushed up to this much later
PER_PAGE = 100
MAX_PAGES = 50


class GitLabError(Exception):
    """GitLab unreachable, token missing/rejected, or an unexpected answer."""


def norm_name(name: str) -> str:
    """'Adwaith krishna', 'adwaith.krishna' and 'adwaithkrishna' all → 'adwaithkrishna'."""
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


@dataclass
class Me:
    username: str
    name: str
    emails: set[str]
    names: set[str] = field(default_factory=set)       # normalised, see norm_name

    def is_author(self, name: str, email: str) -> bool:
        return (email or "").strip().lower() in self.emails or norm_name(name) in self.names


@dataclass
class GitLabCommit:
    sha: str
    project_id: int
    repo: str                  # project path, e.g. "price-scraper"
    raw: dict                  # the commit as the list endpoint returned it

    @property
    def authored(self) -> datetime:
        return datetime.fromisoformat(self.raw["authored_date"].replace("Z", "+00:00"))


# (url, headers) -> (response headers, body bytes); swapped out in tests
Transport = Callable[[str, dict[str, str]], tuple[dict[str, str], bytes]]


def _urllib_transport(timeout: float) -> Transport:
    def send(url: str, headers: dict[str, str]) -> tuple[dict[str, str], bytes]:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:     # noqa: S310 (configured URL)
            return {k.lower(): v for k, v in r.headers.items()}, r.read()
    return send


class GitLab:
    def __init__(self, cfg: GitLabConfig, transport: Transport | None = None):
        self.cfg = cfg
        self.base = cfg.url.rstrip("/") + "/api/v4"
        self._token = cfg.get_token()
        self._send = transport or _urllib_transport(cfg.timeout_sec)
        self._projects: dict[int, str] = {}

    # ------------------------------------------------------------ transport
    def _get(self, path: str, params: dict[str, Any] | None = None) -> tuple[Any, dict[str, str]]:
        url = f"{self.base}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        try:
            headers, body = self._send(url, {"PRIVATE-TOKEN": self._token,
                                             "Accept": "application/json"})
        except urllib.error.HTTPError as e:
            if e.code == 401:
                hint = (" — it is a feed token (glft-), which only works for RSS. Create a "
                        "personal access token (glpat-) with the read_api scope at "
                        f"{self.cfg.url.rstrip('/')}/-/user_settings/personal_access_tokens"
                        if self._token.startswith("glft-") else
                        f" — is gitlab.url your company's GitLab? Otherwise check gitlab.token"
                        f" / {self.cfg.token_env}")
                raise GitLabError(f"GitLab at {self.cfg.url} rejected the token (401){hint}") from None
            if e.code == 403:
                raise GitLabError(f"GitLab: no permission for {path} (403) — the token "
                                  "needs the read_api scope") from None
            raise GitLabError(f"GitLab {path}: HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise GitLabError(f"GitLab at {self.cfg.url} not reachable: {e}") from None
        try:
            return json.loads(body or b"null"), headers
        except ValueError:
            raise GitLabError(f"GitLab {path}: answer is not JSON — is gitlab.url right?") from None

    def _pages(self, path: str, params: dict[str, Any] | None = None) -> list[Any]:
        out, page = [], 1
        for _ in range(MAX_PAGES):
            data, headers = self._get(path, {**(params or {}), "per_page": PER_PAGE, "page": page})
            out += data or []
            nxt = headers.get("x-next-page", "")
            if not nxt:
                return out
            page = int(nxt)
        return out

    # ------------------------------------------------------------ who am I
    def me(self, extra_emails: list[str] = (), extra_names: list[str] = ()) -> Me:
        u, _ = self._get("/user")
        emails = {e for e in (u.get("email"), u.get("commit_email"), u.get("public_email"))
                  if e}
        try:
            emails |= {e["email"] for e in self._pages("/user/emails") if e.get("email")}
        except GitLabError:
            pass                                    # older GitLab / narrower token: optional
        emails |= {e for e in extra_emails if e}
        names = {norm_name(n) for n in (u.get("name"), u.get("username"), *extra_names)}
        return Me(username=u.get("username", ""), name=u.get("name", ""),
                  emails={e.strip().lower() for e in emails}, names=names - {""})

    def token_info(self) -> dict | None:
        """Name, scopes and expiry of the token in use (None if GitLab can't say)."""
        try:
            info, _ = self._get("/personal_access_tokens/self")
            return info if isinstance(info, dict) else None
        except GitLabError:
            return None

    def project_path(self, pid: int) -> str:
        if pid not in self._projects:
            p, _ = self._get(f"/projects/{pid}")
            self._projects[pid] = p.get("path") or p.get("name") or str(pid)
        return self._projects[pid]

    # ------------------------------------------------------------ the day
    def pushed_projects(self, day: date) -> list[int]:
        """Projects you pushed to between `day` and PUSH_WINDOW_DAYS later."""
        before = min(day + timedelta(days=PUSH_WINDOW_DAYS + 1), date.today() + timedelta(days=1))
        events = self._pages("/events", {"action": "pushed",
                                         "after": (day - timedelta(days=1)).isoformat(),
                                         "before": before.isoformat()})
        return list(dict.fromkeys(e["project_id"] for e in events if e.get("project_id")))

    def day_commits(self, day: date, me: Me, skip_merges: bool = True) -> list[GitLabCommit]:
        """Every commit `me` authored on `day` (local time), any project, any branch."""
        tz = datetime.now().astimezone().tzinfo
        start = datetime.combine(day, time.min, tzinfo=tz)
        end = start + timedelta(days=1)
        out: dict[str, GitLabCommit] = {}
        for pid in self.pushed_projects(day):
            # `since` filters on committer date, which is never before the author date.
            rows = self._pages(f"/projects/{pid}/repository/commits", {
                "all": "true", "since": _utc(start),
                "until": _utc(end + timedelta(days=PUSH_WINDOW_DAYS))})
            for r in rows:
                if r["id"] in out or not me.is_author(r.get("author_name", ""),
                                                      r.get("author_email", "")):
                    continue
                if skip_merges and len(r.get("parent_ids") or []) > 1:
                    continue
                c = GitLabCommit(sha=r["id"], project_id=pid, repo=self.project_path(pid), raw=r)
                if start <= c.authored < end:
                    out[c.sha] = c
        return sorted(out.values(), key=lambda c: c.authored)

    def branch_of(self, c: GitLabCommit) -> str | None:
        try:
            refs = self._pages(f"/projects/{c.project_id}/repository/commits/{c.sha}/refs",
                               {"type": "branch"})
        except GitLabError:
            return None
        return refs[0]["name"] if refs else None

    def commit_info(self, c: GitLabCommit, ignore: list[str]) -> CommitInfo:
        """Same shape as git_reader.get_commit, built from the API."""
        patterns = effective_ignore(ignore)
        diffs = self._pages(f"/projects/{c.project_id}/repository/commits/{c.sha}/diff")
        changes, text = [], []
        for d in diffs:
            path, old = d.get("new_path") or d.get("old_path"), d.get("old_path")
            body = d.get("diff") or ""
            added = sum(1 for ln in body.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
            deleted = sum(1 for ln in body.splitlines() if ln.startswith("-") and not ln.startswith("---"))
            fc = FileChange(path=path, old_path=old if d.get("renamed_file") else None,
                            added=added, deleted=deleted,
                            binary=not body and not d.get("too_large") and not d.get("collapsed"),
                            ignored=is_ignored(path, patterns))
            changes.append(fc)
            if not fc.ignored and body:
                text.append(f"diff --git a/{old or path} b/{path}\n--- a/{old or path}\n"
                            f"+++ b/{path}\n{body.rstrip()}\n")
        r = c.raw
        return CommitInfo(
            sha=c.sha, short_sha=r.get("short_id") or c.sha[:8],
            author=r.get("author_name", ""), email=r.get("author_email", ""),
            date=c.authored, message=(r.get("message") or r.get("title") or "").strip(),
            files=[f.path for f in changes], file_changes=changes,
            lines_added=sum(f.added for f in changes),
            lines_deleted=sum(f.deleted for f in changes),
            diff="".join(text), is_merge=len(r.get("parent_ids") or []) > 1)


def _utc(t: datetime) -> str:
    """The timestamp format GitLab documents: YYYY-MM-DDTHH:MM:SSZ."""
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
