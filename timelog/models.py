"""Data structures shared across timelog (plan Section 7)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["feature", "bugfix", "refactor", "test",
                   "docs", "config", "devops", "other"]
Complexity = Literal["low", "medium", "high"]


class FileChange(BaseModel):
    """One file touched by a commit, with its +/- counts."""
    path: str
    old_path: str | None = None      # set when the file was renamed
    added: int = 0
    deleted: int = 0
    binary: bool = False
    ignored: bool = False            # matched an ignore pattern → left out of `diff`


class CommitInfo(BaseModel):
    sha: str
    short_sha: str
    author: str
    email: str
    date: datetime
    message: str
    files: list[str]
    file_changes: list[FileChange] = []
    lines_added: int
    lines_deleted: int
    diff: str                        # diff with ignored files removed
    is_merge: bool = False


class LLMResult(BaseModel):          # what the LLM must return
    task_title: str = Field(max_length=120)
    details: str
    category: Category
    subtasks: list[str] = []
    complexity: Complexity
    estimated_hours: float = Field(ge=0.25, le=12)
    estimate_reason: str             # one line: why this many hours


class TimelogEntry(BaseModel):       # what we save and export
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


class BranchSummary(BaseModel):      # LLM output for a whole branch
    summary: str
    completed: list[str]
    pending: list[str]
    next_steps: list[str]
