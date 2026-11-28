"""SQLite storage for timelog entries, branch summaries and the offline queue."""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from .models import BranchSummary, TimelogEntry

DB_ENV = "TIMELOG_DB"                  # optional override for the database path

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    sha        TEXT PRIMARY KEY,
    repo       TEXT,
    branch     TEXT,
    author     TEXT,
    date       TEXT,
    hours      REAL,
    data_json  TEXT,
    edited     INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS entries_branch ON entries(repo, branch);
CREATE INDEX IF NOT EXISTS entries_author_date ON entries(author, date);
CREATE TABLE IF NOT EXISTS pending (
    sha TEXT, repo_path TEXT, queued_at TEXT, PRIMARY KEY (sha, repo_path)
);
CREATE TABLE IF NOT EXISTS summaries (
    repo TEXT, label TEXT, signature TEXT, data_json TEXT, updated_at TEXT,
    PRIMARY KEY (repo, label)
);
"""


def data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "timelog"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "timelog"


def default_db_path() -> Path:
    override = os.environ.get(DB_ENV)
    return Path(override).expanduser() if override else data_dir() / "timelog.db"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or default_db_path())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=30)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------------------------------------------------------- entries
    @staticmethod
    def _entry(row) -> TimelogEntry:
        e = TimelogEntry.model_validate_json(row[0])
        e.edited = bool(row[1])
        return e

    def get(self, sha: str) -> TimelogEntry | None:
        row = self.db.execute("SELECT data_json, edited FROM entries WHERE sha = ?",
                              (sha,)).fetchone()
        return self._entry(row) if row else None

    def find(self, prefix: str) -> list[TimelogEntry]:
        """Entries whose SHA starts with `prefix` (for `edit` outside a repo)."""
        rows = self.db.execute("SELECT data_json, edited FROM entries WHERE sha LIKE ?",
                               (prefix.lower() + "%",)).fetchall()
        return [self._entry(r) for r in rows]

    def save(self, entry: TimelogEntry, force: bool = False) -> bool:
        """Insert or replace. A hand-edited row is kept unless `force`. Returns True if written."""
        if not force:
            row = self.db.execute("SELECT edited FROM entries WHERE sha = ?",
                                  (entry.sha,)).fetchone()
            if row and row[0]:
                return False
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO entries "
                "(sha, repo, branch, author, date, hours, data_json, edited, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (entry.sha, entry.repo, entry.branch, entry.author, entry.date.isoformat(),
                 entry.hours, entry.model_dump_json(), int(entry.edited), _now()))
        return True

    def update(self, sha: str, *, mark_edited: bool = True, **changes) -> TimelogEntry:
        entry = self.get(sha)
        if entry is None:
            raise KeyError(sha)
        data = entry.model_dump()
        data.update({k: v for k, v in changes.items() if v is not None})
        if mark_edited:
            data["edited"] = True
            data["needs_review"] = False
        new = TimelogEntry.model_validate(data)
        with self.db:
            self.db.execute(
                "UPDATE entries SET branch = ?, hours = ?, data_json = ?, edited = ? WHERE sha = ?",
                (new.branch, new.hours, new.model_dump_json(), int(new.edited), sha))
        return new

    def list_by_branch(self, repo: str, branch: str) -> list[TimelogEntry]:
        rows = self.db.execute(
            "SELECT data_json, edited FROM entries WHERE repo = ? AND branch = ? ORDER BY date",
            (repo, branch)).fetchall()
        return [self._entry(r) for r in rows]

    def list_by_author_dates(self, author: str | None = None, since: date | None = None,
                             until: date | None = None, repo: str | None = None
                             ) -> list[TimelogEntry]:
        """Filter by author (case-insensitive substring) and inclusive date range."""
        rows = self.db.execute(
            "SELECT data_json, edited FROM entries ORDER BY date, rowid").fetchall()
        out = []
        for r in rows:
            e = self._entry(r)
            d = e.date.date()
            if author and author.lower() not in e.author.lower():
                continue
            if since and d < since or until and d > until:
                continue
            if repo and e.repo != repo:
                continue
            out.append(e)
        return sorted(out, key=lambda e: e.date)

    # ---------------------------------------------------------- summaries
    def get_summary(self, repo: str, label: str, signature: str) -> BranchSummary | None:
        row = self.db.execute(
            "SELECT data_json FROM summaries WHERE repo = ? AND label = ? AND signature = ?",
            (repo, label, signature)).fetchone()
        return BranchSummary.model_validate_json(row[0]) if row else None

    def latest_summary(self, repo: str, label: str) -> BranchSummary | None:
        row = self.db.execute("SELECT data_json FROM summaries WHERE repo = ? AND label = ?",
                              (repo, label)).fetchone()
        return BranchSummary.model_validate_json(row[0]) if row else None

    def save_summary(self, repo: str, label: str, signature: str, s: BranchSummary) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO summaries VALUES (?, ?, ?, ?, ?)",
                            (repo, label, signature, s.model_dump_json(), _now()))

    # ---------------------------------------------------------- offline queue
    def queue(self, sha: str, repo_path: Path) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO pending VALUES (?, ?, ?)",
                            (sha, str(Path(repo_path).resolve()), _now()))

    def pending(self) -> list[tuple[str, Path]]:
        rows = self.db.execute("SELECT sha, repo_path FROM pending ORDER BY queued_at").fetchall()
        return [(sha, Path(p)) for sha, p in rows]

    def dequeue(self, sha: str, repo_path: Path) -> None:
        with self.db:
            self.db.execute("DELETE FROM pending WHERE sha = ? AND repo_path = ?",
                            (sha, str(Path(repo_path).resolve())))

