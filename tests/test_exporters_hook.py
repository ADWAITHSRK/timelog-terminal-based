import csv
import io
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from openpyxl import load_workbook

from timelog import exporters, hook
from timelog.exporters import ExportError, guess_format
from timelog.models import BranchSummary, TimelogEntry


def entry(sha: str, day: int, hours: float, author="Ravi Kumar", **kw) -> TimelogEntry:
    base = dict(sha=sha * 8, short_sha=sha, repo="demo", branch="feature", author=author,
                date=datetime(2026, 11, day, 10, tzinfo=timezone.utc), files_changed=1,
                lines_added=3, lines_deleted=1, task_title=f"Task {sha}",
                details="Did | things", category="feature", subtasks=["a"],
                complexity="low", hours=hours, estimate_reason="r")
    return TimelogEntry(**(base | kw))


ENTRIES = [entry("aaaaaaa", 18, 2.5), entry("bbbbbbb", 18, 1, author="Anu"),
           entry("ccccccc", 19, 0.75, edited=True)]
SUMMARY = BranchSummary(summary="Adds login.", completed=["x"], pending=["y"], next_steps=["z"])


def test_guess_format():
    assert guess_format(None, None) == "table"
    assert guess_format(Path("a.XLSX"), None) == "xlsx"
    assert guess_format(Path("a.markdown"), None) == "md"
    assert guess_format(Path("a.xlsx"), "csv") == "csv"
    with pytest.raises(ExportError):
        guess_format(Path("a.txt"), None)
    with pytest.raises(ExportError):
        guess_format(None, "pdf")


def test_csv():
    rows = list(csv.DictReader(io.StringIO(exporters.to_csv(ENTRIES))))
    assert rows[0]["commit"] == "aaaaaaa" and rows[0]["hours"] == "2.5"
    assert rows[2]["edited"] == "yes"
    assert rows[-1]["task"] == "TOTAL" and rows[-1]["hours"] == "4.25"


def test_markdown():
    md = exporters.to_markdown(ENTRIES, "Timesheet — feature", SUMMARY)
    assert "| **TOTAL** | | **4.25** |" in md
    assert "## Pending\n\n- y" in md


def test_xlsx(tmp_path):
    out = tmp_path / "t.xlsx"
    exporters.to_xlsx(ENTRIES, out, "Timesheet — feature", SUMMARY)
    wb = load_workbook(out)
    assert wb.sheetnames == ["Timesheet", "Daily Total", "Branch Summary"]
    ts = wb["Timesheet"]
    assert ts["A1"].value == "Date" and ts["A1"].font.bold
    assert ts.freeze_panes == "A2" and ts.auto_filter.ref == "A1:L4"
    assert ts["J5"].value == "=SUM(J2:J4)" and ts["F5"].value == "TOTAL"
    dt = wb["Daily Total"]
    assert [c.value for c in dt[1]] == ["Date", "Anu", "Ravi Kumar", "Total"]
    assert [dt["B2"].value, dt["C2"].value] == [1, 2.5]
    assert dt["D2"].value == "=SUM(B2:C2)"
    bs = wb["Branch Summary"]
    assert bs["B4"].value == "Adds login."


def test_write_dispatch(tmp_path):
    assert exporters.write(ENTRIES, "csv", None, "t").startswith("date,")
    exporters.write(ENTRIES, "md", tmp_path / "x.md", "t")
    assert (tmp_path / "x.md").read_text().startswith("# t")
    with pytest.raises(ExportError, match="needs a file"):
        exporters.write(ENTRIES, "xlsx", None, "t")


# ------------------------------------------------------------------ hook
def test_hook_install_fresh(repo):
    p = hook.install(repo.path, python="/opt/py/bin/python")
    text = p.read_text()
    assert p == repo.path / ".git" / "hooks" / "post-commit"
    assert text.startswith("#!/bin/sh\n# >>> timelog >>>")
    assert "/opt/py/bin/python -m timelog commit" in text and "--queue-on-fail" in text
    assert os.access(p, os.X_OK)
    assert hook.is_installed(repo.path)
    hook.install(repo.path)                                # idempotent
    assert p.read_text().count(hook.BEGIN) == 1
    assert hook.uninstall(repo.path) and not p.exists()
    assert not hook.uninstall(repo.path)


def test_hook_keeps_existing_content(repo):
    p = repo.path / ".git" / "hooks" / "post-commit"
    p.write_text("#!/bin/bash\necho mine\nexit 0\n")
    hook.install(repo.path)
    lines = p.read_text().splitlines()
    assert lines[0] == "#!/bin/bash" and lines[1] == hook.BEGIN
    assert "echo mine" in lines and lines[-1] == "exit 0"
    hook.uninstall(repo.path)
    assert p.read_text() == "#!/bin/bash\necho mine\nexit 0\n"


def test_hook_script_is_valid_sh(repo):
    p = hook.install(repo.path, python="/nonexistent/python")
    r = subprocess.run(["sh", "-n", str(p)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
