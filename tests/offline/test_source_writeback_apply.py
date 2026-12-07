"""Verify folder workspace metadata and conditional atomic writeback on synthetic folders."""

from hashlib import sha256
import os
import subprocess
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import (
    desktop_references,
    desktop_source,
    source_run_directory,
    source_writeback,
    workbench_squad_runs as runs,
)
from research_multiplier.workflows.agent_work_git import isolated_git_environment
from research_multiplier.workflows.agent_work_runner import replay_source_patch


pytestmark = [pytest.mark.offline, pytest.mark.skipif(os.name != "posix", reason="requires POSIX file descriptors")]


def _git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        env=isolated_git_environment(),
        check=True,
        capture_output=True,
        timeout=10,
    )


def _accepted_run(artifacts, workspace_id, source_file, *, replacement="Reviewed π\n", revision=None):
    run_id, offer_id, user_id = (str(uuid4()) for _ in range(3))
    pin = {key: source_file[key] for key in ("reference_id", "sha256")}
    pins = [{**pin, "source_id": workspace_id}]
    source_revision = revision or str(uuid4())
    snapshot = {
        **runs._snapshot_binding(run_id, offer_id, workspace_id, user_id, patch=True),
        "source_revision": source_revision,
        "source_files": [source_file],
    }
    artifacts.put(snapshot)
    run = {
        "id": run_id,
        "offer_id": offer_id,
        "workspace_id": workspace_id,
        "user_id": user_id,
        "state": "completed",
        "stage": "report",
        "outcome": "passed",
        "steps": [],
        "plan": {
            "output": "patch",
            "offer": {"inputs": pins},
            "source_snapshot": runs._snapshot_metadata(snapshot, pins),
        },
        "scopes": {"executor": {"external": False}, "reviewer": {"external": False}},
    }
    patch = runs.build_source_patch(
        [source_file],
        {"summary": "Revise synthetic note", "changes": [{"reference_id": pin["reference_id"], "content": replacement}]},
    )
    tasks = {}
    predecessor = {"predecessor_id": None, "predecessor_sha256": None}
    review, _ = runs._delivery("review", {"summary": "Reviewed", "body": "Verified.", "decision": "accept"})
    for stage, delivery in (("execute", patch), ("review", review)):
        task_id = str(uuid4())
        context = artifacts.put({"stage": stage})
        attempt = {"workspace_id": workspace_id, "task_id": task_id, "generation": 1, "context": context}
        receipt = runs.publish_delivery(artifacts, attempt, artifacts.put(delivery))["sha256"]
        tasks[task_id] = {
            "id": task_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "generation": 1,
            "state": "delivered",
            "spec": {"context_sha256": context["sha256"], **predecessor},
            "attempt": {"result_sha256": receipt},
        }
        run["steps"].append({
            "stage": stage,
            "task_id": task_id,
            "generation": 1,
            "result_sha256": receipt,
            "verdict": delivery.get("decision"),
            **predecessor,
        })
        predecessor = {"predecessor_id": task_id, "predecessor_sha256": receipt}

    def query(role, sql, *args):
        assert role == "human"
        if "to_regprocedure" in sql:
            return [{"ok": True}]
        if "rm.approve_squad_run" in sql:
            identifier = args[0]
            return [{"result": run if str(identifier) == run_id else None}]
        if "rm.read_squad_run" in sql:
            identifier, = args
            return [{"result": run if str(identifier) == run_id else None}]
        assert "rm.read_agent_work" in sql
        identifier, = args
        return [{"result": tasks.get(str(identifier))}]

    store = SimpleNamespace(
        query=query,
        workspace_id=UUID(workspace_id),
        local_user=lambda: {"id": user_id, "display_name": "Researcher"},
        json=lambda value: value,
    )
    return store, run, patch, source_revision


class _StubObserver:
    def __init__(self, project_id, binding, revision):
        self.project_id = project_id
        self._binding = binding
        self._revision = revision

    def source_workspace(self):
        root = self._binding["source_root"]
        is_git = (root / ".git").exists()
        return {
            "bound": True,
            "folder_name": root.name,
            "is_git": is_git,
            "isolated_kind": "worktree" if is_git else "copy",
            "source_revision": self._revision,
            "source_mode": None,
            "status": desktop_source.source_status(root, self._binding["source_identity"]),
        }

    def apply_reviewed_patch(self, expected_revision, files, replacements, *, allowed_prefixes=()):
        if expected_revision != self._revision:
            return {"status": "conflict", "conflicts": [{"reason": "source_revision_changed"}], "applied_files": []}
        return source_run_directory.apply_reviewed_to_source(
            self._binding, files, replacements, allowed_prefixes=allowed_prefixes,
        )


def _setup_source(tmp_path, *, git_folder):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    root = tmp_path.resolve() / "synthetic-project"
    root.mkdir()
    note = root / "notes" / "draft.txt"
    note.parent.mkdir()
    note.write_bytes(b"Original line\n")
    note.chmod(0o640)
    if git_folder:
        _git(root, "init")
        _git(root, "add", "--all")
        _git(root, "commit", "-m", "Initial synthetic commit")
    binding = {"source_root": root, "source_identity": desktop_source.source_identity(root)}
    ref = desktop_references.track_reference(workspace, binding, "notes/draft.txt")
    source_file = {
        "reference_id": ref["id"],
        "reference_revision": ref["revision"],
        "path": ref["path"],
        "sha256": ref["sha256"],
        "text": note.read_text(encoding="utf-8"),
    }
    return workspace, root, note, binding, source_file


@pytest.mark.parametrize("git_folder", [False, True], ids=["plain-folder", "git-folder"])
def test_consented_apply_updates_original_atomically_and_is_idempotent(tmp_path, git_folder):
    workspace, root, note, binding, source_file = _setup_source(tmp_path, git_folder=git_folder)
    top_entries = set(root.iterdir())
    workspace_id = str(paths.workspace_id(workspace))

    with paths.use_workspace(workspace, strict=True):
        store, run, patch, revision = _accepted_run(runs.work._artifacts(), workspace_id, source_file)
        observer = _StubObserver(workspace_id, binding, revision)

        # Workspace summary exposes folder name & Git/plain kind without leaking host paths.
        summary = runs.project_source_workspace(store, observer)
        assert summary["bound"] is True
        assert summary["folder_name"] == "synthetic-project"
        assert summary["is_git"] is git_folder
        assert summary["isolated_kind"] == ("worktree" if git_folder else "copy")
        assert str(root) not in str(summary)

        engine = runs.SquadRuns(None, None, None)

        # Before consent, apply returns consent_required and never touches the folder.
        denied = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert denied["status"] == "consent_required"
        assert denied["fallback"] == "patch_export"
        assert note.read_bytes() == b"Original line\n"

        # Granting consent enables writeback by default (stored only in Trellin workspace).
        consent = runs.update_writeback_consent(store, workspace, {"consented": True})
        assert consent["consented"] is True and consent["enabled"] is True
        assert set(root.iterdir()) == top_entries

        # Apply succeeds atomically, preserves mode bits, and records receipt in workspace metadata.
        applied = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert applied["status"] == "applied"
        assert applied["fallback"] is None
        assert applied["receipt"]["delivery_receipt_sha256"] == run["steps"][-2]["result_sha256"]
        assert applied["receipt"]["applied_files"] == [{
            "path": "notes/draft.txt",
            "reference_id": source_file["reference_id"],
            "base_sha256": source_file["sha256"],
            "new_sha256": sha256("Reviewed π\n".encode("utf-8")).hexdigest(),
        }]
        assert note.read_text(encoding="utf-8") == "Reviewed π\n"
        assert (note.stat().st_mode & 0o777) == 0o640
        assert set(root.iterdir()) == top_entries

        # Replaying the exact same apply is idempotent.
        again = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert again["status"] == "already_applied"
        assert again["receipt"] == applied["receipt"]


def test_external_edit_symlink_swap_prefix_and_rebound_root_never_overwrite(tmp_path):
    workspace, root, note, binding, source_file = _setup_source(tmp_path, git_folder=False)
    workspace_id = str(paths.workspace_id(workspace))

    with paths.use_workspace(workspace, strict=True):
        store, run, patch, revision = _accepted_run(runs.work._artifacts(), workspace_id, source_file)
        observer = _StubObserver(workspace_id, binding, revision)
        runs.update_writeback_consent(store, workspace, {"consented": True, "allowed_prefixes": ["other"]})
        engine = runs.SquadRuns(None, None, None)

        # Prefix outside allowed scope -> conflict with zero writes.
        blocked = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert blocked["status"] == "conflict"
        assert blocked["conflicts"][0]["reason"] == "prefix_not_allowed"
        assert blocked["fallback"] == "patch_export"
        assert note.read_bytes() == b"Original line\n"

        # Allow the prefix, then simulate an external editor modifying the file.
        runs.update_writeback_consent(store, workspace, {"allowed_prefixes": ["notes"]})
        note.write_bytes(b"User external edit\n")
        edited = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert edited["status"] == "conflict"
        assert edited["conflicts"][0]["reason"] == "file_changed"
        assert edited["fallback"] == "patch_export"
        assert note.read_bytes() == b"User external edit\n"

        # Replace target with a symlink pointing outside the bound folder -> rejected, target untouched.
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"Original line\n")
        note.unlink()
        note.symlink_to(outside)
        symlinked = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert symlinked["status"] == "conflict"
        assert symlinked["conflicts"][0]["reason"] == "file_unsupported"
        assert outside.read_bytes() == b"Original line\n"

        # Swap root directory with a fresh directory holding identical bytes -> identity mismatch rejected.
        note.unlink()
        relocated = tmp_path / "relocated"
        root.rename(relocated)
        root.mkdir()
        (root / "notes").mkdir()
        (root / "notes" / "draft.txt").write_bytes(b"Original line\n")
        rebound = engine.apply_reviewed_patch(store, observer, workspace, {"run_id": run["id"]})
        assert rebound["status"] == "conflict"
        assert rebound["conflicts"][0]["reason"] == "source_identity_changed"
        assert (root / "notes" / "draft.txt").read_bytes() == b"Original line\n"


def test_replay_source_patch_reproduces_exact_text(tmp_path):
    _, _, _, _, source_file = _setup_source(tmp_path, git_folder=False)
    patch = runs.build_source_patch(
        [source_file],
        {"summary": "Update note", "changes": [{"reference_id": source_file["reference_id"], "content": "Updated\n"}]},
    )
    replayed = replay_source_patch([source_file], patch["base_files"], patch["body"])
    assert replayed == {"notes/draft.txt": "Updated\n"}


def test_unbound_project_returns_unbound_workspace_summary(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    store = SimpleNamespace(
        workspace_id=paths.workspace_id(workspace),
        local_user=lambda: {"id": str(uuid4()), "display_name": "Researcher"},
    )
    summary = runs.project_source_workspace(store, None)
    assert summary == {
        "bound": False,
        "folder_name": None,
        "is_git": False,
        "isolated_kind": None,
        "source_revision": None,
        "source_mode": None,
        "status": "unbound",
    }
