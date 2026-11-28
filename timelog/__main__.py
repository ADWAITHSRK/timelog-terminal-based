"""Allow `python -m timelog` (used by the git hook)."""

from .cli import app

app(prog_name="timelog")
