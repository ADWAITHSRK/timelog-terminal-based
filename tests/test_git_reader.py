from pathlib import Path

import pytest

from timelog.config import DEFAULT_IGNORE
from timelog.git_reader import (CommitNotFoundError, GitError, NotARepoError,
                                branch_commits, current_branch, get_commit,
                                is_ignored, range_commits, repo_name)

FEATURE = ["c1", "c2", "c3", "c4", "c5"]


def test_head_commit_details(repo):
    repo.git("checkout", "-q", repo.shas["c5"])
    c = get_commit("HEAD", repo.path, DEFAULT_IGNORE)
    assert c.sha == repo.shas["c5"]
    assert c.sha.startswith(c.short_sha)
    assert c.author == "Ravi Kumar" and c.email == "ravi@example.com"
    assert c.message == "Fix login password check"
    assert c.files == ["app.py"]
    assert (c.lines_added, c.lines_deleted) == (1, 1)
    assert "+    return user == 'admin' and pw == 'secret'" in c.diff
    assert not c.is_merge


def test_multiline_message(repo):
    c = get_commit(repo.shas["c2"], repo.path, DEFAULT_IGNORE)
    assert c.message == "Add login tests\n\nAlso pin dependencies."


def test_ignored_files_listed_but_not_in_diff(repo):
    c = get_commit(repo.shas["c2"], repo.path, DEFAULT_IGNORE)
    assert set(c.files) == {"poetry.lock", "tests/test_app.py"}
    lock = next(f for f in c.file_changes if f.path == "poetry.lock")
    assert lock.ignored and lock.added == 50
    assert c.lines_added == 55            # true size still counted
    assert "poetry.lock" not in c.diff
    assert "tests/test_app.py" in c.diff


def test_secrets_binary_and_build_output_excluded(repo):
    c = get_commit(repo.shas["c4"], repo.path, DEFAULT_IGNORE)
    by_path = {f.path: f for f in c.file_changes}
    assert by_path["static/logo.png"].binary
    for p in (".env", "config/server.key", "static/logo.png", "dist/bundle.js"):
        assert by_path[p].ignored, p
    assert not by_path["config/settings.py"].ignored
    assert "do-not-send" not in c.diff
    assert "BEGIN KEY" not in c.diff
    assert "bundle.js" not in c.diff
    assert "DEBUG = False" in c.diff


def test_secrets_excluded_even_with_empty_config(repo):
    c = get_commit(repo.shas["c4"], repo.path, [])
    assert "do-not-send" not in c.diff
    assert "var x=1" in c.diff            # dist/ not ignored without config


def test_rename(repo):
    c = get_commit(repo.shas["c3"], repo.path, DEFAULT_IGNORE)
    helpers = next(f for f in c.file_changes if f.path == "helpers.py")
    assert helpers.old_path == "utils.py"
    assert (helpers.added, helpers.deleted) == (2, 0)


def test_merge_commit_diff_vs_first_parent(repo):
    c = get_commit(repo.shas["merge"], repo.path, DEFAULT_IGNORE)
    assert c.is_merge
    assert c.files == ["main_only.txt"]
    assert "hotfix on main" in c.diff


def test_branch_commits_only_feature_oldest_first(repo):
    shas = branch_commits("feature", "main", repo.path)
    assert shas == [repo.shas[k] for k in FEATURE]


def test_branch_commits_with_merges(repo):
    shas = branch_commits("feature", "main", repo.path, skip_merges=False)
    assert shas == [repo.shas[k] for k in FEATURE] + [repo.shas["merge"]]


def test_range_commits(repo):
    spec = f"{repo.shas['c1']}..{repo.shas['c4']}"
    assert range_commits(spec, repo.path) == [repo.shas[k] for k in ("c2", "c3", "c4")]
    with pytest.raises(GitError, match="A..B"):
        range_commits("feature", repo.path)


def test_current_branch_and_repo_name(repo):
    assert current_branch(repo.path) == "feature"
    assert repo_name(repo.path) == "demo-repo"
    repo.git("checkout", "-q", repo.shas["c1"])
    assert current_branch(repo.path) is None


def test_works_from_subdirectory(repo):
    sub = repo.path / "tests"
    c = get_commit(repo.shas["c4"], sub, DEFAULT_IGNORE)
    assert "DEBUG = False" in c.diff and "do-not-send" not in c.diff


def test_bad_commit_id(repo):
    with pytest.raises(CommitNotFoundError, match="Commit 'nope123' not found"):
        get_commit("nope123", repo.path, [])
    with pytest.raises(CommitNotFoundError):
        branch_commits("no-such-branch", "main", repo.path)


def test_not_a_repo(tmp_path: Path):
    with pytest.raises(NotARepoError, match="Not a git repository"):
        get_commit("HEAD", tmp_path, [])


@pytest.mark.parametrize("path,expected", [
    ("yarn.lock", True), ("sub/dir/poetry.lock", True), ("dist/a/b.js", True),
    ("src/dist/a.js", False), ("app.min.js", True), ("app.js", False),
    (".env", True), ("api/.env", True), ("api/.env.prod", True), ("environment.py", False),
])
def test_is_ignored(path, expected):
    from timelog.git_reader import effective_ignore
    assert is_ignored(path, effective_ignore(DEFAULT_IGNORE)) is expected
