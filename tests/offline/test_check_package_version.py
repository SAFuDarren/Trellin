# SPDX-License-Identifier: Apache-2.0
"""Exercise per-PR change files (`changes/<issue>.md`) and merge-time release stamping (#333)."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
CHECK = SCRIPTS / "check_package_version.py"
MARKER = Path("tests/compat_validation/PACKAGE_VERSION")
GIT_CONFIG = (
    ("user.name", "Version Test"),
    ("user.email", "version-test@example.test"),
    ("commit.gpgsign", "false"),
    ("core.hooksPath", ".git/no-hooks"),
)


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_package_version", CHECK)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def git(repo, *args):
    cmd = ["git"]
    for key, value in GIT_CONFIG:
        cmd.extend(["-c", f"{key}={value}"])
    cmd.extend(args)
    return subprocess.run(cmd, cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def check(repo, *args):
    return subprocess.run([sys.executable, str(CHECK), *args], cwd=repo, capture_output=True, text=True)


def commit_release(repo, version, *, marker=None, changelog=None):
    (repo / "pyproject.toml").write_text(f'[project]\nname = "example"\nversion = "{version}"\n', encoding="utf-8")
    (repo / MARKER).write_text(f"{marker or version}\n", encoding="ascii")
    (repo / "CHANGELOG.md").write_text(
        changelog if changelog is not None else f"# Changes\n\n## {version}\n\n- Initial release.\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", f"Release {version}")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "--initial-branch=main")
    (tmp_path / MARKER).parent.mkdir(parents=True)
    commit_release(tmp_path, "1.0.22")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "main")
    return tmp_path


@pytest.mark.parametrize("order", [("first", "second"), ("second", "first")])
def test_two_parallel_prs_from_same_main_stamp_and_merge_in_either_order_without_conflicts(repo, order):
    checker = _load_checker()
    # Two non-overlapping PRs branched from the exact same main commit.
    git(repo, "switch", "-c", "first", "main")
    (repo / "first.txt").write_text("First feature\n", encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/101.md").write_text("- Add first fixture change.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "feat: add first fixture")
    first_head = git(repo, "rev-parse", "HEAD")

    git(repo, "switch", "-c", "second", "main")
    (repo / "second.txt").write_text("Second feature\n", encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/102.md").write_text("- Add second fixture change.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "feat: add second fixture")
    second_head = git(repo, "rev-parse", "HEAD")

    heads = {"first": (first_head, 101, "Add first fixture change."), "second": (second_head, 102, "Add second fixture change.")}
    git(repo, "switch", "main")

    # Both unstamped PRs pass PR-mode check before either merges.
    for name in order:
        head, issue, _ = heads[name]
        res = check(repo, "--base", "main", "--candidate", head, "--mode", "pr", "--issue", str(issue))
        assert res.returncode == 0, res.stderr

    expected_versions = ("1.0.23", "1.0.24")
    for name, expected_version in zip(order, expected_versions, strict=True):
        head, issue, expected_text = heads[name]
        base = git(repo, "rev-parse", "main")
        stamped_sha, stamped_version, bump = checker.stamp_worktree(
            repo, base, head, issue=issue, git_config=GIT_CONFIG,
        )
        assert (stamped_version, bump) == (expected_version, "patch")
        # Stamped head passes both pr-mode (CI) and stamped-mode (merge gate).
        assert check(repo, "--base", base, "--candidate", stamped_sha, "--mode", "pr").returncode == 0
        assert check(repo, "--base", base, "--candidate", stamped_sha, "--mode", "stamped").returncode == 0
        # Simulate squash-merge onto main.
        git(repo, "merge", "--squash", stamped_sha)
        git(repo, "commit", "-s", "-m", f"feat: merge {name} ({expected_version})")
        git(repo, "update-ref", "refs/remotes/origin/main", "main")

        assert (repo / MARKER).read_text(encoding="ascii").strip() == expected_version
        assert f'version = "{expected_version}"' in (repo / "pyproject.toml").read_text(encoding="utf-8")
        changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
        assert changelog.startswith(f"# Changes\n\n## {expected_version}\n\n- {expected_text}\n")
        assert checker.change_files_in_tree("main", cwd=repo) == []

    # Final main has both files and both changelog sections in merge order.
    assert (repo / "first.txt").is_file()
    assert (repo / "second.txt").is_file()
    final_changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## 1.0.24" in final_changelog and "## 1.0.23" in final_changelog


def test_direct_edits_to_version_markers_or_changelog_fail_with_fix_message(repo):
    # 1. Missing change file.
    git(repo, "switch", "-c", "missing-change")
    (repo / "note.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "chore: missing change file")
    res = check(repo, "--base", "origin/main", "--candidate", "HEAD", "--mode", "pr")
    assert res.returncode != 0
    assert "changes/<issue>.md" in res.stderr

    # 2. Direct edit to pyproject.toml version.
    git(repo, "switch", "-c", "direct-version", "main")
    (repo / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "1.0.23"\n', encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/201.md").write_text("- Direct version edit.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "chore: direct version")
    res = check(repo, "--base", "origin/main", "--candidate", "HEAD", "--mode", "pr")
    assert res.returncode != 0
    assert "pyproject.toml version" in res.stderr
    assert "changes/<issue>.md" in res.stderr

    # 3. Direct edit to CHANGELOG.md.
    git(repo, "switch", "-c", "direct-changelog", "main")
    (repo / "CHANGELOG.md").write_text("# Changes\n\n## 1.0.23\n\n- Manual.\n", encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/202.md").write_text("- Direct changelog edit.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "chore: direct changelog")
    res = check(repo, "--base", "origin/main", "--candidate", "HEAD", "--mode", "pr")
    assert res.returncode != 0
    assert "CHANGELOG.md" in res.stderr
    assert "review_merge.py --stamp" in res.stderr

    # 4. Direct edit to PACKAGE_VERSION.
    git(repo, "switch", "-c", "direct-marker", "main")
    (repo / MARKER).write_text("1.0.23\n", encoding="ascii")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/203.md").write_text("- Direct marker edit.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "chore: direct marker")
    res = check(repo, "--base", "origin/main", "--candidate", "HEAD", "--mode", "pr")
    assert res.returncode != 0
    assert MARKER.as_posix() in res.stderr


@pytest.mark.parametrize(("bump", "version"), [("minor", "1.1.0"), ("major", "2.0.0")])
def test_minor_and_major_increments_work_through_change_file_front_matter(repo, bump, version):
    checker = _load_checker()
    git(repo, "switch", "-c", f"bump-{bump}", "main")
    (repo / "feature.txt").write_text(f"{bump} feature\n", encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/300.md").write_text(
        f"---\nbump: {bump}\n---\n\n- Ship {bump} milestone.\n",
        encoding="utf-8",
    )
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", f"feat: {bump} milestone")
    head = git(repo, "rev-parse", "HEAD")

    pr_check = check(repo, "--base", "main", "--candidate", head, "--mode", "pr", "--issue", "300")
    assert pr_check.returncode == 0, pr_check.stderr
    assert f"valid {bump} change file changes/300.md" in pr_check.stdout

    base = git(repo, "rev-parse", "main")
    stamped_sha, stamped_version, resolved_bump = checker.stamp_worktree(
        repo, base, head, issue=300, git_config=GIT_CONFIG,
    )
    assert (stamped_version, resolved_bump) == (version, bump)
    stamped_check = check(repo, "--base", base, "--candidate", stamped_sha, "--mode", "stamped")
    assert stamped_check.returncode == 0, stamped_check.stderr
    assert f"stamped at {version} ({bump}" in stamped_check.stdout
