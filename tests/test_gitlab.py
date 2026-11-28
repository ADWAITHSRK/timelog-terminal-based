"""GitLab source for `timelog day`, against a fake GitLab API."""

import io
import json
import urllib.error
import urllib.parse
from datetime import date, datetime, time, timedelta

import pytest
from typer.testing import CliRunner

from timelog.cli import app
from timelog.config import GitLabConfig
from timelog.gitlab import GitLab, GitLabError

from .conftest import default_responder

runner = CliRunner()
DAY = date(2026, 11, 20)


def at(d: date, hh: int) -> str:
    return datetime.combine(d, time(hh, 0)).astimezone().isoformat()


def commit(sha, email, when, name="Adwaith", parents=1, msg="Fix scraper retry"):
    return {"id": sha, "short_id": sha[:8], "title": msg, "message": msg + "\n",
            "author_name": name, "author_email": email, "authored_date": when,
            "parent_ids": ["p"] * parents}


MINE_GMAIL = commit("a" * 40, "me@gmail.com", at(DAY, 11))
MINE_WORK = commit("b" * 40, "Me@Work.com", at(DAY, 16), msg="Add alerts dashboard")
API = {
    "/user": {"username": "me", "name": "Adwaith Krishna", "email": "me@work.com"},
    "/events": [[{"project_id": 11}, {"project_id": 12}], [{"project_id": 11}]],  # 2 pages
    "/projects/11": {"path": "price-scraper"},
    "/projects/12": {"path": "infra"},
    "/projects/11/repository/commits": [[
        MINE_GMAIL,
        commit("c" * 40, "mate@work.com", at(DAY, 12), name="Teammate"),
        commit("d" * 40, "me@gmail.com", at(DAY - timedelta(days=1), 12)),   # other day
        commit("e" * 40, "me@gmail.com", at(DAY, 13), parents=2),             # merge
    ]],
    "/projects/12/repository/commits": [[MINE_WORK]],
    f"/projects/11/repository/commits/{'a' * 40}/diff": [[
        {"old_path": "scraper.py", "new_path": "scraper.py",
         "diff": "@@ -1,2 +1,3 @@\n-retries = 1\n+retries = 3\n+backoff = 2\n keep\n"},
        {"old_path": ".env", "new_path": ".env", "diff": "@@ -0,0 +1 @@\n+TOKEN=do-not-send\n"},
    ]],
    f"/projects/12/repository/commits/{'b' * 40}/diff": [[
        {"old_path": "dash.py", "new_path": "dash.py", "new_file": True,
         "diff": "@@ -0,0 +1 @@\n+alerts = []\n"}]],
    f"/projects/11/repository/commits/{'a' * 40}/refs": [[{"type": "branch", "name": "retry-fix"}]],
    f"/projects/12/repository/commits/{'b' * 40}/refs": [[{"type": "branch", "name": "main"}]],
}


class FakeGitLab:
    def __init__(self, api=API, status=None):
        self.api, self.status, self.urls = api, status, []

    def __call__(self, url, headers):
        assert headers["PRIVATE-TOKEN"] == "tok"
        self.urls.append(url)
        u = urllib.parse.urlparse(url)
        path, q = u.path.removeprefix("/api/v4"), urllib.parse.parse_qs(u.query)
        if self.status:
            raise urllib.error.HTTPError(url, self.status, "x", {}, io.BytesIO())
        if path not in self.api:
            raise urllib.error.HTTPError(url, 404, "nf", {}, io.BytesIO())
        data = self.api[path]
        if isinstance(data, list):                       # list of pages
            page = int(q.get("page", ["1"])[0])
            nxt = str(page + 1) if page < len(data) else ""
            return {"x-next-page": nxt}, json.dumps(data[page - 1]).encode()
        return {}, json.dumps(data).encode()


@pytest.fixture
def gl(monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "tok")
    fake = FakeGitLab()
    return GitLab(GitLabConfig(url="https://gitlab.example.com/"), transport=fake), fake


def test_day_commits_all_projects(gl):
    g, fake = gl
    me = g.me(["me@gmail.com"])
    assert me.emails == {"me@work.com", "me@gmail.com"}          # /user/emails 404 is fine
    found = g.day_commits(DAY, me)
    assert [(c.repo, c.sha[0]) for c in found] == [("price-scraper", "a"), ("infra", "b")]
    assert sum("/events" in u for u in fake.urls) == 2                 # followed x-next-page
    assert all(u.startswith("https://gitlab.example.com/api/v4/") for u in fake.urls)


def test_commit_info_from_api(gl):
    g, _ = gl
    c = g.commit_info(g.day_commits(DAY, g.me(["me@gmail.com"]))[0], ["*.lock"])
    assert c.files == ["scraper.py", ".env"] and c.lines_added == 3 and c.lines_deleted == 1
    assert "+retries = 3" in c.diff and "do-not-send" not in c.diff
    assert [f.ignored for f in c.file_changes] == [False, True]
    assert g.branch_of(g.day_commits(DAY, g.me())[0]) == "main"     # only the work-email one


def test_token_errors(monkeypatch):
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    from timelog.config import ConfigError
    with pytest.raises(ConfigError, match="GITLAB_TOKEN"):
        GitLab(GitLabConfig())
    monkeypatch.setenv("GITLAB_TOKEN", "tok")
    g = GitLab(GitLabConfig(), transport=FakeGitLab(status=401))
    with pytest.raises(GitLabError, match=r"GitLab at https://gitlab.com rejected the token.*gitlab.url"):
        g.me()


# ------------------------------------------------------------------ CLI
def _cli(monkeypatch, fake, *args):
    from timelog import cli
    monkeypatch.setenv("GITLAB_TOKEN", "tok")
    monkeypatch.setattr(cli, "make_gitlab", lambda cfg: GitLab(cfg.gitlab, transport=fake))
    return runner.invoke(app, ["day", DAY.isoformat(), "-e", "me@gmail.com",
                               "--no-chat", "--no-meet", *args])


def _js(r):
    return json.JSONDecoder().raw_decode(r.output[r.output.index("{"):])[0]


def test_cli_day_from_gitlab(monkeypatch, fake_llm, tmp_path):
    def respond(messages):
        if "final daily timelog" in messages[0]["content"]:
            return json.dumps({"tasks": [{"task": "Scraper + alerts", "source": "commit",
                                          "hours": 3, "commits": ["aaaaaaaa", "bbbbbbbb"]}],
                               "summary": "s"})
        return default_responder(messages)
    fake_llm.responder = respond
    monkeypatch.chdir(tmp_path)                                    # not a git repo: no local scan
    r = _cli(monkeypatch, FakeGitLab(), "--json")
    assert r.exit_code == 0, r.output
    data = _js(r)
    assert [(c["repo"], c["branch"]) for c in data["commits"]] == \
        [("price-scraper", "retry-fix"), ("infra", "main")]
    assert data["total_hours"] == 1.5 + 3 and "not linked" not in r.output
    commit_prompt = fake_llm.calls[0][-1]["content"]
    assert "+retries = 3" in commit_prompt and "do-not-send" not in commit_prompt

    # second run: commits come from the cache — no diff downloads, no per-commit LLM calls
    fake = FakeGitLab()
    r = _cli(monkeypatch, fake, "--json")
    assert r.exit_code == 0, r.output
    assert not any(u.split("?")[0].endswith(("/diff", "/refs")) for u in fake.urls)
    assert len(fake_llm.calls) == 4                                # 2 commits + 2 day calls


def test_cli_gitlab_needs_token(monkeypatch, fake_llm):
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    r = runner.invoke(app, ["day", DAY.isoformat(), "-e", "me@gmail.com", "--commits", "gitlab",
                            "--no-chat", "--no-meet"])
    assert r.exit_code == 1 and "GITLAB_TOKEN" in r.output


def test_cli_gitlab_down_is_an_error(monkeypatch, fake_llm, tmp_path):
    """Never print a timelog that silently lacks the day's commits."""
    monkeypatch.chdir(tmp_path)
    r = _cli(monkeypatch, FakeGitLab(status=401))
    assert r.exit_code == 1
    assert "rejected the token" in r.output and "--commits local" in r.output
    assert "Timelog" not in r.output and fake_llm.calls == []


def test_feed_token_gets_a_clear_hint(monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "glft-abc")
    def always_401(url, headers):
        raise urllib.error.HTTPError(url, 401, "x", {}, io.BytesIO())
    g = GitLab(GitLabConfig(url="https://code.example.in"), transport=always_401)
    with pytest.raises(GitLabError, match=r"feed token.*glpat-.*code\.example\.in/-/user_settings"):
        g.me()


def test_author_matched_by_normalised_name():
    """Real case: commits as 'adwaithkrishna <personal@gmail.com>', GitLab account
    'Adwaith krishna' / @adwaith.krishna with only the work email."""
    from timelog.gitlab import Me, norm_name
    me = Me(username="adwaith.krishna", name="Adwaith krishna", emails={"a.k@work.com"},
            names={norm_name("Adwaith krishna"), norm_name("adwaith.krishna")})
    assert me.is_author("adwaithkrishna", "alvin@gmail.com")
    assert me.is_author("Someone Else", "A.K@work.com")
    assert not me.is_author("Teammate", "mate@work.com")


def test_me_collects_names(gl):
    g, _ = gl
    me = g.me(extra_names=["ravi.k"])
    assert me.names == {"adwaithkrishna", "me", "ravik"}
