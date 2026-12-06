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


def test_parallel_unstamped_prs_merge_directly_and_cut_release_folds_batch(repo):
    checker = _load_checker()
    # Merge first unstamped PR directly onto main, leaving changes/401.md pending.
    git(repo, "switch", "-c", "pr-401", "main")
    (repo / "a.txt").write_text("first\n", encoding="utf-8")
    (repo / "changes").mkdir(exist_ok=True)
    (repo / "changes/401.md").write_text("- First single-pass change.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "feat: first change")
    head_401 = git(repo, "rev-parse", "HEAD")
    assert check(repo, "--base", "main", "--candidate", head_401, "--mode", "pr", "--issue", "401").returncode == 0

    git(repo, "switch", "main")
    git(repo, "merge", "--squash", head_401)
    git(repo, "commit", "-s", "-m", "feat: first change (#401)")
    git(repo, "update-ref", "refs/remotes/origin/main", "main")

    # Second PR branched from main (which already contains changes/401.md) adds changes/402.md (minor).
    git(repo, "switch", "-c", "pr-402", "main")
    (repo / "b.txt").write_text("second\n", encoding="utf-8")
    (repo / "changes/402.md").write_text("---\nbump: minor\n---\n\n- Second feature change.\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-s", "-m", "feat: second change")
    head_402 = git(repo, "rev-parse", "HEAD")
    res_402 = check(repo, "--base", "main", "--candidate", head_402, "--mode", "pr", "--issue", "402")
    assert res_402.returncode == 0, res_402.stderr
    assert "valid minor change file changes/402.md (#402)" in res_402.stdout

    # Deleting an existing pending change file on a task PR is rejected.
    git(repo, "switch", "-c", "bad-delete", "main")
    (repo / "changes/401.md").unlink()
    (repo / "changes/403.md").write_text("- Should fail.\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-s", "-m", "chore: bad delete")
    bad_res = check(repo, "--base", "main", "--candidate", "HEAD", "--mode", "pr")
    assert bad_res.returncode != 0
    assert "must not delete existing change file" in bad_res.stderr

    # Merge second PR directly onto main as well.
    git(repo, "switch", "main")
    git(repo, "merge", "--squash", head_402)
    git(repo, "commit", "-s", "-m", "feat: second change (#402)")
    git(repo, "update-ref", "refs/remotes/origin/main", "main")
    assert sorted(checker.change_files_in_tree("main", cwd=repo)) == ["changes/401.md", "changes/402.md"]

    # Cut one release folding both pending change files (highest bump: minor -> 1.1.0).
    base = git(repo, "rev-parse", "main")
    release_sha, next_version, resolved_bump, pending = checker.cut_release_worktree(
        repo, base, git_config=GIT_CONFIG,
    )
    assert (next_version, resolved_bump) == ("1.1.0", "minor")
    assert pending == ["changes/401.md", "changes/402.md"]
    assert check(repo, "--base", base, "--candidate", release_sha, "--mode", "pr").returncode == 0
    assert check(repo, "--base", base, "--candidate", release_sha, "--mode", "stamped").returncode == 0

    git(repo, "merge", "--squash", release_sha)
    git(repo, "commit", "-s", "-m", "chore(release): 1.1.0")
    assert (repo / MARKER).read_text(encoding="ascii").strip() == "1.1.0"
    assert 'version = "1.1.0"' in (repo / "pyproject.toml").read_text(encoding="utf-8")
    changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert changelog.startswith("# Changes\n\n## 1.1.0\n\n- First single-pass change.\n- Second feature change.\n")
    assert checker.change_files_in_tree("main", cwd=repo) == []
