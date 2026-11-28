"""Render or save entries: rich table / CSV / Excel / Markdown / JSON."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path

from rich.console import Console, Group
from rich.table import Table
from rich.text import Text

from .models import BranchSummary, DayTimelog, TimelogEntry

FORMATS = ("table", "csv", "xlsx", "md", "json")
CSV_COLUMNS = ["date", "author", "repo", "branch", "commit", "task", "details",
               "category", "complexity", "hours", "edited", "needs_review"]


class ExportError(Exception):
    pass


def total(entries: list[TimelogEntry]) -> float:
    return round(sum(e.hours for e in entries), 2)


def guess_format(output: Path | None, fmt: str | None) -> str:
    if fmt:
        if fmt not in FORMATS:
            raise ExportError(f"Unknown format '{fmt}' — use one of: {', '.join(FORMATS)}")
        return fmt
    if output:
        ext = output.suffix.lower().lstrip(".")
        ext = {"markdown": "md", "xls": "xlsx"}.get(ext, ext)
        if ext in FORMATS and ext != "table":
            return ext
        raise ExportError(f"Cannot tell the format from '{output.name}' — add --format")
    return "table"


def _row(e: TimelogEntry) -> dict:
    return {"date": f"{e.date:%Y-%m-%d}", "author": e.author, "repo": e.repo,
            "branch": e.branch or "", "commit": e.short_sha, "task": e.task_title,
            "details": e.details, "category": e.category, "complexity": e.complexity,
            "hours": e.hours, "edited": "yes" if e.edited else "",
            "needs_review": "yes" if e.needs_review else ""}


# ---------------------------------------------------------------- terminal
def entry_panel(e: TimelogEntry) -> Table:
    g = Table.grid(padding=(0, 2))
    g.add_column(style="bold cyan", no_wrap=True)
    g.add_column()
    g.add_row("Commit", f"{e.short_sha}  ({e.author}, {e.date:%Y-%m-%d %H:%M})")
    g.add_row("Repo", f"{e.repo}" + (f"  (branch: {e.branch})" if e.branch else ""))
    g.add_row("Task", Text(e.task_title, style="bold"))
    g.add_row("Category", e.category)
    g.add_row("Details", e.details)
    if e.subtasks:
        g.add_row("Subtasks", "\n".join(f"• {s}" for s in e.subtasks))
    g.add_row("Changes", f"{e.files_changed} files, [green]+{e.lines_added}[/] / [red]-{e.lines_deleted}[/]")
    flags = []
    if e.edited:
        flags.append("[yellow]edited by hand[/]")
    if e.needs_review:
        flags.append("[red]needs review (LLM fallback)[/]")
    g.add_row("Time", f"[bold green]{e.hours:g} hours[/]  (complexity: {e.complexity})"
              + ("  " + ", ".join(flags) if flags else ""))
    g.add_row("Why", Text(e.estimate_reason, style="dim"))
    return g


def timesheet_table(entries: list[TimelogEntry], title: str) -> Table:
    t = Table(title=title, show_footer=True, header_style="bold")
    t.add_column("Date", footer="", no_wrap=True)
    t.add_column("Commit", footer="", no_wrap=True, style="cyan")
    t.add_column("Task", footer="TOTAL")
    t.add_column("Category", footer="")
    t.add_column("Hours", footer=f"{total(entries):.2f}", justify="right")
    for e in entries:
        mark = "*" if e.edited else ("!" if e.needs_review else "")
        t.add_row(f"{e.date:%Y-%m-%d}", e.short_sha, e.task_title, e.category,
                  f"{e.hours:.2f}{mark}")
    return t


def summary_block(s: BranchSummary | None) -> Group | Text:
    if s is None:
        return Text("")
    parts = [Text.assemble(("\nSummary:   ", "bold"), s.summary)]
    for label, items in (("Completed", s.completed), ("Pending", s.pending),
                         ("Next", s.next_steps)):
        if items:
            parts.append(Text.assemble((f"{label + ':':<11}", "bold"), "; ".join(items)))
    return Group(*parts)


def print_timesheet(console: Console, entries: list[TimelogEntry], title: str,
                    summary: BranchSummary | None) -> None:
    console.print(timesheet_table(entries, title))
    if any(e.edited or e.needs_review for e in entries):
        console.print("[dim]* edited by hand   ! LLM fallback, needs review (timelog edit)[/]")
    console.print(summary_block(summary))


# ---------------------------------------------------------------- text formats
def to_csv(entries: list[TimelogEntry]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    for e in entries:
        w.writerow(_row(e))
    w.writerow({"task": "TOTAL", "hours": total(entries)})
    return buf.getvalue()


def _md_cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def to_markdown(entries: list[TimelogEntry], title: str,
                summary: BranchSummary | None = None) -> str:
    out = [f"# {title}", "",
           "| Date | Commit | Author | Task | Category | Hours |",
           "|---|---|---|---|---|---:|"]
    for e in entries:
        out.append(f"| {e.date:%Y-%m-%d} | `{e.short_sha}` | {_md_cell(e.author)} | "
                   f"{_md_cell(e.task_title)} | {e.category} | {e.hours:.2f} |")
    out.append(f"| | | | **TOTAL** | | **{total(entries):.2f}** |")
    if summary:
        out += ["", "## Summary", "", summary.summary]
        for head, items in (("Completed", summary.completed), ("Pending", summary.pending),
                            ("Next steps", summary.next_steps)):
            if items:
                out += ["", f"## {head}", ""] + [f"- {i}" for i in items]
    out += ["", "## Details", ""]
    for e in entries:
        out.append(f"### {e.task_title} (`{e.short_sha}`, {e.hours:g} h)")
        out += ["", e.details, ""]
        out += [f"- {s}" for s in e.subtasks]
        if e.subtasks:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_json(entries: list[TimelogEntry], title: str,
            summary: BranchSummary | None = None, **extra) -> str:
    data = {"title": title, "total_hours": total(entries),
            "entries": [json.loads(e.model_dump_json()) for e in entries],
            "summary": summary.model_dump() if summary else None, **extra}
    return json.dumps(data, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- Excel
def to_xlsx(entries: list[TimelogEntry], path: Path, title: str,
            summary: BranchSummary | None = None) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDEBF7")
    wb = Workbook()

    # --- Timesheet
    ws = wb.active
    ws.title = "Timesheet"
    cols = ["Date", "Author", "Repo", "Branch", "Commit", "Task", "Details",
            "Category", "Complexity", "Hours", "Edited", "Needs review"]
    ws.append(cols)
    for e in entries:
        r = _row(e)
        ws.append([e.date.date(), r["author"], r["repo"], r["branch"], r["commit"],
                   r["task"], r["details"], r["category"], r["complexity"], e.hours,
                   r["edited"], r["needs_review"]])
    last = len(entries) + 1
    ws.append([None] * 5 + ["TOTAL"] + [None] * 3 + [f"=SUM(J2:J{last})" if entries else 0])
    for c in ws[1]:
        c.font, c.fill = bold, head_fill
    for c in ws[last + 1]:
        c.font = bold
    for row in ws.iter_rows(min_row=2, max_row=last):
        row[0].number_format = "yyyy-mm-dd"
        row[9].number_format = "0.00"
        row[6].alignment = Alignment(wrap_text=True, vertical="top")
    ws.cell(last + 1, 10).number_format = "0.00"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
    for i, w in enumerate([12, 18, 16, 18, 10, 40, 60, 11, 11, 8, 8, 12], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # --- Daily Total (date × author)
    dt = wb.create_sheet("Daily Total")
    authors = sorted({e.author for e in entries})
    grid: dict = defaultdict(float)
    for e in entries:
        grid[(e.date.date(), e.author)] += e.hours
    dates = sorted({d for d, _ in grid})
    dt.append(["Date", *authors, "Total"])
    for i, d in enumerate(dates, 2):
        end = get_column_letter(len(authors) + 1)
        dt.append([d, *[round(grid.get((d, a), 0), 2) for a in authors],
                   f"=SUM(B{i}:{end}{i})"])
        dt.cell(i, 1).number_format = "yyyy-mm-dd"
    n = len(dates) + 1
    dt.append(["Total", *[f"=SUM({get_column_letter(j)}2:{get_column_letter(j)}{n})"
                          for j in range(2, len(authors) + 3)]])
    for c in dt[1]:
        c.font, c.fill = bold, head_fill
    for c in dt[n + 1]:
        c.font = bold
    dt.freeze_panes = "B2"
    dt.column_dimensions["A"].width = 12
    for j in range(2, len(authors) + 3):
        dt.column_dimensions[get_column_letter(j)].width = 16

    # --- Branch Summary
    bs = wb.create_sheet("Branch Summary")
    bs.append(["Timesheet", title])
    bs.append(["Total hours", "='Timesheet'!J%d" % (last + 1)])
    bs.append(["Commits", len(entries)])
    if summary:
        bs.append(["Summary", summary.summary])
        for head, items in (("Completed", summary.completed), ("Pending", summary.pending),
                            ("Next steps", summary.next_steps)):
            bs.append([head, "\n".join(f"• {i}" for i in items)])
    for row in bs.iter_rows():
        row[0].font = bold
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    bs.column_dimensions["A"].width = 14
    bs.column_dimensions["B"].width = 90

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


# ---------------------------------------------------------------- dispatcher
def write(entries: list[TimelogEntry], fmt: str, output: Path | None, title: str,
          summary: BranchSummary | None = None, console: Console | None = None) -> str | None:
    """Write to `output`, or return text for stdout. Table format prints directly."""
    if fmt == "table":
        if output:
            raise ExportError("Table format is for the terminal — use csv, xlsx, md or json with -o")
        print_timesheet(console or Console(), entries, title, summary)
        return None
    if fmt == "xlsx":
        if not output:
            raise ExportError("Excel output needs a file: add -o FILE.xlsx")
        to_xlsx(entries, output, title, summary)
        return None
    text = {"csv": lambda: to_csv(entries),
            "md": lambda: to_markdown(entries, title, summary),
            "json": lambda: to_json(entries, title, summary)}[fmt]()
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        # BOM for CSV so Excel opens non-ASCII names correctly
        output.write_text(text, encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="")
        return None
    return text


# ---------------------------------------------------------------- daily timelog
DAY_CSV_COLUMNS = ["date", "task", "details", "source", "hours", "commits"]


def print_day(console: Console, d: DayTimelog) -> None:
    title = f"Timelog — {d.day}" + (f" ({d.email})" if d.email else "")
    if not d.active:
        console.print(f"[yellow]{title}: no commits, meetings or chat messages — not an active day.[/]")
        return
    t = Table(title=title, show_lines=False, header_style="bold")
    t.add_column("#", justify="right", style="dim")
    t.add_column("Task", ratio=3)
    t.add_column("Source", style="cyan", no_wrap=True)
    t.add_column("Hours", justify="right", no_wrap=True)
    t.add_column("Commits", style="dim", ratio=1)
    for i, task in enumerate(d.tasks, 1):
        cell = Text(task.task, style="bold")
        if task.details:
            cell.append("\n" + task.details, style="default")
        t.add_row(str(i), cell, task.source, f"{task.hours:g}", " ".join(task.commits))
    t.add_section()
    t.add_row("", Text("TOTAL", style="bold"), "", Text(f"{d.total:g}", style="bold"), "")
    console.print(t)
    console.print(f"[dim]Inputs: {len(d.commits)} commit(s), {len(d.meetings)} meeting(s), "
                  f"{d.chat_count} chat message(s)[/]")
    if d.summary:
        console.print(f"\n[bold]Summary:[/] {d.summary}")


def day_to_csv(d: DayTimelog) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=DAY_CSV_COLUMNS, lineterminator="\n")
    w.writeheader()
    for t in d.tasks:
        w.writerow({"date": d.day, "task": t.task, "details": t.details, "source": t.source,
                    "hours": t.hours, "commits": " ".join(t.commits)})
    w.writerow({"date": d.day, "task": "TOTAL", "hours": d.total})
    return buf.getvalue()


def day_to_markdown(d: DayTimelog) -> str:
    lines = [f"# Timelog — {d.day}" + (f" ({d.email})" if d.email else ""), ""]
    if not d.active:
        return "\n".join(lines + ["Not an active day (no commits, meetings or chat).", ""])
    lines += ["| # | Task | Details | Source | Hours | Commits |",
              "|---|---|---|---|---:|---|"]
    for i, t in enumerate(d.tasks, 1):
        lines.append(f"| {i} | {_md_cell(t.task)} | {_md_cell(t.details)} | {t.source} | "
                     f"{t.hours:g} | {' '.join(t.commits)} |")
    lines += [f"| | **TOTAL** | | | **{d.total:g}** | |", ""]
    if d.summary:
        lines += ["## Summary", "", d.summary, ""]
    return "\n".join(lines)


def day_to_json(d: DayTimelog) -> str:
    data = d.model_dump(mode="json")
    data["total_hours"] = d.total
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_day(d: DayTimelog, fmt: str, output: Path | None,
              console: Console | None = None) -> str | None:
    """Like `write`, for a daily timelog. Returns text for stdout, or None."""
    if fmt == "table":
        if output:
            raise ExportError("Table format is for the terminal — use csv, md or json with -o")
        print_day(console or Console(), d)
        return None
    if fmt == "xlsx":
        raise ExportError("Excel is not supported for `day` — use csv, md or json")
    text = {"csv": day_to_csv, "md": day_to_markdown, "json": day_to_json}[fmt](d)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="")
        return None
    return text
