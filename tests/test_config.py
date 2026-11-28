import pytest

from timelog.config import (Config, ConfigError, config_problems, load_config,
                            upgrade_config, write_sample_config)


def test_defaults_when_file_missing(isolated_config):
    cfg = load_config()
    assert cfg == Config()
    assert cfg.git.base_branch == "main"
    assert "*.lock" in cfg.git.ignore_files


def test_file_overrides_defaults(isolated_config):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\nmodel = "my-model"\n[git]\nbase_branch = "develop"\n')
    cfg = load_config()
    assert cfg.llm.model == "my-model"
    assert cfg.llm.temperature == 0.2          # default kept
    assert cfg.git.base_branch == "develop"


def test_sample_config_round_trips(isolated_config):
    write_sample_config(base_url="http://10.0.0.101:4000/v1", google_dir="/g")
    cfg = load_config()
    assert cfg.llm.base_url == "http://10.0.0.101:4000/v1" and cfg.day.google_dir == "/g"
    assert cfg.git == Config().git and cfg.day.standup_hours == 1.5
    assert cfg.day.standup_pattern == r"stand[\s-]?up"
    assert isolated_config.stat().st_mode & 0o777 == 0o600
    assert not cfg.gitlab.has_token()                      # "FILL-IN" is not a token
    with pytest.raises(ConfigError, match="already exists"):
        write_sample_config()


def test_upgrade_adds_only_missing_sections(isolated_config):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\nmodel = "mine"  # keep me\n', encoding="utf-8")
    isolated_config.chmod(0o644)
    _, added, _ = upgrade_config(google_dir="/g")
    assert added == ["git", "gitlab", "day"]
    text = isolated_config.read_text()
    assert text.startswith('[llm]\nmodel = "mine"  # keep me\n') and text.count("[llm]") == 1
    assert load_config().day.google_dir == "/g"
    assert isolated_config.stat().st_mode & 0o777 == 0o600
    assert upgrade_config()[1:] == ([], [])                # second run: nothing to add
    assert "[day] email is not filled in" in config_problems()


@pytest.mark.parametrize("text,match", [
    ("[llm\n", "Cannot read"),
    ('[llm]\nmodle = "x"\n', "llm.modle"),
    ("[llm]\ntimeout_sec = -1\n", "llm.timeout_sec"),
])
def test_bad_config_file(isolated_config, text, match):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text(text)
    with pytest.raises(ConfigError, match=match):
        load_config()


def test_api_key_from_env(monkeypatch):
    cfg = load_config()
    with pytest.raises(ConfigError, match="Set TIMELOG_API_KEY environment variable"):
        cfg.llm.get_api_key()
    monkeypatch.setenv("TIMELOG_API_KEY", "abc")
    assert cfg.llm.get_api_key() == "abc"


def test_secrets_in_file_env_wins(isolated_config, monkeypatch):
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\napi_key = "from-file"\n[gitlab]\ntoken = "glpat-file"\n')
    isolated_config.chmod(0o644)
    cfg = load_config()
    assert cfg.llm.get_api_key() == "from-file" and cfg.gitlab.get_token() == "glpat-file"
    monkeypatch.setenv("GITLAB_TOKEN", "glpat-env")
    assert cfg.gitlab.get_token() == "glpat-env"
    assert any("chmod 600" in p for p in config_problems())


def test_set_value_edits_in_place(isolated_config):
    from timelog.config import set_value
    write_sample_config(model="m")
    set_value("gitlab.token", "glpat-abc.01.xyz")
    set_value("day.email", "a.k@work.com")
    set_value("day.standup_hours", "2")
    set_value("day.repos", "~/a, ~/b")
    set_value("gitlab.url", "https://code.example.in")
    text = isolated_config.read_text()
    assert 'token       = "glpat-abc.01.xyz"\n' in text            # FILL IN note removed
    assert 'url         = "https://code.example.in"\n' in text            # its note removed too
    assert "# count meetings you never RSVP'd to" in text                    # other comments kept
    cfg = load_config()
    assert cfg.gitlab.get_token() == "glpat-abc.01.xyz" and cfg.day.email == "a.k@work.com"
    assert cfg.day.standup_hours == 2 and cfg.day.repos == ["~/a", "~/b"]
    assert cfg.llm.model == "m" and isolated_config.stat().st_mode & 0o777 == 0o600
    assert config_problems() == []
    with pytest.raises(ConfigError, match="must be a number"):
        set_value("day.standup_hours", "lots")
    with pytest.raises(ConfigError, match="Unknown setting"):
        set_value("gitlab.tokn", "x")
    with pytest.raises(ConfigError):
        set_value("day.standup_hours", "99")                       # > le=8 → file restored
    assert load_config().day.standup_hours == 2


def test_set_value_adds_missing_section(isolated_config):
    from timelog.config import set_value
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text('[llm]\nmodel = "m"\n')
    set_value("gitlab.token", "glpat-x")
    set_value("llm.timeout_sec", "300")
    cfg = load_config()
    assert cfg.gitlab.get_token() == "glpat-x" and cfg.llm.timeout_sec == 300


def test_prefilled_values_lose_fill_in_note():
    from timelog.config import sample_config
    text = sample_config(email="a@b.com", gitlab_url="https://code.example.in")
    assert 'email              = "a@b.com"\n' in text
    assert 'url         = "https://code.example.in"\n' in text
    assert "<-- FILL IN the LLM key" in text and "<-- FILL IN: GitLab" in text   # still needed


def test_upgrade_fills_settings_left_at_default(isolated_config):
    """Real case: an older setup wrote [gitlab]/[day] with generic values; re-running
    the new setup must fill them, but never overwrite a value the user chose."""
    isolated_config.parent.mkdir(parents=True)
    isolated_config.write_text(
        '[llm]\nbase_url = "http://10.0.0.101:4000/v1"\nmodel = "CHANGE-ME"\n'
        '[git]\n[gitlab]\nurl = "https://gitlab.com"\ntoken = "glpat-x"\n'
        '[day]\nemail = "FILL-IN"\ngoogle_dir = "/mine"\n')
    _, added, filled = upgrade_config(model="qwen", gitlab_url="https://code.example.in",
                                      email="a.k@work.com", google_dir="/other",
                                      base_url="http://elsewhere/v1")
    assert added == [] and filled == ["llm.model", "gitlab.url", "day.email"]
    cfg = load_config()
    assert cfg.gitlab.url == "https://code.example.in" and cfg.day.email == "a.k@work.com"
    assert cfg.llm.model == "qwen" and cfg.gitlab.get_token() == "glpat-x"
    assert cfg.day.google_dir == "/mine"                          # user's choice kept
    assert cfg.llm.base_url == "http://10.0.0.101:4000/v1"        # user's choice kept
