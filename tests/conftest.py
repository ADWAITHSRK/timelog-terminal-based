"""Shared fixtures: a temporary Git repo with a 5-commit feature branch."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest


@dataclass
class Repo:
    path: Path
    _clock: int = 1_763_460_000          # 2025-11-18, fixed for reproducible order
    shas: dict[str, str] = field(default_factory=dict)

    def git(self, *args: str) -> str:
        self._clock += 600
        env = {**os.environ,
               "GIT_AUTHOR_NAME": "Ravi Kumar", "GIT_AUTHOR_EMAIL": "ravi@example.com",
               "GIT_COMMITTER_NAME": "Ravi Kumar", "GIT_COMMITTER_EMAIL": "ravi@example.com",
               "GIT_AUTHOR_DATE": f"{self._clock} +0530",
               "GIT_COMMITTER_DATE": f"{self._clock} +0530",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        r = subprocess.run(["git", *args], cwd=self.path, env=env,
                           capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def write(self, rel: str, content: str | bytes) -> None:
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")

    def commit(self, label: str, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        self.shas[label] = self.git("rev-parse", "HEAD")
        return self.shas[label]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """
    main:     init ─────────────── main_only
                 \\                      \\
    feature:      c1 ─ c2 ─ c3 ─ c4 ─ c5 ─ merge
    """
    r = Repo(tmp_path / "demo-repo")
    r.path.mkdir()
    r.git("init", "-q", "-b", "main")

    r.write("README.md", "# Demo\n")
    utils = "".join(f"def f{i}(x):\n    return x + {i}\n\n\n" for i in range(8))
    r.write("utils.py", utils)
    r.commit("init", "Initial commit")

    r.git("checkout", "-q", "-b", "feature")
    r.write("app.py", "from utils import add\n\n\ndef login(user, pw):\n    return user == 'admin'\n")
    r.commit("c1", "Add login function")

    r.write("tests/test_app.py", "from app import login\n\n\ndef test_login():\n    assert login('admin', 'x')\n")
    r.write("poetry.lock", "".join(f"pkg{i} = 1.0\n" for i in range(50)))
    r.commit("c2", "Add login tests\n\nAlso pin dependencies.")

    r.git("mv", "utils.py", "helpers.py")
    r.write("helpers.py", utils + "def sub(a, b):\n    return a - b\n")
    r.write("app.py", "from helpers import add\n\n\ndef login(user, pw):\n    return user == 'admin'\n")
    r.commit("c3", "Rename utils to helpers")

    r.write(".env", "SECRET_TOKEN=do-not-send\n")
    r.write("config/server.key", "-----BEGIN KEY-----\n")
    r.write("static/logo.png", bytes(range(256)))
    r.write("dist/bundle.js", "var x=1;\n" * 10)
    r.write("config/settings.py", "DEBUG = False\n")
    r.commit("c4", "Add settings and assets")

    r.write("app.py", "from helpers import add\n\n\ndef login(user, pw):\n    return user == 'admin' and pw == 'secret'\n")
    r.commit("c5", "Fix login password check")

    r.git("checkout", "-q", "main")
    r.write("main_only.txt", "hotfix on main\n")
    r.commit("main_only", "Hotfix on main")

    r.git("checkout", "-q", "feature")
    r.git("merge", "-q", "--no-ff", "-m", "Merge main into feature", "main")
    r.shas["merge"] = r.git("rev-parse", "HEAD")
    return r


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Never read the developer's real config file during tests."""
    path = tmp_path / "cfg" / "config.toml"
    monkeypatch.setenv("TIMELOG_CONFIG", str(path))
    monkeypatch.delenv("TIMELOG_API_KEY", raising=False)
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    return path


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Never touch the developer's real timelog database during tests."""
    path = tmp_path / "data" / "timelog.db"
    monkeypatch.setenv("TIMELOG_DB", str(path))
    return path


# ------------------------------------------------------------------ fake LLM
class _Msg:
    def __init__(self, content): self.message = type("M", (), {"content": content})()


class FakeClient:
    """Stands in for `openai.OpenAI`. `responder(messages) -> str | Exception`."""

    def __init__(self):
        self.calls: list[list[dict]] = []
        self.responder = default_responder
        self.chat = type("Chat", (), {})()
        self.chat.completions = type("Completions", (), {})()
        self.chat.completions.create = self._create
        self.model_ids = ["qwen2.5-coder-14b-instruct", "other-model"]
        self.models = type("Models", (), {})()
        self.models.list = lambda: [type("M", (), {"id": i})() for i in self.model_ids]

    def _create(self, model, messages, temperature):
        self.calls.append(list(messages))
        out = self.responder(messages)
        if isinstance(out, BaseException):
            raise out
        return type("R", (), {"choices": [_Msg(out)]})()


def default_responder(messages) -> str:
    import json
    import re
    system, user = messages[0]["content"], messages[-1]["content"]
    if "summarise the work done on a Git branch" in system:
        return json.dumps({"summary": "Adds login.", "completed": ["login"],
                           "pending": ["rate limiting"], "next_steps": ["add refresh token"]})
    m = re.search(r"Commit message:\n(.*?)\n", user)
    title = m.group(1) if m else "Work"
    return "```json\n" + json.dumps({
        "task_title": title, "details": f"Did: {title}.", "category": "feature",
        "subtasks": ["write code"], "complexity": "low", "estimated_hours": 1.25,
        "estimate_reason": "small change"}) + "\n```"


@pytest.fixture
def fake_client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def fake_llm(fake_client, monkeypatch):
    """Patch the CLI so every command talks to the fake client."""
    from timelog import cli
    from timelog.llm import LLM
    monkeypatch.setattr(cli, "make_llm",
                        lambda cfg: LLM(cfg.llm, client=fake_client, sleep=lambda s: None))
    return fake_client
