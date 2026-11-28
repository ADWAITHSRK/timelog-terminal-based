import json
from typer.testing import CliRunner

from timelog import __version__
from timelog.cli import app

runner = CliRunner()


def test_help():
    r = runner.invoke(app, ["--help"])
    assert r.exit_code == 0
    assert "show" in r.output and "config" in r.output


def test_version():
    r = runner.invoke(app, ["--version"])
    assert r.exit_code == 0 and __version__ in r.output


def test_show_head(repo):
    r = runner.invoke(app, ["show", "HEAD~1", "-C", str(repo.path)])
    assert r.exit_code == 0, r.output
    assert "Fix login password check" in r.output
    assert "app.py" in r.output and "+1" in r.output


def test_show_json(repo):
    import json
    r = runner.invoke(app, ["show", repo.shas["c2"], "-C", str(repo.path), "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["lines_added"] == 55


def test_show_errors(repo, tmp_path):
    r = runner.invoke(app, ["show", "nope123", "-C", str(repo.path)])
    assert r.exit_code == 1 and "Commit 'nope123' not found" in r.output
    r = runner.invoke(app, ["show", "-C", str(tmp_path)])
    assert r.exit_code == 1 and "Not a git repository" in r.output


def test_config_show_and_init(isolated_config):
    r = runner.invoke(app, ["config"])
    assert r.exit_code == 0 and "NOT SET" in r.output
    r = runner.invoke(app, ["config", "init"])
    assert r.exit_code == 0 and isolated_config.exists()


# ------------------------------------------------------------------ Day 2-5 commands
from timelog.store import Store  # noqa: E402


def _ok(r):
    assert r.exit_code == 0, r.output
    return r.output


def test_ping(fake_llm):
    out = _ok(runner.invoke(app, ["ping"]))
    assert "OK" in out


def test_ping_down(fake_llm):
    import httpx2 as httpx
    import openai
    fake_llm.responder = lambda m: openai.APIConnectionError(request=httpx.Request("POST", "http://x"))
    r = runner.invoke(app, ["ping"])
    assert r.exit_code == 3 and "not reachable" in r.output


def test_commit_panel_and_json(repo, fake_llm):
    out = _ok(runner.invoke(app, ["commit", "HEAD~1", "-C", str(repo.path)]))
    assert "Fix login password check" in out and "1.25 hours" in out
    data = json.loads(_ok(runner.invoke(app, ["commit", "HEAD~1", "-C", str(repo.path), "--json"])))
    assert data["total_hours"] == 1.25 and data["entries"][0]["category"] == "feature"
    assert len(fake_llm.calls) == 1                         # second call was cached


def test_commit_missing_key_message(repo):
    r = runner.invoke(app, ["commit", "HEAD~1", "-C", str(repo.path)])
    assert r.exit_code == 1 and "Set TIMELOG_API_KEY environment variable" in r.output


def test_commit_queue_on_fail_and_sync(repo, fake_llm):
    import httpx2 as httpx
    import openai
    good = fake_llm.responder
    fake_llm.responder = lambda m: openai.APIConnectionError(request=httpx.Request("POST", "http://x"))
    r = runner.invoke(app, ["commit", "HEAD~1", "-C", str(repo.path), "--quiet", "--queue-on-fail"])
    assert r.exit_code == 0 and r.output == ""
    with Store() as s:
        assert len(s.pending()) == 1
    fake_llm.responder = good
    out = _ok(runner.invoke(app, ["sync"]))
    assert "Fix login password check" in out and "0 left" in out
    assert "Queue is empty" in _ok(runner.invoke(app, ["sync"]))


def test_branch_table(repo, fake_llm):
    out = _ok(runner.invoke(app, ["branch", "feature", "--base", "main", "-C", str(repo.path)]))
    assert "Timesheet — feature" in out and "TOTAL" in out and "6.25" in out
    assert "Pending:" in out and "rate limiting" in out


def test_branch_defaults_to_current(repo, fake_llm):
    out = _ok(runner.invoke(app, ["branch", "-C", str(repo.path), "--no-summary"]))
    assert "6.25" in out and "Summary" not in out


def test_branch_is_base(repo, fake_llm):
    r = runner.invoke(app, ["branch", "main", "-C", str(repo.path)])
    assert r.exit_code == 1 and "is the base branch" in r.output


def test_range_csv(repo, fake_llm):
    spec = f"{repo.shas['c1']}..{repo.shas['c3']}"
    out = _ok(runner.invoke(app, ["range", spec, "-C", str(repo.path), "--format", "csv",
                                  "--no-summary"]))
    assert out.splitlines()[0].startswith("date,author")
    assert "Rename utils to helpers" in out


def test_edit(repo, fake_llm):
    _ok(runner.invoke(app, ["commit", repo.shas["c5"], "-C", str(repo.path)]))
    short = repo.shas["c5"][:7]
    out = _ok(runner.invoke(app, ["edit", short, "--hours", "2", "--title", "Fix pw",
                                  "-C", str(repo.path)]))
    assert "Fix pw" in out and "2 hours" in out and "edited by hand" in out
    # works outside the repo too (lookup by SHA prefix in the database)
    _ok(runner.invoke(app, ["edit", short, "--category", "bugfix", "-C", "/"]))
    r = runner.invoke(app, ["edit", short, "--category", "nonsense", "-C", str(repo.path)])
    assert r.exit_code == 1 and "Unknown category" in r.output
    r = runner.invoke(app, ["edit", repo.shas["c1"], "--hours", "1", "-C", str(repo.path)])
    assert r.exit_code == 1 and "no timelog entry yet" in r.output


def test_export_xlsx_and_report(repo, fake_llm, tmp_path):
    from openpyxl import load_workbook
    _ok(runner.invoke(app, ["branch", "feature", "-C", str(repo.path)]))
    n = len(fake_llm.calls)
    out_file = tmp_path / "out" / "feature.xlsx"
    _ok(runner.invoke(app, ["export", "feature", "-o", str(out_file), "-C", str(repo.path)]))
    assert len(fake_llm.calls) == n                         # no LLM calls
    wb = load_workbook(out_file)
    assert wb["Timesheet"]["J7"].value == "=SUM(J2:J6)"
    assert wb["Branch Summary"]["B4"].value == "Adds login."

    out = _ok(runner.invoke(app, ["report", "--author", "ravi", "--format", "md"]))
    assert "**6.25**" in out
    r = runner.invoke(app, ["report", "--since", "not-a-date"])
    assert r.exit_code == 1


def test_export_without_saved_entries(repo):
    r = runner.invoke(app, ["export", "feature", "-C", str(repo.path)])
    assert r.exit_code == 1 and "No saved entries" in r.output


def test_hook_commands(repo):
    assert "Installed" in _ok(runner.invoke(app, ["hook", "install", "-C", str(repo.path)]))
    assert "installed" in _ok(runner.invoke(app, ["hook", "status", "-C", str(repo.path)]))
    assert "Removed" in _ok(runner.invoke(app, ["hook", "uninstall", "-C", str(repo.path)]))


def test_models(fake_llm):
    out = _ok(runner.invoke(app, ["models"]))
    assert "other-model" in out and "← configured" in out
    fake_llm.model_ids = ["x"]
    r = runner.invoke(app, ["models"])
    assert "not in this list" in r.output
