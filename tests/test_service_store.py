import json
from datetime import date

import pytest

from timelog.config import Config
from timelog.llm import LLM, LLMUnavailableError
from timelog.service import Timelog
from timelog.store import Store

FEATURE = ["c1", "c2", "c3", "c4", "c5"]


@pytest.fixture
def store(isolated_db):
    with Store() as s:
        yield s


@pytest.fixture
def svc(store, fake_client):
    cfg = Config()
    return Timelog(cfg, store, lambda: LLM(cfg.llm, client=fake_client, sleep=lambda s: None))


def test_commit_creates_and_caches(svc, repo, fake_client):
    e, cached = svc.commit(repo.shas["c5"], repo.path)
    assert not cached and e.task_title == "Fix login password check" and e.hours == 1.25
    assert e.branch == "feature" and e.repo == "demo-repo"
    assert (e.files_changed, e.lines_added, e.lines_deleted) == (1, 1, 1)
    n = len(fake_client.calls)
    e2, cached = svc.commit(repo.shas["c5"], repo.path)
    assert cached and e2 == e and len(fake_client.calls) == n    # no LLM call


def test_refresh_asks_again(svc, repo, fake_client):
    svc.commit("HEAD~1", repo.path)
    _, cached = svc.commit("HEAD~1", repo.path, refresh=True)
    assert not cached and len(fake_client.calls) == 2


def test_cached_entry_needs_no_api_key(store, repo, fake_client):
    cfg = Config()
    Timelog(cfg, store, lambda: LLM(cfg.llm, client=fake_client)).commit("HEAD~1", repo.path)

    def boom():
        raise AssertionError("LLM must not be created")
    e, cached = Timelog(cfg, store, boom).commit("HEAD~1", repo.path)
    assert cached


def test_edited_entry_survives_refresh_unless_force(svc, store, repo):
    e, _ = svc.commit("HEAD~1", repo.path)
    store.update(e.sha, hours=3, task_title="Mine")
    e2, cached = svc.commit("HEAD~1", repo.path, refresh=True)
    assert cached and e2.hours == 3 and e2.edited and e2.task_title == "Mine"
    e3, cached = svc.commit("HEAD~1", repo.path, refresh=True, force=True)
    assert not cached and e3.hours == 1.25 and not e3.edited


def test_fallback_on_bad_json(svc, repo, fake_client):
    fake_client.responder = lambda m: "I cannot answer in JSON"
    e, _ = svc.commit(repo.shas["c2"], repo.path)
    assert e.needs_review and e.hours == 0.5 and e.category == "other"
    assert e.task_title == "Add login tests"


def test_branch_total_and_summary(svc, repo, fake_client):
    res = svc.branch("feature", "main", repo.path)
    assert [e.sha for e in res.entries] == [repo.shas[k] for k in FEATURE]
    assert res.total == 6.25 and res.llm_calls == 6
    assert res.summary.pending == ["rate limiting"]
    # second run: everything cached, summary too
    res2 = svc.branch("feature", "main", repo.path)
    assert res2.llm_calls == 0 and res2.summary == res.summary


def test_branch_uses_saved_edits_in_total(svc, store, repo):
    svc.commit(repo.shas["c1"], repo.path)
    store.update(repo.shas["c1"], hours=4)
    res = svc.branch("feature", "main", repo.path)
    assert res.total == 9.0                                # 4 + 4 × 1.25


def test_branch_stops_when_llm_down(svc, repo, fake_client):
    import httpx2 as httpx
    import openai
    calls = {"n": 0}

    def responder(m):
        calls["n"] += 1
        if calls["n"] <= 1:
            return default(m)
        return openai.APIConnectionError(request=httpx.Request("POST", "http://x"))
    from tests.conftest import default_responder as default
    fake_client.responder = responder
    res = svc.branch("feature", "main", repo.path)
    assert len(res.entries) == 1 and len(res.failed) == 4
    assert res.summary is None and "LLM unavailable" in res.warnings[0]


def test_range(svc, repo):
    res = svc.range(f"{repo.shas['c1']}..{repo.shas['c3']}", repo.path)
    assert [e.task_title for e in res.entries] == ["Add login tests", "Rename utils to helpers"]


def test_store_queries(svc, store, repo):
    svc.branch("feature", "main", repo.path, with_summary=False)
    assert len(store.list_by_branch("demo-repo", "feature")) == 5
    assert len(store.list_by_author_dates("ravi")) == 5
    assert store.list_by_author_dates("someone else") == []
    assert store.list_by_author_dates(since=date(2099, 1, 1)) == []
    assert len(store.find(repo.shas["c1"][:6])) == 1


def test_queue(store, repo):
    store.queue("abc", repo.path)
    store.queue("abc", repo.path)                          # no duplicates
    assert store.pending() == [("abc", repo.path.resolve())]
    store.dequeue("abc", repo.path)
    assert store.pending() == []


def test_saved_branch_reports_missing(svc, repo):
    svc.commit(repo.shas["c1"], repo.path, branch="feature")
    res, missing = svc.saved_branch("feature", "main", repo.path)
    assert len(res.entries) == 1 and len(missing) == 4
