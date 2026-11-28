"""Settings: one TOML file + built-in defaults.

Secrets (LLM key, GitLab token) may be written in the file itself (it is created
readable only by you) or kept in environment variables; an env var wins when set."""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

CONFIG_ENV = "TIMELOG_CONFIG"          # optional override for the config file path

DEFAULT_IGNORE = ["*.lock", "package-lock.json", "dist/*", "build/*",
                  "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]


class ConfigError(Exception):
    """A problem with the user's configuration (bad file, missing key, ...)."""


SECRET_FIELDS = ("api_key", "token")
PLACEHOLDER = "FILL-IN"


def _secret(env_name: str, literal: str) -> str:
    """An env var (if named and set) wins over the value written in the file."""
    env = os.environ.get(env_name, "").strip() if env_name else ""
    literal = literal.strip()
    return env or ("" if literal.startswith(PLACEHOLDER) else literal)


class LLMConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = "http://localhost:8000/v1"
    model: str = "qwen2.5-coder-14b-instruct"
    api_key: str = ""                     # the key itself; used when the env var is not set
    api_key_env: str = "TIMELOG_API_KEY"
    timeout_sec: float = Field(default=120, gt=0)
    temperature: float = Field(default=0.2, ge=0, le=2)
    max_diff_chars: int = Field(default=24000, gt=0)

    def get_api_key(self) -> str:
        """Env var, else `api_key` from the file, else an error. With neither set and
        an empty `api_key_env`, the server needs no key (e.g. plain Ollama)."""
        key = _secret(self.api_key_env, self.api_key)
        if key:
            return key
        if not self.api_key_env:
            return "not-needed"
        raise ConfigError(f"Set {self.api_key_env} environment variable "
                          "(or llm.api_key in the config file)")

    def has_api_key(self) -> bool:
        return bool(_secret(self.api_key_env, self.api_key)) or not self.api_key_env


class GitConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_branch: str = "main"
    skip_merges: bool = True
    ignore_files: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE))


class GitLabConfig(BaseModel):
    """GitLab REST API, used by `timelog day` to find your commits in every project."""
    model_config = ConfigDict(extra="forbid")

    url: str = "https://gitlab.com"       # or your company server, e.g. https://gitlab.company.com
    token: str = ""                       # personal access token (read_api); env var wins if set
    token_env: str = "GITLAB_TOKEN"
    timeout_sec: float = Field(default=30, gt=0)

    def has_token(self) -> bool:
        return bool(_secret(self.token_env, self.token))

    def get_token(self) -> str:
        key = _secret(self.token_env, self.token)
        if not key:
            raise ConfigError(f"Set gitlab.token in the config file (or {self.token_env or 'an env var'}) "
                              "to a GitLab personal access token with the read_api scope")
        return key


class DayConfig(BaseModel):
    """Settings for `timelog day` (chat + meetings + commits → one daily timelog)."""
    model_config = ConfigDict(extra="forbid")

    email: str = ""                       # your work (Google) email — chat sender
    git_author: str = ""                  # commit author to match ("" → each repo's git config user.email)
    repos: list[str] = Field(default_factory=list)   # repos to scan ([] → --repo / current dir)
    google_dir: str = ""                  # folder with credentials.json / token.json / chat_token.json
    standup_hours: float = Field(default=1.5, ge=0, le=8)
    standup_pattern: str = r"stand[\s-]?up"         # meetings matching this are covered by standup_hours
    include_unaccepted: bool = True       # count meetings you never RSVP'd to (declined are always skipped)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    llm: LLMConfig = Field(default_factory=LLMConfig)
    git: GitConfig = Field(default_factory=GitConfig)
    gitlab: GitLabConfig = Field(default_factory=GitLabConfig)
    day: DayConfig = Field(default_factory=DayConfig)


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
# =============================================================================
#  timelog settings — the ONE file to fill in.  Lines marked  <-- FILL IN  need you.
#  This file is readable only by you. Secrets may be written here, or kept in the
#  env vars named below (an env var wins when it is set).
#  Check everything with:  timelog doctor
# =============================================================================

[llm]                                          # office LLM (OpenAI-compatible API)
base_url       = "{base_url}"
model          = "{model}"
api_key        = "{api_key}"                   # <-- FILL IN the LLM key (or export TIMELOG_API_KEY)
api_key_env    = "TIMELOG_API_KEY"
timeout_sec    = 300
temperature    = 0.2
max_diff_chars = 24000                         # larger diffs get shortened

[git]
base_branch  = "main"
skip_merges  = true
ignore_files = ["*.lock", "package-lock.json", "dist/*", "build/*",
                "*.min.js", "*.map", "*.png", "*.jpg", "*.pdf"]

[gitlab]                                       # finds your commits in every GitLab project
url         = "{gitlab_url}"                   # <-- FILL IN if your company runs its own GitLab
token       = "FILL-IN"                        # <-- FILL IN: GitLab > Preferences > Access tokens, scope read_api
token_env   = "GITLAB_TOKEN"
timeout_sec = 30

[day]                                          # `timelog day`: chat + meetings + commits
email              = "{email}"                 # <-- FILL IN your work Google email (chat)
git_author         = ""                        # commit email if none of the others ("" = auto)
repos              = []                        # local clones for unpushed work, e.g. ["~/work/api"]
google_dir         = "{google_dir}"            # folder with credentials.json (Google Chat + Calendar)
standup_hours      = 1.5                       # stand-up + alert checking, added on every active day
standup_pattern    = 'stand[\\s-]?up'          # meetings matching this are inside standup_hours
include_unaccepted = true                      # count meetings you never RSVP'd to
"""

SAMPLE_DEFAULTS = {"base_url": "http://localhost:8000/v1", "model": "qwen2.5-coder-14b-instruct",
                   "api_key": "", "gitlab_url": "https://gitlab.com", "email": "FILL-IN",
                   "google_dir": ""}


# template line key → sample value that, once supplied, makes its "<-- FILL IN" note moot
_NOTE_FOR = {"api_key": "api_key", "url": "gitlab_url", "email": "email"}


def sample_config(**values: str) -> str:
    given = {k: v for k, v in values.items() if v is not None}
    vals = {**SAMPLE_DEFAULTS, **given}
    unknown = set(vals) - set(SAMPLE_DEFAULTS)
    if unknown:
        raise TypeError(f"unknown sample values: {unknown}")
    text = SAMPLE_CONFIG.format(**{k: str(v).replace("\\", "\\\\").replace('"', '\\"')
                                   for k, v in vals.items()})
    out = []
    for line in text.splitlines(keepends=True):
        key = line.split("=", 1)[0].strip()
        if "<-- FILL IN" in line and given.get(_NOTE_FOR.get(key, ""), "").strip():
            line = line.split("#", 1)[0].rstrip() + "\n"
        out.append(line)
    return "".join(out)


def _sections(text: str) -> dict[str, str]:
    """Split TOML text into {section name: its text} (top-level [name] headers only)."""
    out, name, buf = {}, "", []
    for line in text.splitlines(keepends=True):
        if line.startswith("[") and "]" in line:
            out[name] = "".join(buf)
            name, buf = line[1:line.index("]")].strip(), []
        buf.append(line)
    out[name] = "".join(buf)
    return out


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)


def write_sample_config(path: Path | None = None, **values: str) -> Path:
    """Create the settings file (mode 600). `values` fill the template, e.g. base_url=."""
    path = path or default_config_path()
    if path.exists():
        raise ConfigError(f"Config file already exists: {path} — use `timelog config init "
                          "--upgrade` to add missing sections")
    _write_private(path, sample_config(**values))
    return path


# config init option → (section, key) it pre-fills
_PREFILL = {"base_url": ("llm", "base_url"), "model": ("llm", "model"),
            "gitlab_url": ("gitlab", "url"), "email": ("day", "email"),
            "google_dir": ("day", "google_dir")}


def _unset(value, default) -> bool:
    """Still a placeholder or the generic default, i.e. never chosen by the user."""
    v = str(value).strip()
    return not v or v.upper().startswith((PLACEHOLDER, "CHANGE-ME")) or value == default


def upgrade_config(path: Path | None = None, **values: str
                   ) -> tuple[Path, list[str], list[str]]:
    """Append template sections the file lacks, and fill `values` into settings that are
    still a placeholder or the generic default. Values you chose are never changed.
    Returns (path, added section names, filled settings)."""
    path = path or default_config_path()
    if not path.exists():
        return write_sample_config(path, **values), ["(new file)"], []
    text = path.read_text(encoding="utf-8")
    load_config(path)                                      # refuse to touch a broken file
    have = set(_sections(text))
    added = [(n, body) for n, body in _sections(sample_config(**values)).items()
             if n and n not in have]
    if added:
        text = text.rstrip("\n") + "\n\n" + "\n".join(b.rstrip("\n") + "\n" for _, b in added)
    _write_private(path, text)                             # also tightens permissions to 600

    cfg, defaults, filled = load_config(path), Config(), []
    for opt, value in values.items():
        if not value or opt not in _PREFILL:
            continue
        sec, key = _PREFILL[opt]
        current = getattr(getattr(cfg, sec), key)
        if current != value and _unset(current, getattr(getattr(defaults, sec), key)):
            set_value(f"{sec}.{key}", value, path)
            filled.append(f"{sec}.{key}")
    return path, [n for n, _ in added], filled


def config_problems(path: Path | None = None) -> list[str]:
    """Settings still holding the FILL-IN placeholder (secrets excluded — `doctor` checks
    those, since an env var may supply them), and loose permissions on a file with secrets."""
    path = path or default_config_path()
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    out = []
    for name, body in _sections(text).items():
        for line in body.splitlines():
            code = line.split("#", 1)[0]
            key = code.split("=", 1)[0].strip()
            if PLACEHOLDER in code and "=" in code and key not in SECRET_FIELDS:
                out.append(f"[{name}] {key} is not filled in")
    data = tomllib.loads(text)
    has_secret = any(str(data.get(sec, {}).get(k, "")).strip().removeprefix(PLACEHOLDER)
                     for sec, k in (("llm", "api_key"), ("gitlab", "token")))
    if has_secret and sys.platform != "win32" and path.stat().st_mode & 0o077:
        out.append(f"{path} holds secrets but others can read it — run: chmod 600 {path}")
    return out


_SECTIONS = {"llm": LLMConfig, "git": GitConfig, "gitlab": GitLabConfig, "day": DayConfig}


def _toml_value(model: type[BaseModel], key: str, raw: str) -> str:
    ann = model.model_fields[key].annotation
    if ann is str:
        return json.dumps(raw)                              # valid TOML basic string
    if ann is bool:
        v = raw.strip().lower()
        if v not in ("true", "false", "yes", "no", "1", "0", "on", "off"):
            raise ConfigError(f"{key} must be true or false")
        return "true" if v in ("true", "yes", "1", "on") else "false"
    if ann in (int, float):
        try:
            return str(ann(raw))
        except ValueError:
            raise ConfigError(f"{key} must be a number") from None
    try:                                                    # list[str]
        items = json.loads(raw) if raw.strip().startswith("[") else \
            [x.strip() for x in raw.split(",") if x.strip()]
    except ValueError:
        raise ConfigError(f'{key}: use a, b, c or ["a", "b"]') from None
    return json.dumps([str(x) for x in items])


def set_value(dotted: str, raw: str, path: Path | None = None) -> Path:
    """Set one setting, e.g. set_value("gitlab.token", "glpat-…"). Comments and the
    rest of the file are kept; a "<-- FILL IN" note on that line is removed."""
    path = path or default_config_path()
    section, _, key = dotted.partition(".")
    model = _SECTIONS.get(section)
    if model is None or key not in model.model_fields:
        raise ConfigError(f"Unknown setting '{dotted}' — e.g. gitlab.token, day.email, llm.model")
    value = _toml_value(model, key, raw)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    parts = _sections(old)
    line_re = re.compile(rf"""^(\s*{re.escape(key)}\s*=\s*)("(?:[^"\\]|\\.)*"|'[^']*'|[^#\n]*?)([ \t]*#.*)?$""",
                         re.M)
    if section not in parts:
        parts[section] = f"\n[{section}]\n{key} = {value}\n"
    else:
        body = parts[section]
        m = line_re.search(body)
        if m and m.group(2).lstrip().startswith("[") and "]" not in m.group(2):
            raise ConfigError(f"{dotted} spans several lines — change it with `timelog config edit`")
        if m:
            comment = m.group(3) or ""
            if "FILL IN" in comment:
                comment = ""
            body = body[:m.start()] + m.group(1) + value + comment + body[m.end():]
        else:
            head, _, rest = body.partition("\n")
            body = f"{head}\n{key} = {value}\n{rest}"
        parts[section] = body
    _write_private(path, "".join(parts.values()))
    try:
        load_config(path)
    except ConfigError:
        _write_private(path, old)                           # never leave a broken file
        raise
    return path
