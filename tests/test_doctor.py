"""`timelog doctor`, `config init` options and secret hiding."""

from typer.testing import CliRunner

from timelog.cli import app

runner = CliRunner()


def flat(r) -> str:
    """Output with Rich's line-wrapping undone."""
    return " ".join(r.output.split())


def _init(*extra):
    r = runner.invoke(app, ["config", "init", "--model", "qwen2.5-coder-14b-instruct", *extra])
    assert r.exit_code == 0, r.output
    return r


def test_doctor_reports_placeholders(isolated_config, fake_llm, monkeypatch):
    monkeypatch.setenv("TIMELOG_API_KEY", "k")
    _init()
    r = runner.invoke(app, ["doctor", "--no-google"])
    assert r.exit_code == 1
    assert "[day] email is not filled in" in flat(r) and "problem(s)" in flat(r)
    assert "answered in" in flat(r)                              # LLM itself is fine


def test_doctor_all_good(isolated_config, fake_llm, monkeypatch):
    monkeypatch.setenv("TIMELOG_API_KEY", "k")
    _init("--email", "me@work.com")
    r = runner.invoke(app, ["doctor", "--no-google"])
    assert r.exit_code == 0, r.output
    assert "All set" in flat(r) and "no token" in flat(r)       # GitLab optional → warning


def test_doctor_wrong_model_and_gitlab(isolated_config, fake_llm, monkeypatch):
    from timelog import cli
    from timelog.gitlab import GitLab

    from .test_gitlab import FakeGitLab
    monkeypatch.setenv("TIMELOG_API_KEY", "k")
    monkeypatch.setenv("GITLAB_TOKEN", "tok")
    monkeypatch.setattr(cli, "make_gitlab", lambda cfg: GitLab(cfg.gitlab, transport=FakeGitLab()))
    runner.invoke(app, ["config", "init", "--model", "nope", "--email", "me@work.com"])
    r = runner.invoke(app, ["doctor", "--no-google"])
    assert r.exit_code == 1
    assert "model 'nope' not on" in flat(r) and "other-model" in flat(r)
    assert "signed in as @me" in flat(r)


def test_config_show_hides_secrets(isolated_config):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\napi_key = "sk-very-secret"\n[gitlab]\ntoken = "glpat-x"\n')
    r = runner.invoke(app, ["config"])
    assert r.exit_code == 0, r.output
    assert "sk-very-secret" not in flat(r) and "glpat-x" not in flat(r)
    assert "(hidden)" in flat(r)


def test_config_init_upgrade(isolated_config):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\nmodel = "mine"\n')
    r = runner.invoke(app, ["config", "init"])
    assert r.exit_code == 1 and "--upgrade" in flat(r)
    r = runner.invoke(app, ["config", "init", "--upgrade", "--google-dir", "/g"])
    assert r.exit_code == 0 and "added sections git, gitlab, day" in flat(r)
    assert 'model = "mine"' in isolated_config.read_text()
