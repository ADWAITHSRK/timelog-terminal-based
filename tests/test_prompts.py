from timelog.config import DEFAULT_IGNORE
from timelog.git_reader import get_commit
from timelog.prompts import build_commit_prompt, shorten_diff


def _file_diff(name: str, n: int) -> str:
    body = "\n".join(f"+line {i}" for i in range(n))
    return f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -0,0 +1,{n} @@\n{body}\n"


def test_short_diff_unchanged():
    d = _file_diff("a.py", 5)
    assert shorten_diff(d, 10_000) == d


def test_long_diff_keeps_head_of_each_file():
    d = _file_diff("a.py", 300) + _file_diff("b.py", 10)
    out = shorten_diff(d, 2000)
    assert "diff --git a/a.py" in out and "diff --git a/b.py" in out
    assert "... (224 more lines in this file)" in out       # 304 lines - 80 kept
    assert "+line 9" in out                                  # b.py kept whole


def test_hard_cut_as_last_resort():
    d = "".join(_file_diff(f"f{i}.py", 70) for i in range(50))
    out = shorten_diff(d, 3000)
    assert len(out) < 3100 and out.endswith("(diff truncated; see file list for full size)")


def test_commit_prompt_lists_all_files_with_counts(repo):
    c = get_commit(repo.shas["c2"], repo.path, DEFAULT_IGNORE)
    p = build_commit_prompt(c, "demo-repo", "feature", 24000)
    assert "Branch: feature" in p
    assert "Files changed (2, +55 / -0)" in p
    assert "- poetry.lock (+50 -0) [ignored]" in p
    assert "- tests/test_app.py (+5 -0)" in p
    assert "Add login tests\n\nAlso pin dependencies." in p


def test_commit_prompt_marks_renames_and_binaries(repo):
    c3 = get_commit(repo.shas["c3"], repo.path, DEFAULT_IGNORE)
    assert "utils.py -> helpers.py" in build_commit_prompt(c3, "r", None, 24000)
    c4 = get_commit(repo.shas["c4"], repo.path, DEFAULT_IGNORE)
    p = build_commit_prompt(c4, "r", None, 24000)
    assert "static/logo.png (binary) [ignored]" in p
    assert "Branch: (detached)" in p
    assert "do-not-send" not in p
