"""`timelog day`: commits + meetings + chat → final daily timelog."""

import json
from datetime import date, datetime

import pytest
from typer.testing import CliRunner

from timelog.cli import app
from timelog.git_reader import day_commits
from timelog.models import ChatMessage, Meeting
from timelog.prompts import build_day_prompt
from timelog.sources import SourceError, chat_csv, fetch_chat, meetings_csv

from .conftest import default_responder

runner = CliRunner()
DAY = datetime.fromtimestamp(1_763_460_600).date()      # commit day of the `repo` fixture
DAY_S = DAY.isoformat()


@pytest.fixture(autouse=True)
def repo_email(request):
    """Real clones have user.email set; commits are matched against it by default."""
    if "repo" in request.fixturenames:
        request.getfixturevalue("repo").git("config", "user.email", "ravi@example.com")


@pytest.fixture
def gdir(tmp_path):
    d = tmp_path / "google"
    d.mkdir()
    (d / f"meet_report_{DAY:%Y-%m}.csv").write_text(
        "date,start,end,duration_min,title,organizer,my_status,attendee_count,meet_link\n"
        f"{DAY_S},10:15,10:45,30,Standup meeting,a@x.com,needsAction,11,l\n"
        f"{DAY_S},16:30,17:15,45,Kickoff PTC scrape,a@x.com,accepted,4,l\n"
        f"{DAY_S},18:00,18:30,30,Declined sync,a@x.com,declined,4,l\n"
        "2000-01-01,10:00,11:00,60,Other day,a@x.com,accepted,2,l\n", encoding="utf-8")
    (d / f"chat_ravi_{DAY:%Y-%m}.csv").write_text(
        "date,time,chat,message\n"
        f"{DAY_S},11:00,TEAM-B,login fix deployed to staging\n"
        f"{DAY_S},15:00,Direct message,checked the failing scraper alerts\n"
        "2000-01-01,09:00,TEAM-B,old\n", encoding="utf-8")
    return d


def day_responder(answer):
    def respond(messages):
        if "final daily timelog" in messages[0]["content"]:
            return answer(messages) if callable(answer) else answer
        return default_responder(messages)
    return respond


GOOD_DAY = json.dumps({
    "tasks": [
        {"task": "Build login feature", "details": "Login + tests.", "source": "mixed",
         "hours": 4, "commits": []},                 # filled in per test
        {"task": "Kickoff PTC scrape", "details": "Kickoff.", "source": "meeting",
         "hours": 0.75, "commits": []},
        {"task": "Stand-up meeting and alert checking", "details": "dup", "source": "standup",
         "hours": 1.5, "commits": []},               # must be dropped (tool adds its own)
    ],
    "summary": "Worked on login."})


# ------------------------------------------------------------------ git
def test_day_commits_filters_day_and_author(repo):
    shas = day_commits(DAY, repo.path, "ravi@example.com")
    assert len(shas) == 7                            # init, c1-c5, main_only (no merge)
    assert repo.shas["merge"] not in shas and repo.shas["c1"] in shas
    assert day_commits(DAY, repo.path, "someone@else.com") == []
    assert day_commits(date(2000, 1, 1), repo.path, "ravi@example.com") == []


# ------------------------------------------------------------------ sources
def test_meetings_csv(gdir):
    titles = [m.title for m in meetings_csv(DAY, gdir, include_unaccepted=True)]
    assert titles == ["Standup meeting", "Kickoff PTC scrape"]
    assert [m.title for m in meetings_csv(DAY, gdir, include_unaccepted=False)] == \
        ["Kickoff PTC scrape"]


def test_chat_csv_and_auto_fallback(gdir):
    assert [m.time for m in chat_csv(DAY, "ravi@example.com", gdir)] == ["11:00", "15:00"]
    warnings: list[str] = []
    rows = fetch_chat(DAY, "ravi@example.com", gdir, "auto", warnings)   # live fails: no creds
    assert len(rows) == 2 and "used the saved CSV report" in warnings[0]
    with pytest.raises(SourceError):
        fetch_chat(DAY, "nobody@example.com", gdir, "csv", [])


def test_day_prompt_truncates_chat():
    chat = [ChatMessage(time="10:00", chat="c", text="x" * 100) for _ in range(50)]
    p = build_day_prompt("2026-11-02", [], [Meeting(start="1", end="2", minutes=30, title="M")],
                         chat, 1.5, max_chat_chars=1000)
    assert "## Meetings (1)" in p and "(30 min) M" in p
    assert "more messages not shown" in p and "1.5 h" in p


# ------------------------------------------------------------------ CLI
def js(r):
    """The JSON document in a result whose output also holds stderr warnings."""
    return json.JSONDecoder().raw_decode(r.output[r.output.index("{"):])[0]


def _day(*args):
    return runner.invoke(app, ["day", *args])


def test_day_end_to_end(repo, gdir, fake_llm):
    def answer(messages):
        data = json.loads(GOOD_DAY)
        data["tasks"][0]["commits"] = [repo.shas["c1"][:7], repo.shas["c5"], "deadbeef"]
        return json.dumps(data)
    fake_llm.responder = day_responder(answer)
    r = _day(DAY_S, "-C", str(repo.path), "-e", "ravi@example.com",
             "--google-dir", str(gdir), "--json")
    assert r.exit_code == 0, r.output
    data = js(r)
    tasks = data["tasks"]
    assert [t["source"] for t in tasks] == ["standup", "mixed", "meeting"]
    assert tasks[0]["hours"] == 1.5 and "Standup meeting 10:15-10:45" in tasks[0]["details"]
    assert data["total_hours"] == 1.5 + 4 + 0.75
    assert set(tasks[1]["commits"]) == {repo.shas["c1"][:7], repo.shas["c5"][:7]}
    assert data["chat_count"] == 2 and len(data["commits"]) == 7

    prompt = fake_llm.calls[-1][-1]["content"]
    assert "Kickoff PTC scrape" in prompt and "Standup meeting" not in prompt
    assert "Declined sync" not in prompt and "checked the failing scraper alerts" in prompt
    assert len(fake_llm.calls) == 8                  # 7 commits + 1 day call
    assert "Commits not linked to any task" in r.output

    # commit entries are cached: a second run only asks for the day again
    r = _day(DAY_S, "-C", str(repo.path), "-e", "ravi@example.com", "--google-dir", str(gdir),
             "--format", "md")
    assert r.exit_code == 0, r.output
    assert "| 1 | Stand-up meeting and alert checking |" in r.output and "**6.25**" in r.output
    assert len(fake_llm.calls) == 9


def test_day_inactive(repo, gdir, fake_llm):
    r = _day("2000-01-02", "-C", str(repo.path), "-e", "ravi@example.com",
             "--google-dir", str(gdir), "--source", "csv")
    assert r.exit_code == 0, r.output
    assert "not an active day" in r.output and fake_llm.calls == []


def test_day_standup_only(repo, tmp_path, fake_llm):
    d = tmp_path / "g"
    d.mkdir()
    (d / "meet_report_2000-01.csv").write_text(
        "date,start,end,duration_min,title,organizer,my_status,attendee_count,meet_link\n"
        "2000-01-03,10:15,10:45,30,Daily Stand-up,a,accepted,3,l\n", encoding="utf-8")
    r = _day("2000-01-03", "-C", str(repo.path), "-e", "ravi@example.com", "--google-dir",
             str(d), "--source", "csv", "--no-chat", "--json")
    assert r.exit_code == 0, r.output
    data = js(r)
    assert data["total_hours"] == 1.5 and len(data["tasks"]) == 1
    assert fake_llm.calls == []


def test_day_llm_fallback(repo, gdir, fake_llm):
    fake_llm.responder = day_responder("not json at all")
    r = _day(DAY_S, "-C", str(repo.path), "-e", "ravi@example.com",
             "--google-dir", str(gdir), "--format", "csv")
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[0] == "date,task,details,source,hours,commits"
    # stand-up 1.5 + 7 commits × 1.25 + kickoff 0.75 + chat 0.5
    assert f"{DAY_S},TOTAL,,,11.5," in lines
    assert "built without the LLM" in r.output


def test_day_needs_email(repo, fake_llm, monkeypatch):
    monkeypatch.setattr("timelog.cli.git_email", lambda p: "")
    r = _day(DAY_S, "-C", str(repo.path), "--no-chat", "--no-meet")
    assert r.exit_code == 1 and "--email" in r.output


def test_day_without_google_dir_warns(repo, fake_llm):
    fake_llm.responder = day_responder(GOOD_DAY)
    r = _day(DAY_S, "-C", str(repo.path), "-e", "ravi@example.com")
    assert r.exit_code == 0, r.output
    assert "Meetings skipped" in r.output and "Chat skipped" in r.output


def test_day_author_separate_from_chat_email(repo, gdir, fake_llm):
    """Chat uses the work email; commits default to the repo's git user.email."""
    fake_llm.responder = day_responder(GOOD_DAY)
    args = [DAY_S, "-C", str(repo.path), "-e", "ravi@work.com", "--google-dir", str(gdir),
            "--source", "csv", "--json"]
    r = _day(*args)
    assert r.exit_code == 0, r.output
    assert len(js(r)["commits"]) == 7
    r = _day(*args, "--author", "someone@else.com")
    assert r.exit_code == 0, r.output
    assert js(r)["commits"] == []
