import pytest

from timelog.config import Config, ConfigError, load_config, write_sample_config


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
    write_sample_config()
    assert load_config() == Config()
    with pytest.raises(ConfigError, match="already exists"):
        write_sample_config()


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
        cfg.llm.api_key()
    monkeypatch.setenv("TIMELOG_API_KEY", "abc")
    assert cfg.llm.api_key() == "abc"
