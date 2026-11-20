"""Command-line interface."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.syntax import Syntax
from rich.table import Table

from . import __version__
from .config import ConfigError, default_config_path, load_config, write_sample_config
from .git_reader import GitError, current_branch, get_commit, repo_name

app = typer.Typer(help="Turn Git commits into timesheet entries using your local LLM.",
                  no_args_is_help=True, add_completion=False)
console = Console()
err = Console(stderr=True)

RepoOpt = typer.Option(Path("."), "--repo", "-C", help="Path to the Git repository.")


def fail(msg: str, code: int = 1) -> None:
    err.print(f"[bold red]Error:[/] {msg}")
    raise typer.Exit(code)


def _version(value: bool) -> None:
    if value:
        console.print(f"timelog {__version__}")
        raise typer.Exit()


@app.callback()
def main(version: bool = typer.Option(False, "--version", "-V", callback=_version,
                                      is_eager=True, help="Show version and exit.")) -> None:
    """Turn Git commits into timesheet entries using your local LLM."""


@app.command()
def show(ref: str = typer.Argument("HEAD", help="Commit ID, branch or HEAD."),
         repo: Path = RepoOpt,
         diff: bool = typer.Option(True, "--diff/--no-diff", help="Print the diff."),
         as_json: bool = typer.Option(False, "--json", help="Print raw JSON.")) -> None:
    """(debug) Show what timelog reads from a commit — no LLM call."""
    try:
        cfg = load_config()
        c = get_commit(ref, repo, cfg.git.ignore_files)
        branch, name = current_branch(repo), repo_name(repo)
    except (GitError, ConfigError) as e:
        fail(str(e))

    if as_json:
        console.print_json(c.model_dump_json())
        return

    head = Table.grid(padding=(0, 2))
    head.add_column(style="bold cyan")
    head.add_column()
    head.add_row("Repo", f"{name}  (branch: {branch or 'detached HEAD'})")
    head.add_row("Commit", f"{c.short_sha}  ({c.author} <{c.email}>, {c.date:%Y-%m-%d %H:%M})")
    if c.is_merge:
        head.add_row("Type", "merge commit (diff vs first parent)")
    head.add_row("Message", c.message)
    head.add_row("Changes", f"{len(c.files)} files, [green]+{c.lines_added}[/] / [red]-{c.lines_deleted}[/]")
    console.print(head)

    files = Table(show_edge=False, header_style="bold")
    files.add_column("+", justify="right", style="green")
    files.add_column("-", justify="right", style="red")
    files.add_column("File")
    files.add_column("Note", style="dim")
    for f in c.file_changes:
        notes = [n for n, on in (("binary", f.binary), ("ignored", f.ignored)) if on]
        name_txt = f"{f.old_path} → {f.path}" if f.old_path else f.path
        files.add_row("-" if f.binary else str(f.added), "-" if f.binary else str(f.deleted),
                      name_txt, ", ".join(notes))
    console.print(files)

    if diff:
        console.print(f"\n[bold]Diff[/] [dim]({len(c.diff)} chars, ignored files removed)[/]")
        console.print(Syntax(c.diff or "(empty)", "diff", theme="ansi_dark", word_wrap=True))


config_app = typer.Typer(help="Show or create the config file.", invoke_without_command=True)
app.add_typer(config_app, name="config")


@config_app.callback()
def config_show(ctx: typer.Context) -> None:
    """Show the active settings and whether the API key is set."""
    if ctx.invoked_subcommand:
        return
    path = default_config_path()
    try:
        cfg = load_config(path)
    except ConfigError as e:
        fail(str(e))
    console.print(f"[bold]Config file:[/] {path} "
                  f"{'' if path.exists() else '[yellow](not found — using defaults)[/]'}")
    for section, model in (("llm", cfg.llm), ("git", cfg.git)):
        console.print(f"\n[bold cyan]\\[{section}][/]")
        for k, v in model.model_dump().items():
            console.print(f"  {k} = {v!r}")
    key_env = cfg.llm.api_key_env
    status = "[green]set[/]" if cfg.llm.has_api_key() else f"[red]NOT SET[/] — export {key_env}=..."
    console.print(f"\n[bold]API key[/] ({key_env}): {status}")


@config_app.command("init")
def config_init() -> None:
    """Write a starter config file."""
    try:
        path = write_sample_config()
    except ConfigError as e:
        fail(str(e))
    console.print(f"Wrote {path}")


if __name__ == "__main__":
    app()
