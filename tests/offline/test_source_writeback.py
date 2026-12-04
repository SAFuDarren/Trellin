"""Offline & deterministic fault-injection tests for authorized source writeback (#377)."""

import hashlib
import os
from pathlib import Path
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import desktop_source, source_writeback


pytestmark = pytest.mark.offline


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _setup_project(tmp_path):
    workspace = tmp_path / "workspace"
    paths.initialize_workspace(workspace)
    source = tmp_path / "research-folder"
    source.mkdir()
    (source / "notes.tex").write_text("line 1\nline 2\nline 3\n", encoding="utf-8")
    (source / "sub").mkdir()
    (source / "sub" / "lemma.lean").write_text("theorem demo : True := by\n  trivial\n", encoding="utf-8")
    identity = desktop_source.source_identity(source)
    assert identity is not None
    return workspace, source, identity


def _temp_files(root: Path) -> list[Path]:
    return [p for p in root.rglob(".trellin-writeback-*.tmp")]


def test_consent_lifecycle_default_on_after_consent_and_revocable(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    store = source_writeback.WritebackConsentStore(workspace)

    # Before consent: disabled, and source folder has no Trellin metadata files.
    initial = store.read()
    assert initial["consented"] is False
    assert initial["enabled"] is False
    assert not (source / source_writeback.CONSENT_FILENAME).exists()

    # Writeback refused until researcher consents.
    blocked = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha("line 1\nline 2\nline 3\n"), "content": "updated\n"}],
        request_id=str(uuid4()),
    )
    assert blocked["status"] == "consent_required"
    assert blocked["fallback"] == "export_patch"
    assert blocked["preserved_user_file"] is True
    assert (source / "notes.tex").read_text(encoding="utf-8") == "line 1\nline 2\nline 3\n"

    # Granting consent defaults enabled=True and writes strictly to workspace metadata.
    granted = store.update(consented=True)
    assert granted["consented"] is True
    assert granted["enabled"] is True
    assert (workspace / source_writeback.CONSENT_FILENAME).is_file()
    assert not (source / source_writeback.CONSENT_FILENAME).exists()

    # Toggle off revokes writeback cleanly.
    paused = store.update(enabled=False)
    assert paused["consented"] is True
    assert paused["enabled"] is False

    # Re-enable with allowed_prefixes restricts write scope.
    scoped = store.update(enabled=True, allowed_prefixes=["sub"])
    assert scoped["allowed_prefixes"] == ["sub"]
    out_of_scope = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha("line 1\nline 2\nline 3\n"), "content": "updated\n"}],
        request_id=str(uuid4()),
    )
    assert out_of_scope["status"] == "conflict"
    assert out_of_scope["reason"] == "outside_allowed_scope"
    assert (source / "notes.tex").read_text(encoding="utf-8") == "line 1\nline 2\nline 3\n"


def test_clean_atomic_writeback_and_idempotent_retry(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)
    original_text = "line 1\nline 2\nline 3\n"
    updated_text = "line 1\nline 2 revised\nline 3\n"
    os.chmod(source / "notes.tex", 0o640)

    req_id = str(uuid4())
    delivery_sha = "a" * 64
    review_sha = "b" * 64
    result = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha(original_text), "content": updated_text}],
        request_id=req_id,
        delivery_receipt_sha256=delivery_sha,
        review_receipt_sha256=review_sha,
    )
    assert result["status"] == "applied"
    assert (source / "notes.tex").read_text(encoding="utf-8") == updated_text
    assert (os.stat(source / "notes.tex").st_mode & 0o777) == 0o640
    assert result["receipt"]["delivery_receipt_sha256"] == delivery_sha
    assert result["receipt"]["review_receipt_sha256"] == review_sha
    assert _temp_files(source) == []

    # Same request_id + same payload returns already_applied consistently.
    retry = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha(original_text), "content": updated_text}],
        request_id=req_id,
    )
    assert retry["status"] == "already_applied"
    assert retry["receipt"] == result["receipt"]

    # Same request_id + different payload raises idempotency_conflict.
    with pytest.raises(source_writeback.WritebackError, match="writeback.idempotency_conflict"):
        source_writeback.apply_reviewed_changes(
            workspace,
            source,
            identity,
            [{"path": "notes.tex", "base_sha256": _sha(original_text), "content": "different\n"}],
            request_id=req_id,
        )


def test_conflict_stale_base_and_path_escapes_preserve_user_files(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)

    # Simulate external editor change before apply.
    live_text = "user edited externally\n"
    (source / "notes.tex").write_text(live_text, encoding="utf-8")

    conflict = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha("line 1\nline 2\nline 3\n"), "content": "agent edit\n"}],
        request_id=str(uuid4()),
    )
    assert conflict["status"] == "conflict"
    assert conflict["reason"] == "base_mismatch"
    assert conflict["preserved_user_file"] is True
    assert conflict["fallback"] == "export_patch"
    assert (source / "notes.tex").read_text(encoding="utf-8") == live_text

    # Path escapes and .git paths are rejected upfront.
    for bad_path in ("../escape.txt", ".git/config", "/etc/passwd", "sub/../../escape.txt"):
        with pytest.raises(source_writeback.WritebackError, match="writeback.invalid"):
            source_writeback.apply_reviewed_changes(
                workspace,
                source,
                identity,
                [{"path": bad_path, "base_sha256": _sha("x"), "content": "y"}],
                request_id=str(uuid4()),
            )


def test_fault_injection_concurrent_editor_atomic_save_before_commit(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)
    base_text = "line 1\nline 2\nline 3\n"
    external_text = "external atomic editor save\n"

    def editor_atomic_replace(stage, _path):
        if stage == "before_commit":
            # Simulate an external editor doing atomic temp-file + rename right before Trellin commits.
            tmp = source / ".editor.tmp"
            tmp.write_text(external_text, encoding="utf-8")
            os.replace(tmp, source / "notes.tex")

    outcome = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha(base_text), "content": "agent edit\n"}],
        request_id=str(uuid4()),
        fault_hook=editor_atomic_replace,
    )
    assert outcome["status"] == "conflict"
    assert outcome["preserved_user_file"] is True
    assert outcome["fallback"] == "export_patch"
    assert (source / "notes.tex").read_text(encoding="utf-8") == external_text
    assert _temp_files(source) == []


def test_fault_injection_symlink_swap_and_root_rebind_and_interruption(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("do not overwrite\n", encoding="utf-8")
    base_text = "line 1\nline 2\nline 3\n"

    # 1. Symlink swap right before commit must abort and never touch outside target.
    def swap_to_symlink(stage, _path):
        if stage == "before_commit":
            (source / "notes.tex").unlink()
            os.symlink(outside, source / "notes.tex")

    symlink_outcome = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha(base_text), "content": "hijacked\n"}],
        request_id=str(uuid4()),
        fault_hook=swap_to_symlink,
    )
    assert symlink_outcome["status"] == "conflict"
    assert symlink_outcome["reason"] == "path_escape_or_symlink"
    assert outside.read_text(encoding="utf-8") == "do not overwrite\n"
    assert _temp_files(source) == []

    # Restore regular file for interruption + retry test.
    (source / "notes.tex").unlink()
    (source / "notes.tex").write_text(base_text, encoding="utf-8")

    # 2. Simulated process interruption before commit leaves zero temp files and allows clean retry.
    req_id = str(uuid4())

    def crash_before_commit(stage, _path):
        if stage == "before_commit":
            raise RuntimeError("simulated process interruption")

    with pytest.raises(RuntimeError, match="simulated process interruption"):
        source_writeback.apply_reviewed_changes(
            workspace,
            source,
            identity,
            [{"path": "notes.tex", "base_sha256": _sha(base_text), "content": "recovered edit\n"}],
            request_id=req_id,
            fault_hook=crash_before_commit,
        )
    assert (source / "notes.tex").read_text(encoding="utf-8") == base_text
    assert _temp_files(source) == []

    recovered = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha(base_text), "content": "recovered edit\n"}],
        request_id=req_id,
    )
    assert recovered["status"] == "applied"
    assert (source / "notes.tex").read_text(encoding="utf-8") == "recovered edit\n"

    # 3. Root replacement / identity change before commit aborts cleanly.
    replacement = tmp_path / "replacement-folder"
    replacement.mkdir()
    (replacement / "notes.tex").write_text("replacement content\n", encoding="utf-8")
    current_sha = _sha("recovered edit\n")

    def swap_root(stage, _path):
        if stage == "before_commit":
            source.rename(tmp_path / "moved-away")
            replacement.rename(source)

    rebound = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": current_sha, "content": "should not land\n"}],
        request_id=str(uuid4()),
        fault_hook=swap_root,
    )
    assert rebound["status"] == "root_unavailable"
    assert rebound["fallback"] == "export_patch"
    assert (source / "notes.tex").read_text(encoding="utf-8") == "replacement content\n"
    assert _temp_files(tmp_path / "moved-away") == []


def test_apply_reviewed_patch_unified_diff_and_conflict_fallback(tmp_path):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)
    original = "line 1\nline 2\nline 3\n"
    patch = (
        "--- a/notes.tex\n"
        "+++ b/notes.tex\n"
        "@@ -1,3 +1,3 @@\n"
        " line 1\n"
        "-line 2\n"
        "+line 2 patched\n"
        " line 3\n"
    )
    applied = source_writeback.apply_reviewed_patch(
        workspace,
        source,
        identity,
        base_files=[{"path": "notes.tex", "sha256": _sha(original)}],
        patch_body=patch,
        request_id=str(uuid4()),
    )
    assert applied["status"] == "applied"
    assert (source / "notes.tex").read_text(encoding="utf-8") == "line 1\nline 2 patched\nline 3\n"

    # Re-applying the stale patch after file changed returns conflict + export_patch fallback.
    stale = source_writeback.apply_reviewed_patch(
        workspace,
        source,
        identity,
        base_files=[{"path": "notes.tex", "sha256": _sha(original)}],
        patch_body=patch,
        request_id=str(uuid4()),
    )
    assert stale["status"] == "conflict"
    assert stale["reason"] == "base_mismatch"
    assert stale["fallback"] == "export_patch"
    assert (source / "notes.tex").read_text(encoding="utf-8") == "line 1\nline 2 patched\nline 3\n"


def test_allow_create_new_file_symlink_parent_and_platform_fallback(tmp_path, monkeypatch):
    workspace, source, identity = _setup_project(tmp_path)
    source_writeback.WritebackConsentStore(workspace).update(consented=True)

    # New file creation with allow_create=True succeeds once and conflicts if already present.
    created = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "sub/summary.md", "base_sha256": None, "allow_create": True, "content": "# Summary\n"}],
        request_id=str(uuid4()),
    )
    assert created["status"] == "applied"
    assert (source / "sub" / "summary.md").read_text(encoding="utf-8") == "# Summary\n"

    already_exists = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "sub/summary.md", "base_sha256": None, "allow_create": True, "content": "# Overwrite?\n"}],
        request_id=str(uuid4()),
    )
    assert already_exists["status"] == "conflict"
    assert already_exists["reason"] == "file_already_exists"
    assert (source / "sub" / "summary.md").read_text(encoding="utf-8") == "# Summary\n"

    # Symlink parent directory cannot be traversed.
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "target.txt").write_text("keep\n", encoding="utf-8")
    os.symlink(outside_dir, source / "linked")
    escaped = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "linked/target.txt", "base_sha256": _sha("keep\n"), "content": "bad\n"}],
        request_id=str(uuid4()),
    )
    assert escaped["status"] == "conflict"
    assert escaped["reason"] == "path_escape_or_symlink"
    assert (outside_dir / "target.txt").read_text(encoding="utf-8") == "keep\n"

    # Platform lacking safe descriptor conditional apply falls back cleanly to patch export.
    monkeypatch.setattr(desktop_source, "_DESCRIPTOR_IO", False)
    unsupported = source_writeback.apply_reviewed_changes(
        workspace,
        source,
        identity,
        [{"path": "notes.tex", "base_sha256": _sha("line 1\nline 2\nline 3\n"), "content": "x\n"}],
        request_id=str(uuid4()),
    )
    assert unsupported["status"] == "unsupported_platform"
    assert unsupported["fallback"] == "export_patch"
    assert unsupported["preserved_user_file"] is True

