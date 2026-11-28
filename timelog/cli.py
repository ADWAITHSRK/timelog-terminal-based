"""Command-line interface."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn
from rich.syntax import Syntax
from rich.table import Table

from . import __version__
from . import exporters
from . import hook as hooks
from . import sources
from .config import (PLACEHOLDER, SECRET_FIELDS, Config, ConfigError, config_problems,
                     default_config_path, load_config, set_value, upgrade_config,
                     write_sample_config)
from .exporters import ExportError
from .git_reader import (GitError, current_branch, get_commit, git_email, git_setting,
                         repo_name, resolve_commit)
from .gitlab import GitLab, GitLabError
from .llm import LLM, LLMUnavailableError
from .models import Category, TimelogEntry
from .service import RunResult, Timelog
from .sources import SourceError
from .store import Store, default_db_path

app = typer.Typer(help="Turn Git commits into timesheet entries using your local LLM.",
                  no_args_is_help=True, add_completion=False)
console = Console()
err = Console(stderr=True)

EXIT_ERROR = 1
EXIT_LLM_DOWN = 3

# ------------------------------------------------------------------ options
RepoOpt = typer.Option(Path("."), "--repo", "-C", help="Path to the Git repository.")
RefreshOpt = typer.Option(False, "--refresh", help="Ignore saved results and ask the LLM again.")
ForceOpt = typer.Option(False, "--force",
                        help="With --refresh: also overwrite entries you edited by hand.")
JsonOpt = typer.Option(False, "--json", help="Print JSON (same as --format json).")
FormatOpt = typer.Option(None, "--format", "-f",
                         help="table | csv | xlsx | md | json (default: from -o, else table).")
OutputOpt = typer.Option(None, "--output", "-o", help="Write to this file.")


def fail(msg: str, code: int = EXIT_ERROR) -> None:
    err.print(f"[bold red]Error:[/] {escape(msg)}")
    raise typer.Exit(code)


@contextmanager
def handled() -> Iterator[None]:
    """Turn known errors into a clean message and exit code."""
    try:
        yield
    except LLMUnavailableError as e:
        fail(f"{e}\nCheck llm.base_url / llm.model (`timelog config`) and try `timelog ping`.",
             EXIT_LLM_DOWN)
    except GitLabError as e:
        fail(f"{e}\n(`timelog day --commits local` skips GitLab.)")
    except (GitError, ConfigError, ExportError) as e:
        fail(str(e))


# ------------------------------------------------------------------ factories (patched in tests)
def make_llm(cfg: Config) -> LLM:
    return LLM(cfg.llm)


def make_gitlab(cfg: Config) -> GitLab:
    return GitLab(cfg.gitlab)


def open_store() -> Store:
    return Store()


def make_service(cfg: Config, store: Store) -> Timelog:
    return Timelog(cfg, store, llm_factory=lambda: make_llm(cfg))


def _version(value: bool) -> None:
    if value:
        console.print(f"timelog {__version__}")
        raise typer.Exit()


@app.callback()
def main(version: bool = typer.Option(False, "--version", "-V", callback=_version,
                                      is_eager=True, help="Show version and exit.")) -> None:
    """Turn Git commits into timesheet entries using your local LLM."""


# ------------------------------------------------------------------ helpers
def _emit(entries: list[TimelogEntry], title: str, summary, fmt: str | None,
          output: Path | None, as_json: bool, extra: dict | None = None) -> None:
    fmt = "json" if as_json else exporters.guess_format(output, fmt)
    if fmt == "json" and not output:
        console.print_json(exporters.to_json(entries, title, summary, **(extra or {})))
        return
    text = exporters.write(entries, fmt, output, title, summary, console=console)
    if text is not None:
        console.out(text, end="", highlight=False)
    elif output:
        err.print(f"[green]Saved[/] {output} ({len(entries)} entries, "
                  f"{exporters.total(entries):g} h)")


def _report_run(res: RunResult) -> None:
    for w in res.warnings:
        err.print(f"[yellow]Warning:[/] {escape(w)}")
    if res.failed:
        err.print(f"[red]{len(res.failed)} commit(s) failed:[/]")
        for sha, why in res.failed[:20]:
            err.print(f"  {sha[:7]}  {why.splitlines()[0]}")
        if len(res.failed) > 20:
            err.print(f"  ... and {len(res.failed) - 20} more")


def _run_with_progress(fn, quiet: bool = False) -> RunResult:
    if quiet or not err.is_terminal:
        return fn(None)
    with Progress(TextColumn("[cyan]{task.description}"), BarColumn(), MofNCompleteColumn(),
                  console=err, transient=True) as prog:
        task = prog.add_task("Logging commits", total=None)

        def tick(done: int, total: int, sha: str) -> None:
            prog.update(task, completed=done, total=total, description=f"Logged {sha}")
        return fn(tick)


# ------------------------------------------------------------------ ping
@app.command()
def ping() -> None:
    """Test the connection to the LLM."""
    with handled():
        cfg = load_config()
        console.print(f"Connecting to [bold]{cfg.llm.base_url}[/] (model: {cfg.llm.model}) ...")
        start = datetime.now()
        reply = make_llm(cfg).ping()
        secs = (datetime.now() - start).total_seconds()
    console.print(f"[green]OK[/] in {secs:.1f}s — model replied: {reply[:200]!r}")


@app.command()
def models() -> None:
    """List the model names the LLM server offers (for llm.model in the config)."""
    with handled():
        cfg = load_config()
        names = make_llm(cfg).list_models()
    if not names:
        console.print("[yellow]The server returned no models.[/]")
    for n in names:
        mark = "  [green]← configured[/]" if n == cfg.llm.model else ""
        console.print(f"{n}{mark}")
    if names and cfg.llm.model not in names:
        err.print(f"[yellow]Configured model '{cfg.llm.model}' is not in this list — "
                  "set llm.model to one of the names above.[/]")


# ------------------------------------------------------------------ commit
@app.command()
def commit(ref: str = typer.Argument("HEAD", help="Commit ID, branch name or HEAD."),
           repo: Path = RepoOpt, refresh: bool = RefreshOpt, force: bool = ForceOpt,
           as_json: bool = JsonOpt, fmt: Optional[str] = FormatOpt,
           output: Optional[Path] = OutputOpt,
           quiet: bool = typer.Option(False, "--quiet", "-q", help="No output (for hooks)."),
           queue_on_fail: bool = typer.Option(
               False, "--queue-on-fail",
               help="If the LLM is unreachable, queue the commit for `timelog sync`.")) -> None:
    """Timelog entry for one commit."""
    with handled():
        cfg = load_config()
        with open_store() as store:
            svc = make_service(cfg, store)
            try:
                entry, cached = svc.commit(ref, repo, refresh=refresh, force=force)
            except (LLMUnavailableError, ConfigError):
                if not queue_on_fail:
                    raise
                store.queue(resolve_commit(ref, repo), repo)
                if not quiet:
                    err.print("[yellow]LLM unavailable — commit queued. Run `timelog sync` later.[/]")
                return
        if quiet:
            return
        if as_json or fmt or output:
            _emit([entry], f"Commit {entry.short_sha}", None, fmt, output, as_json)
            return
        console.print(exporters.entry_panel(entry))
        if cached:
            note = "saved result"
            if refresh and entry.edited:
                note += " (edited by hand — add --force to overwrite)"
            else:
                note += " — use --refresh to ask the LLM again"
            err.print(f"[dim]({note})[/]")


# ------------------------------------------------------------------ branch / range
@app.command()
def branch(name: Optional[str] = typer.Argument(None, help="Branch name (default: current)."),
           base: Optional[str] = typer.Option(None, "--base", "-b",
                                              help="Base branch (default: git.base_branch)."),
           repo: Path = RepoOpt, refresh: bool = RefreshOpt, force: bool = ForceOpt,
           no_summary: bool = typer.Option(False, "--no-summary",
                                           help="Skip the LLM branch summary."),
           as_json: bool = JsonOpt, fmt: Optional[str] = FormatOpt,
           output: Optional[Path] = OutputOpt) -> None:
    """Timesheet for every commit on a branch, plus total hours, summary and plan."""
    with handled():
        cfg = load_config()
        name = name or current_branch(repo)
        if not name:
            fail("HEAD is detached — give the branch name")
        base = base or cfg.git.base_branch
        if name == base:
            fail(f"'{name}' is the base branch — pick another with --base")
        with open_store() as store:
            svc = make_service(cfg, store)
            res = _run_with_progress(lambda p: svc.branch(
                name, base, repo, refresh=refresh, force=force,
                with_summary=not no_summary, progress=p))
        _finish_run(res, f"Timesheet — {name}", fmt, output, as_json,
                    empty=f"No commits on '{name}' that are not on '{base}'.")


@app.command("range")
def range_(spec: str = typer.Argument(..., help="Commit range, e.g. v1.2..HEAD or a1b2c3..d4e5f6."),
           repo: Path = RepoOpt, refresh: bool = RefreshOpt, force: bool = ForceOpt,
           no_summary: bool = typer.Option(False, "--no-summary", help="Skip the LLM summary."),
           as_json: bool = JsonOpt, fmt: Optional[str] = FormatOpt,
           output: Optional[Path] = OutputOpt) -> None:
    """Entries for a range of commits A..B (after A, up to and including B)."""
    with handled():
        cfg = load_config()
        with open_store() as store:
            svc = make_service(cfg, store)
            res = _run_with_progress(lambda p: svc.range(
                spec, repo, refresh=refresh, force=force,
                with_summary=not no_summary, progress=p))
        _finish_run(res, f"Timesheet — {spec}", fmt, output, as_json,
                    empty=f"No commits in {spec}.")


def _finish_run(res: RunResult, title: str, fmt, output, as_json, empty: str) -> None:
    if not res.entries and not res.failed:
        err.print(f"[yellow]{empty}[/]")
        return
    _emit(res.entries, title, res.summary, fmt, output, as_json,
          extra={"failed": [s for s, _ in res.failed]})
    _report_run(res)
    if res.failed:
        llm_down = any(w.startswith("LLM unavailable") for w in res.warnings)
        raise typer.Exit(EXIT_LLM_DOWN if llm_down else EXIT_ERROR)


# ------------------------------------------------------------------ edit
@app.command()
def edit(ref: str = typer.Argument(..., help="Commit ID (short SHA is fine)."),
         hours: Optional[float] = typer.Option(None, "--hours", min=0, max=24),
         title: Optional[str] = typer.Option(None, "--title"),
         details: Optional[str] = typer.Option(None, "--details"),
         category: Optional[str] = typer.Option(None, "--category",
                                                help="feature|bugfix|refactor|test|docs|config|devops|other"),
         repo: Path = RepoOpt) -> None:
    """Correct a saved entry by hand. Edited entries survive --refresh."""
    if hours is None and title is None and details is None and category is None:
        fail("Nothing to change — give --hours, --title, --details and/or --category")
    allowed = Category.__args__  # type: ignore[attr-defined]
    if category is not None and category not in allowed:
        fail(f"Unknown category '{category}' — use one of: {', '.join(allowed)}")
    with handled(), open_store() as store:
        sha = _find_saved(store, ref, repo)
        entry = store.update(sha, hours=hours, task_title=title, details=details,
                             category=category)
    console.print(exporters.entry_panel(entry))
    err.print("[green]Saved.[/]")


def _find_saved(store: Store, ref: str, repo: Path) -> str:
    try:
        sha = resolve_commit(ref, repo)
        if store.get(sha):
            return sha
        fail(f"Commit {sha[:7]} has no timelog entry yet — run `timelog commit {ref}` first")
    except GitError:
        pass
    found = store.find(ref)
    if len(found) == 1:
        return found[0].sha
    if len(found) > 1:
        fail(f"'{ref}' matches {len(found)} saved entries — use a longer ID")
    fail(f"Commit '{ref}' not found")
    raise AssertionError


# ------------------------------------------------------------------ export / report
@app.command()
def export(name: Optional[str] = typer.Argument(None, help="Branch name (default: current)."),
           output: Optional[Path] = typer.Option(None, "--output", "-o",
                                                 help="File to write (.xlsx, .csv, .md, .json)."),
           fmt: Optional[str] = FormatOpt,
           base: Optional[str] = typer.Option(None, "--base", "-b"),
           repo: Path = RepoOpt) -> None:
    """Save a branch timesheet from saved results (no LLM calls)."""
    with handled():
        cfg = load_config()
        name = name or current_branch(repo)
        if not name:
            fail("HEAD is detached — give the branch name")
        base = base or cfg.git.base_branch
        with open_store() as store:
            res, missing = make_service(cfg, store).saved_branch(name, base, repo)
        if missing:
            err.print(f"[yellow]Warning:[/] {len(missing)} commit(s) on '{name}' are not logged "
                      f"yet — run `timelog branch {name}` first to include them.")
        if not res.entries:
            fail(f"No saved entries for branch '{name}'")
        _emit(res.entries, f"Timesheet — {name}", res.summary, fmt, output, False)


def _parse_day(s: str | None, name: str) -> date | None:
    if not s:
        return None
    s = s.strip().lower()
    today = date.today()
    if s == "today":
        return today
    if s == "yesterday":
        return today - timedelta(days=1)
    if s.endswith("d") and s[:-1].isdigit():
        return today - timedelta(days=int(s[:-1]))
    try:
        return date.fromisoformat(s)
    except ValueError:
        fail(f"{name}: use YYYY-MM-DD, today, yesterday or Nd (e.g. 7d)")
    raise AssertionError


@app.command()
def report(author: Optional[str] = typer.Option(None, "--author", "-a",
                                                help="Author name (part of it is fine)."),
           since: Optional[str] = typer.Option(None, "--since", help="YYYY-MM-DD, today, 7d ..."),
           until: Optional[str] = typer.Option(None, "--until", help="YYYY-MM-DD (inclusive)."),
           repo_filter: Optional[str] = typer.Option(None, "--repo-name",
                                                     help="Only this repository name."),
           as_json: bool = JsonOpt, fmt: Optional[str] = FormatOpt,
           output: Optional[Path] = OutputOpt) -> None:
    """Personal timesheet across all repos, from saved entries (no LLM calls)."""
    s, u = _parse_day(since, "--since"), _parse_day(until, "--until")
    with handled(), open_store() as store:
        entries = store.list_by_author_dates(author, s, u, repo_filter)
        if not entries:
            err.print("[yellow]No saved entries match.[/]")
            return
        bits = [author or "all authors"]
        if s or u:
            bits.append(f"{s or '…'} to {u or '…'}")
        _emit(entries, "Timesheet — " + ", ".join(bits), None, fmt, output, as_json)


# ------------------------------------------------------------------ day
@app.command()
def day(when: Optional[str] = typer.Argument(
            None, help="The day: YYYY-MM-DD, today, yesterday or Nd (default: today)."),
        commits_from: str = typer.Option(
            "auto", "--commits", help="Where to find your commits: gitlab (every project, via "
                                      "the API), local (cloned repos) or auto (GitLab if "
                                      "GITLAB_TOKEN is set, plus day.repos / -C)."),
        repos: Optional[list[Path]] = typer.Option(
            None, "--repo", "-C", help="Local repository to scan; repeat for several "
                                       "(default: day.repos in the config)."),
        email: Optional[str] = typer.Option(
            None, "--email", "-e", help="Your work Google email, for chat "
                                        "(default: day.email, else git config user.email)."),
        author: Optional[str] = typer.Option(
            None, "--author", "-a", help="Commit author to match (default: day.git_author, "
                                         "else each repo's git config user.email)."),
        google_dir: Optional[Path] = typer.Option(
            None, "--google-dir", help="Folder with credentials.json and the saved "
                                       "meet/chat CSV reports (default: day.google_dir)."),
        source: str = typer.Option("auto", "--source",
                                   help="Chat/meetings: live (Google API), csv (saved "
                                        "reports) or auto (live, else csv)."),
        no_chat: bool = typer.Option(False, "--no-chat", help="Skip Google Chat."),
        no_meet: bool = typer.Option(False, "--no-meet", help="Skip Google Meet meetings."),
        refresh: bool = RefreshOpt, force: bool = ForceOpt,
        as_json: bool = JsonOpt, fmt: Optional[str] = FormatOpt,
        output: Optional[Path] = OutputOpt) -> None:
    """Final timelog for one day: chat + meetings + commits, combined by the LLM.

    Every active day also gets the stand-up / alert-checking allowance (day.standup_hours).
    """
    if source not in sources.MODES:
        fail(f"--source must be one of: {', '.join(sources.MODES)}")
    if commits_from not in ("auto", "gitlab", "local"):
        fail("--commits must be one of: auto, gitlab, local")
    the_day = _parse_day(when or "today", "DAY")
    assert the_day is not None
    with handled():
        cfg = load_config()
        paths = list(repos or [Path(p).expanduser() for p in cfg.day.repos])
        gitlab = None
        if commits_from == "gitlab" or (commits_from == "auto" and cfg.gitlab.has_token()):
            gitlab = make_gitlab(cfg)               # ConfigError if the token is missing
        if commits_from == "gitlab" and not repos:
            paths = []
        elif not paths and gitlab is None:
            paths = [Path(".")]
        who = (email or cfg.day.email or git_email(paths[0] if paths else Path("."))).strip()
        git_author = (author or cfg.day.git_author).strip() or None
        if not who:
            fail("Who are you? Pass --email or set day.email in the config")
        gdir = google_dir or (Path(cfg.day.google_dir).expanduser() if cfg.day.google_dir else None)
        out_fmt = "json" if as_json else exporters.guess_format(output, fmt)

        warnings: list[str] = []
        if commits_from == "auto" and gitlab is None:
            warnings.append(f"{cfg.gitlab.token_env} not set — commits read only from local "
                            f"repos ({', '.join(map(str, paths))})")
        meetings, chat = [], []
        for skip, what, fetch in (
                (no_meet, "Meetings", lambda: sources.fetch_meetings(
                    the_day, gdir, cfg.day.include_unaccepted, source, warnings)),
                (no_chat, "Chat", lambda: sources.fetch_chat(the_day, who, gdir, source, warnings))):
            if skip:
                continue
            if gdir is None:
                warnings.append(f"{what} skipped — set day.google_dir or pass --google-dir")
                continue
            if out_fmt == "table":
                err.print(f"[dim]Reading {what.lower()} for {the_day} ...[/]")
            try:
                rows = fetch()
            except SourceError as e:
                if source == "live":
                    fail(str(e))
                warnings.append(f"{what} skipped — {e}")
                continue
            if what == "Meetings":
                meetings = rows
            else:
                chat = rows

        with open_store() as store:
            svc = make_service(cfg, store)
            my_emails = [who, git_email(Path.home()), *(git_email(p) for p in paths)]
            my_names = [git_setting("user.name", p) for p in (Path.home(), *paths)]
            res = _run_with_progress(lambda p: svc.day_entries(
                the_day, paths, git_author, gitlab=gitlab, extra_emails=my_emails,
                extra_names=my_names,
                refresh=refresh, force=force, progress=p),
                quiet=out_fmt != "table")
            warnings += res.warnings
            res.warnings = []
            _report_run(res)
            timelog = svc.day(the_day, who, res.entries, meetings, chat, warnings)

        text = exporters.write_day(timelog, out_fmt, output, console=console)
        if text is not None:
            console.out(text, end="", highlight=False)
        elif output:
            err.print(f"[green]Saved[/] {output} ({len(timelog.tasks)} tasks, {timelog.total:g} h)")
        for w in timelog.warnings:
            err.print(f"[yellow]Warning:[/] {escape(w)}")
        if res.failed:
            raise typer.Exit(EXIT_ERROR)


# ------------------------------------------------------------------ hook / sync
hook_app = typer.Typer(help="Log every new commit automatically (git post-commit hook).",
                       no_args_is_help=True)
app.add_typer(hook_app, name="hook")


@hook_app.command("install")
def hook_install(repo: Path = RepoOpt) -> None:
    """Add the post-commit hook to this repository."""
    with handled():
        path = hooks.install(repo)
    console.print(f"[green]Installed[/] {path}\nEach new commit is now logged in the background.")


@hook_app.command("uninstall")
def hook_uninstall(repo: Path = RepoOpt) -> None:
    """Remove the post-commit hook (other hook content is kept)."""
    with handled():
        removed = hooks.uninstall(repo)
    console.print("[green]Removed.[/]" if removed else "timelog hook was not installed.")


@hook_app.command("status")
def hook_status(repo: Path = RepoOpt) -> None:
    """Show whether the hook is installed."""
    with handled():
        on, path = hooks.is_installed(repo), hooks.hook_path(repo)
    console.print(f"{'[green]installed[/]' if on else '[yellow]not installed[/]'}  ({path})")


@app.command()
def sync() -> None:
    """Process commits queued while the LLM was offline."""
    with handled():
        cfg = load_config()
        with open_store() as store:
            queue = store.pending()
            if not queue:
                console.print("Queue is empty.")
                return
            svc = make_service(cfg, store)
            done = 0
            for sha, path in queue:
                if not path.is_dir():
                    err.print(f"[yellow]Dropping {sha[:7]}: repo {path} no longer exists[/]")
                    store.dequeue(sha, path)
                    continue
                try:
                    entry, _ = svc.commit(sha, path)
                except GitError as e:
                    err.print(f"[yellow]Dropping {sha[:7]}: {e}[/]")
                    store.dequeue(sha, path)
                    continue
                store.dequeue(sha, path)
                done += 1
                console.print(f"[green]✓[/] {entry.short_sha}  {entry.task_title}  "
                              f"({entry.hours:g} h)")
            left = len(store.pending())
    console.print(f"Logged {done} queued commit(s); {left} left in the queue.")


# ------------------------------------------------------------------ show (debug)
@app.command()
def show(ref: str = typer.Argument("HEAD", help="Commit ID, branch or HEAD."),
         repo: Path = RepoOpt,
         diff: bool = typer.Option(True, "--diff/--no-diff", help="Print the diff."),
         as_json: bool = typer.Option(False, "--json", help="Print raw JSON.")) -> None:
    """(debug) Show what timelog reads from a commit — no LLM call."""
    try:
        cfg = load_config()
        c = get_commit(ref, repo, cfg.git.ignore_files)
        branch_name, name = current_branch(repo), repo_name(repo)
    except (GitError, ConfigError) as e:
        fail(str(e))

    if as_json:
        console.print_json(c.model_dump_json())
        return

    head = Table.grid(padding=(0, 2))
    head.add_column(style="bold cyan")
    head.add_column()
    head.add_row("Repo", f"{name}  (branch: {branch_name or 'detached HEAD'})")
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


# ------------------------------------------------------------------ config
config_app = typer.Typer(help="Show, create or edit the settings file.", invoke_without_command=True)
app.add_typer(config_app, name="config")


def _shown(key: str, value):
    if key in SECRET_FIELDS:
        v = str(value).strip()
        return "(hidden)" if v and not v.startswith(PLACEHOLDER) else (v or "")
    return value


@config_app.callback()
def config_show(ctx: typer.Context) -> None:
    """Show the active settings (secrets hidden) and whether the keys are set."""
    if ctx.invoked_subcommand:
        return
    path = default_config_path()
    try:
        cfg = load_config(path)
    except ConfigError as e:
        fail(str(e))
    console.print(f"[bold]Config file:[/] {path} "
                  f"{'' if path.exists() else '[yellow](not found — using defaults)[/]'}")
    console.print(f"[bold]Database:[/]    {default_db_path()}")
    for section, model in (("llm", cfg.llm), ("git", cfg.git), ("gitlab", cfg.gitlab),
                           ("day", cfg.day)):
        console.print(f"\n[bold cyan]\\[{section}][/]")
        for k, v in model.model_dump().items():
            console.print(f"  {k} = {_shown(k, v)!r}")
    key_env = cfg.llm.api_key_env
    if cfg.llm.has_api_key():
        status = "[green]set[/]" if (cfg.llm.api_key or key_env) else "[green]not needed[/]"
    else:
        status = f"[red]NOT SET[/] — put it in llm.api_key or export {key_env}=..."
    console.print(f"\n[bold]API key[/] ({key_env or '-'}): {status}")
    console.print(f"[bold]GitLab token[/] ({cfg.gitlab.token_env or '-'}): "
                  + ("[green]set[/]" if cfg.gitlab.has_token() else
                     "[yellow]not set[/] — `timelog day` reads local repos only"))


@config_app.command("init")
def config_init(
        upgrade: bool = typer.Option(False, "--upgrade",
                                     help="File exists: add the sections it is missing."),
        llm_url: Optional[str] = typer.Option(None, "--llm-url", help="Pre-fill llm.base_url."),
        model: Optional[str] = typer.Option(None, "--model", help="Pre-fill llm.model."),
        gitlab_url: Optional[str] = typer.Option(None, "--gitlab-url", help="Pre-fill gitlab.url."),
        email: Optional[str] = typer.Option(None, "--email", help="Pre-fill day.email."),
        google_dir: Optional[str] = typer.Option(None, "--google-dir",
                                                 help="Pre-fill day.google_dir.")) -> None:
    """Write the settings file (or add missing sections with --upgrade)."""
    values = dict(base_url=llm_url, model=model, gitlab_url=gitlab_url, email=email,
                  google_dir=google_dir)
    try:
        if upgrade:
            path, added, filled = upgrade_config(**values)
            done = ([f"added sections {', '.join(added)}"] if added else []) + \
                   ([f"filled {', '.join(filled)}"] if filled else [])
            console.print(f"{path}: {'; '.join(done) or 'nothing to change'}")
        else:
            path = write_sample_config(**values)
            console.print(f"Wrote {path}")
    except ConfigError as e:
        fail(str(e))
    console.print("Fill in the lines marked [bold]<-- FILL IN[/] (`timelog config edit`), "
                  "then run [bold]timelog doctor[/].")


@config_app.command("set")
def config_set(key: str = typer.Argument(..., help="Setting, e.g. gitlab.token, day.email, llm.model."),
               value: Optional[str] = typer.Argument(
                   None, help="New value (omit to be asked; secrets are typed hidden).")) -> None:
    """Change one setting, e.g.  timelog config set day.email you@company.com"""
    if value is None:
        value = typer.prompt(key, hide_input=key.rpartition(".")[2] in SECRET_FIELDS)
    try:
        path = set_value(key, value.strip())
    except ConfigError as e:
        fail(str(e))
    shown = "(hidden)" if key.rpartition(".")[2] in SECRET_FIELDS else value.strip()
    console.print(f"[green]Set[/] {key} = {escape(shown)}  ({path})")


@config_app.command("edit")
def config_edit() -> None:
    """Open the settings file in your editor ($EDITOR, else nano/vim)."""
    path = default_config_path()
    if not path.exists():
        fail(f"{path} does not exist — run `timelog config init` first")
    typer.edit(filename=str(path))
    try:
        load_config(path)
    except ConfigError as e:
        fail(f"{e}\nFix it with `timelog config edit`.")
    console.print("[green]Saved.[/] Check it with [bold]timelog doctor[/].")


# ------------------------------------------------------------------ doctor
@app.command()
def doctor(google: bool = typer.Option(True, "--google/--no-google",
                                       help="Check the Google sign-in (opens a browser the "
                                            "first time).")) -> None:
    """Check every setting and connection `timelog day` needs, and say how to fix problems."""
    bad = 0

    def row(level: str, what: str, msg: str) -> None:
        nonlocal bad
        mark = {"ok": "[green]✓[/]", "warn": "[yellow]![/]", "fail": "[red]✗[/]"}[level]
        bad += level == "fail"
        console.print(f" {mark} [bold]{what:<12}[/] {escape(msg)}")

    path = default_config_path()
    if not path.exists():
        row("fail", "Settings", f"{path} not found — run: timelog config init")
        raise typer.Exit(EXIT_ERROR)
    try:
        cfg = load_config(path)
    except ConfigError as e:
        row("fail", "Settings", str(e))
        raise typer.Exit(EXIT_ERROR)
    problems = config_problems(path)
    row("fail" if problems else "ok", "Settings", str(path))
    for p in problems:
        row("fail", "", p)

    # LLM
    if not cfg.llm.has_api_key():
        row("fail", "LLM", f"no key — set llm.api_key in the settings or export {cfg.llm.api_key_env}")
    else:
        try:
            llm = make_llm(cfg)
            names = llm.list_models()
            if cfg.llm.model not in names:
                row("fail", "LLM", f"model '{cfg.llm.model}' not on {cfg.llm.base_url} — set "
                                   f"llm.model to one of: {', '.join(names) or '(none)'}")
            else:
                start = datetime.now()
                llm.ping()
                row("ok", "LLM", f"{cfg.llm.model} at {cfg.llm.base_url} answered in "
                                 f"{(datetime.now() - start).total_seconds():.1f}s")
        except (LLMUnavailableError, ConfigError) as e:
            row("fail", "LLM", f"{e} — on the office network / VPN?")

    # Commits
    emails = [e for e in (cfg.day.email, cfg.day.git_author, git_email(Path.home())) if e]
    if cfg.gitlab.has_token():
        try:
            gl = make_gitlab(cfg)
            me = gl.me(emails, [git_setting("user.name", Path.home())])
            row("ok", "GitLab", f"{cfg.gitlab.url} — signed in as @{me.username}; commits by "
                                f"{', '.join(sorted(me.emails))} or named "
                                f"{', '.join(sorted(me.names))} count as yours")
            info = gl.token_info() or {}
            if info.get("expires_at"):
                left = (date.fromisoformat(info["expires_at"]) - date.today()).days
                new_at = f"{cfg.gitlab.url.rstrip('/')}/-/user_settings/personal_access_tokens"
                if left <= 7:
                    row("warn", "", f"token expires in {left} day(s) ({info['expires_at']}) — "
                                    f"create a new one at {new_at}, then: timelog config set gitlab.token")
                else:
                    row("ok", "", f"token valid until {info['expires_at']}")
            extra = sorted(set(info.get("scopes") or []) - {"read_api", "read_user",
                                                             "read_repository", "self_rotate"})
            if extra:
                row("warn", "", f"token can also do {', '.join(extra)} — timelog only needs "
                                "read_api; a read-only token is safer")
        except (GitLabError, ConfigError) as e:
            row("fail", "GitLab", f"{e} (url: {cfg.gitlab.url})")
    else:
        row("warn", "GitLab", "no token — only local repos in day.repos are read. Set "
                              "gitlab.token to find commits in every project")
    for r in cfg.day.repos:
        rp = Path(r).expanduser()
        try:
            row("ok", "Local repo", f"{repo_name(rp)} ({rp})")
        except GitError as e:
            row("fail", "Local repo", f"{rp}: {e}")
    if not cfg.gitlab.has_token() and not cfg.day.repos:
        row("warn", "Commits", "no GitLab token and no day.repos — only the current folder's "
                               "repo will be read")

    # Chat + meetings
    if not cfg.day.email or cfg.day.email.startswith(PLACEHOLDER):
        row("fail", "Email", "day.email not set — needed to find your chat messages")
    else:
        row("ok", "Email", cfg.day.email)
    if not cfg.day.google_dir:
        row("warn", "Google", "day.google_dir not set — chat and meetings will be skipped")
    elif not google:
        row("warn", "Google", "sign-in not checked (--no-google)")
    else:
        gdir = Path(cfg.day.google_dir).expanduser()
        if not (gdir / "credentials.json").exists():
            row("fail", "Google", f"no credentials.json in {gdir}")
        else:
            for what, check in (("Calendar", sources.check_calendar), ("Chat", sources.check_chat)):
                try:
                    row("ok", what, check(gdir))
                except SourceError as e:
                    row("fail", what, str(e))

    console.print()
    if bad:
        console.print(f"[red]{bad} problem(s).[/] Fix them in {path} (`timelog config edit`) "
                      "and run `timelog doctor` again.")
        raise typer.Exit(EXIT_ERROR)
    console.print("[green]All set.[/] Daily use:  [bold]timelog day[/]   "
                  "(or `timelog day yesterday -o day.md`)")


if __name__ == "__main__":
    app()
