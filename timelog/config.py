"""Settings: TOML file + built-in defaults. The API key comes only from an env var."""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

CONFIG_ENV = "TIMELOG_CONFIG"          # optional override for the config file path

DEFAULT_IGNORE = ["*.lock", "package-lock.json", "dist/*", "build/*",
                  "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]


class ConfigError(Exception):
    """A problem with the user's configuration (bad file, missing key, ...)."""


class LLMConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = "http://localhost:8000/v1"
    model: str = "qwen2.5-coder-14b-instruct"
    api_key_env: str = "TIMELOG_API_KEY"
    timeout_sec: float = Field(default=120, gt=0)
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_diff_chars: int = Field(default=24000, gt=0)

    def api_key(self) -> str:
        """Return the API key, or raise a clear error if the env var is not set."""
        key = os.environ.get(self.api_key_env, "").strip()
        if not key:
            raise ConfigError(f"Set {self.api_key_env} environment variable")
        return key

    def has_api_key(self) -> bool:
        return bool(os.environ.get(self.api_key_env, "").strip())


class GitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_branch: str = "main"
    skip_merges: bool = True
    ignore_files: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE))


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    llm: LLMConfig = Field(default_factory=LLMConfig)
    git: GitConfig = Field(default_factory=GitConfig)


def config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "timelog"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "timelog"


def default_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    return Path(override).expanduser() if override else config_dir() / "config.toml"


def load_config(path: Path | None = None) -> Config:
    """Load the config file if present; missing file → defaults."""
    path = path or default_config_path()
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"Cannot read config file {path}: {e}") from None
    try:
        return Config.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"Invalid config file {path}: {problems}") from None


SAMPLE_CONFIG = """\
[llm]
base_url       = "http://localhost:8000/v1"   # office LLM address
model          = "qwen2.5-coder-14b-instruct" # model name on the server
api_key_env    = "TIMELOG_API_KEY"            # env var that holds the key
timeout_sec    = 120
temperature    = 0.2
max_diff_chars = 24000                        # larger diffs get shortened

[git]
base_branch  = "main"
skip_merges  = true
ignore_files = ["*.lock", "package-lock.json", "dist/*", "build/*",
                "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]
"""


def write_sample_config(path: Path | None = None) -> Path:
    path = path or default_config_path()
    if path.exists():
        raise ConfigError(f"Config file already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SAMPLE_CONFIG, encoding="utf-8")
    return path
