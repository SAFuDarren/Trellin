"""Exercise real Git worktrees over synthetic, explicitly bound source folders."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, TextIOWrapper
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import LibraryError, read_metadata
from research_multiplier.workbench import desktop
from research_multiplier.workflows import desktop_library, source_worktree
from research_multiplier.workflows.agent_work_git import isolated_git_environment
from research_multiplier.workflows.desktop_source import source_identity


pytestmark = [
    pytest.mark.offline,
    pytest.mark.skipif(os.name != "posix" or shutil.which("git") is None, reason="requires local Git on POSIX"),
]


def _git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
         "-c", "commit.gpgsign=false", *args],
        cwd=root, env=isolated_git_environment(), text=True, capture_output=True, check=True, timeout=20,
    ).stdout.strip()


@pytest.fixture
def bound_git(tmp_path):
    root, anchor = tmp_path.resolve() / "source fixture", tmp_path.resolve() / "app data"
    root.mkdir()
    anchor.mkdir()
    _git(root, "init")
    (root / "paper.md").write_text("Committed baseline\n")
    (root / ".gitignore").write_text("build/\n")
    _git(root, "add", "--all")
    _git(root, "commit", "-m", "Fixture baseline")
    binding = {"source_root": root, "source_identity": source_identity(root), "source_revision": str(uuid4())}
    return anchor, str(uuid4()), binding, str(uuid4())


def _manage(fixture, action):
    anchor, project, binding, identifier = fixture
    return source_worktree.manage(anchor, project, binding, action, identifier, binding["source_revision"])


def test_concurrent_tasks_pin_the_same_commit_with_independent_files(bound_git):
    anchor, project, binding, _ = bound_git
    root = binding["source_root"]
    base = _git(root, "rev-parse", "HEAD")
    (root / "paper.md").write_text("User's in-progress edits\n")
    (root / "untracked.md").write_text("User's other notes\n")
    (root / "build").mkdir()
    (root / "build" / "asset").write_text("User's local cache\n")
    before = _git(root, "status", "--porcelain", "--ignored")
    first, second = _manage(bound_git, "create"), _manage((*bound_git[:3], str(uuid4())), "create")
    assert first["base"] == second["base"] == base
    assert first["state"] == second["state"] == "clean"
    worktree, separate = Path(first["directory"]), Path(second["directory"])
    assert worktree.is_relative_to(anchor / "Worktrees" / project)
    assert worktree != separate and (worktree / "paper.md").read_text() == "Committed baseline\n"
    assert not (worktree / "untracked.md").exists() and not (worktree / "build").exists()
    (worktree / "paper.md").write_text("Agent edit\n")
    assert (separate / "paper.md").read_text() == "Committed baseline\n"
    repeated = _manage(bound_git, "create")
    assert repeated == {**first, "state": "changed"}
    with pytest.raises(LibraryError, match="worktree-has-changes"):
        _manage(bound_git, "remove")
    assert _git(root, "status", "--porcelain", "--ignored") == before
    assert (root / "paper.md").read_text() == "User's in-progress edits\n"
    assert _git(root, "rev-parse", "HEAD") == base


@pytest.mark.parametrize("kind", ["ignored", "untracked", "new-commit", "new-branch", "locked", "hidden-edit", "chmod"])
def test_changes_or_external_git_lock_prevent_removal(bound_git, kind):
    anchor, project, binding, identifier = bound_git
    checkout = Path(_manage(bound_git, "create")["directory"])
    if kind == "ignored":
        (checkout / "build").mkdir()
        (checkout / "build" / "artifact").touch()
    elif kind == "untracked":
        (checkout / "notes.md").touch()
    elif kind == "new-commit":
        _git(checkout, "commit", "--allow-empty", "-m", "Agent evidence")
    elif kind == "new-branch":
        _git(checkout, "switch", "-c", "agent-branch")
    elif kind == "hidden-edit":
        _git(checkout, "update-index", "--assume-unchanged", "paper.md")
        (checkout / "paper.md").write_text("Hidden local edit\n")
    elif kind == "chmod":
        _git(binding["source_root"], "config", "core.filemode", "false")
        (checkout / "paper.md").chmod(0o755)
    else:
        _git(binding["source_root"], "worktree", "lock", str(checkout))
    assert _manage(bound_git, "inspect")["state"] == "changed"
    with pytest.raises(LibraryError, match="worktree-has-changes"):
        source_worktree.manage(anchor, project, binding, "remove", identifier, binding["source_revision"])
    assert checkout.is_dir()


@pytest.mark.parametrize("operation", ["create", "remove"])
def test_retry_recovers_a_lost_metadata_publication(bound_git, monkeypatch, operation):
    checkout = None
    if operation == "remove":
        checkout = Path(_manage(bound_git, "create")["directory"])
    publish = source_worktree.publish_metadata

    def fail_final(manifest, record):
        if record["state"] in ("ready", "removed"):
            raise OSError("simulated lost publication")
        publish(manifest, record)

    with monkeypatch.context() as patch:
        patch.setattr(source_worktree, "publish_metadata", fail_final)
        with pytest.raises(OSError, match="lost publication"):
            _manage(bound_git, operation)

    if operation == "remove":
        assert not checkout.exists()
        assert _manage(bound_git, "remove") == {"id": bound_git[3], "state": "removed"}
        assert _manage(bound_git, "inspect") == {"id": bound_git[3], "state": "removed"}
        with pytest.raises(LibraryError, match="worktree-removed"):
            _manage(bound_git, "create")
    else:
        root = bound_git[2]["source_root"]
        original = _git(root, "rev-parse", "HEAD")
        _git(root, "commit", "--allow-empty", "-m", "Source moved on")
        restored = _manage(bound_git, "create")
        assert restored["base"] == original and restored["state"] == "clean"
        assert _git(root, "worktree", "list", "--porcelain").count("worktree ") == 2


@pytest.mark.parametrize("change", ["root", "git-directory", "checkout"])
def test_replaced_paths_do_not_read_or_remove_user_files(bound_git, monkeypatch, tmp_path, change):
    root = bound_git[2]["source_root"]
    checkout = Path(_manage(bound_git, "create")["directory"])
    original = {"root": root, "git-directory": root / ".git", "checkout": checkout}[change]
    saved = tmp_path / "saved directory"
    original.rename(saved)
    original.mkdir()
    sentinel = original / "unrelated.md"
    sentinel.write_text("Keep")
    if change == "git-directory":
        (original / "config").write_bytes((saved / "config").read_bytes())
    if change != "checkout":
        monkeypatch.setattr(source_worktree._Git, "run", lambda *_a, **_kw: pytest.fail("read replacement repository"))
    expected = "worktree-needs-recovery" if change == "checkout" else "worktree-source-changed"
    with pytest.raises(LibraryError, match=expected):
        _manage(bound_git, "remove")
    assert sentinel.read_text() == "Keep" and saved.is_dir()


def test_symlink_in_managed_path_is_not_followed(bound_git, tmp_path):
    outside = tmp_path / "unrelated"
    outside.mkdir()
    (bound_git[0] / "Worktrees").symlink_to(outside, target_is_directory=True)
    with pytest.raises(LibraryError, match="worktree-unsafe-path"):
        _manage(bound_git, "create")
    assert list(outside.iterdir()) == []


def test_a_fresh_git_registration_at_the_same_path_keeps_its_files(bound_git):
    root = bound_git[2]["source_root"]
    checkout = Path(_manage(bound_git, "create")["directory"])
    moved = checkout.with_name("external checkout")
    _git(root, "worktree", "move", str(checkout), str(moved))
    _git(root, "worktree", "add", "--detach", str(checkout), "HEAD")
    with pytest.raises(LibraryError, match="worktree-needs-recovery"):
        _manage(bound_git, "remove")
    assert (checkout / "paper.md").is_file() and (moved / "paper.md").is_file()


def test_local_hooks_do_not_run_and_local_filters_are_rejected(bound_git):
    root = bound_git[2]["source_root"]
    marker = bound_git[0] / "unexpected-hook"
    hook = root / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\nprintf hook > '{marker}'\n")
    hook.chmod(0o755)
    created = _manage(bound_git, "create")
    assert Path(created["directory"]).is_dir() and not marker.exists()
    _git(root, "config", "filter.external.process", f"touch '{marker}'")
    with pytest.raises(LibraryError, match="worktree-git-config"):
        _manage((*bound_git[:3], str(uuid4())), "create")
    assert not marker.exists()


def test_tracked_symlink_and_oversized_checkouts_are_rejected(bound_git, monkeypatch):
    root = bound_git[2]["source_root"]
    monkeypatch.setattr(source_worktree, "_MAX_BYTES", 1)
    with pytest.raises(LibraryError, match="worktree-limit"):
        _manage(bound_git, "create")
    monkeypatch.setattr(source_worktree, "_MAX_BYTES", 512)
    link = root / "escape"
    link.symlink_to("../outside")
    _git(root, "add", "escape")
    _git(root, "commit", "-m", "Fixture symlink")
    with pytest.raises(LibraryError, match="worktree-unsupported-tree"):
        _manage(bound_git, "create")
    assert _git(root, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_launcher_uses_the_project_binding_and_never_creates_a_second_copy(bound_git, monkeypatch, capsys):
    anchor, _, binding, identifier = bound_git
    monkeypatch.setenv("RM_TRELLIN_HOME", str(anchor))

    def create(workspace, *, minimal=False):
        workspace = paths.initialize_workspace(workspace, minimal=minimal)
        paths.bind_database(workspace, uuid4())
        return workspace

    monkeypatch.setattr(desktop_library, "create_workspace", create)
    library = desktop_library.Library()
    workspace = library.open_folder(binding["source_root"])
    project = str(paths.workspace_id(workspace))
    revision = library.source_info(project)["revision"]

    def call(action, **changes):
        body = {"action": action, "worktree_id": identifier, "expected_revision": revision, **changes}
        monkeypatch.setattr(sys, "argv", ["desktop", "--storage-worktree", project])
        monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO(json.dumps(body).encode("utf-8"))))
        code = desktop.main()
        return code, json.loads(capsys.readouterr().out)

    assert call("create", expected_revision=str(uuid4())) == (
        2, {"version": 1, "status": "error", "code": "storage-stale"},
    )
    assert not (anchor / "Worktrees").exists()
    assert call("create", root="ignored")[1]["code"] == "storage-invalid"

    def create_once(_):
        try:
            return library.manage_worktree(project, "create", identifier, revision, "Parallel")
        except LibraryError as error:
            if error.code != "storage-busy":
                raise
            return None

    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = [row for row in workers.map(create_once, range(2)) if row is not None]
    assert responses and all(row == responses[0] for row in responses)
    assert create_once(None) == responses[0]
    assert library.list_worktrees(project)["items"] == [{"id": identifier, "label": "Parallel", "state": "ready"}]
    assert call("create", label="Different")[1]["code"] == "storage-stale"
    code, created = call("create", label="Parallel")
    assert code == 0 and created["worktree"]["state"] == "clean"
    assert call("inspect") == (code, created)
    assert call("create", label="Parallel") == (code, created)
    checkout = Path(created["worktree"]["directory"])
    assert call("remove")[1]["worktree"] == {"id": identifier, "state": "removed"}
    assert not checkout.exists()
    assert read_metadata(checkout.parent / "worktree.json")["state"] == "removed"
    assert library.list_worktrees(project)["items"] == []
