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
