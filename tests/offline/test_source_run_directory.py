"""The bound folder and the exact reviewed Squad delivery survive durable local staging."""

from hashlib import sha256
import os
import subprocess
from uuid import uuid4

import pytest

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows import source_run_directory as runs
from research_multiplier.workflows.agent_work_git import isolated_git_environment
from research_multiplier.workflows.desktop_source import source_identity


pytestmark = [pytest.mark.offline, pytest.mark.skipif(os.name != "posix", reason="requires POSIX file descriptors")]


def _git(root, *args):
    return subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
                           "-c", "commit.gpgsign=false", *args], cwd=root, env=isolated_git_environment(),
                          check=True, capture_output=True, timeout=10)


def _fixture(tmp_path, git):
    anchor, source = tmp_path.resolve() / "library", tmp_path.resolve() / "source"
    anchor.mkdir()
    source.mkdir()
    selected = source / "notes" / "one.txt"
    selected.parent.mkdir()
    selected.write_bytes(b"Original\r\n")
    (source / "unselected.txt").write_text("Private")
    if git:
        _git(source, "init")
        _git(source, "add", "--all")
        _git(source, "commit", "-m", "Synthetic original")
    revision, project, run, ref = (str(uuid4()) for _ in range(4))
    binding = {"source_root": source, "source_identity": source_identity(source), "source_revision": revision}
    files = [{"path": "notes/one.txt", "text": "Original\r\n", "sha256": sha256(selected.read_bytes()).hexdigest(),
              "reference_id": ref, "reference_revision": str(uuid4())}]
    return anchor, project, run, binding, files


@pytest.mark.parametrize("git", [False, True])
def test_run_uses_only_authorized_files_and_reopens_its_exact_delivery(tmp_path, git):
    anchor, project, run, binding, files = _fixture(tmp_path, git)
    directory = runs.describe(binding, "isolated", binding["source_revision"], files)
    assert directory["kind"] == ("worktree" if git else "copy") and list(anchor.iterdir()) == []
    if git:
        _git(binding["source_root"], "commit", "--allow-empty", "-m", "Later HEAD")
    args = anchor, project, run, binding, directory, files
    assert runs.use(*args, None) == files
    checkout, = anchor.rglob("checkout")
    target = checkout / files[0]["path"]
    assert target.read_bytes() == b"Original\r\n"
    assert (checkout / "unselected.txt").exists() == git
    replacement = [{"reference_id": files[0]["reference_id"], "content": "First\n"}]
    runs.use(*args, None, result="a"*64, changes=replacement)
    assert target.read_bytes() == b"First\n"
    versions = fingerprint(runs.delivery_file_versions(files, replacement))
    assert runs.use(*args, "a"*64, expected_versions=versions) == files
    with pytest.raises(LibraryError, match="storage-stale"):
        runs.use(*args, "c"*64)
    second = [{**replacement[0], "content": "Second\n"}]
    runs.use(*args, "a"*64, expected_versions=versions, result="b"*64, changes=second)
    versions = fingerprint(runs.delivery_file_versions(files, second))
    assert target.read_bytes() == b"Second\n" and runs.use(*args, "b"*64, expected_versions=versions) == files
    target.write_text("User edits")
    with pytest.raises(LibraryError, match="storage-stale"):
        runs.use(*args, "b"*64, expected_versions=versions)
    assert target.read_text() == "User edits" and (binding["source_root"] / files[0]["path"]).read_bytes() == b"Original\r\n"


def test_direct_does_not_allocate_and_dirty_git_cannot_represent_approved_base(tmp_path):
    anchor, project, run, binding, files = _fixture(tmp_path, True)
    directory = runs.describe(binding, "direct", binding["source_revision"], files)
    assert runs.use(anchor, project, run, binding, directory, files, None) == files
    assert list(anchor.iterdir()) == []
    changed = [{**files[0], "text": "Dirty", "sha256": sha256(b"Dirty").hexdigest()}]
    (binding["source_root"] / files[0]["path"]).write_text("Dirty")
    with pytest.raises((LibraryError, ValueError)):
        runs.describe(binding, "isolated", binding["source_revision"], changed)
    with pytest.raises(LibraryError):
        runs.use(anchor, project, run, binding, directory, files, None)
    assert list(anchor.iterdir()) == []


def test_symlink_in_copy_never_changes_external_file(tmp_path):
    anchor, project, run, binding, files = _fixture(tmp_path, False)
    directory = runs.describe(binding, "isolated", binding["source_revision"], files)
    args = anchor, project, run, binding, directory, files
    runs.use(*args, None)
    checkout, = anchor.rglob("checkout")
    path = checkout / files[0]["path"]
    path.unlink()
    source = binding["source_root"] / files[0]["path"]
    path.symlink_to(source)
    with pytest.raises(LibraryError):
        runs.use(*args, None, result="a"*64, changes=[{"reference_id": files[0]["reference_id"], "content":"Edit"}])
    assert source.read_bytes() == b"Original\r\n"


def test_local_manifest_cannot_change_the_immutable_reviewed_files(tmp_path):
    anchor, project, run, binding, files = _fixture(tmp_path, False)
    directory = runs.describe(binding, "isolated", binding["source_revision"], files)
    args = anchor, project, run, binding, directory, files
    runs.use(*args, None)
    changes = [{"reference_id": files[0]["reference_id"], "content": "Approved"}]
    receipt = "a" * 64
    runs.use(*args, None, result=receipt, changes=changes)
    versions = fingerprint(runs.delivery_file_versions(files, changes))
    checkout, = anchor.rglob("checkout")
    marker = checkout.parent / "delivery.json"
    record = runs.read_metadata(marker)
    (checkout / files[0]["path"]).write_bytes(b"Substitution")
    runs.publish_metadata(marker, {**record, "files": {files[0]["path"]: sha256(b"Substitution").hexdigest()}})
    with pytest.raises(LibraryError, match="storage-stale"):
        runs.use(*args, receipt, expected_versions=versions)


def test_interrupted_copy_resumes_before_directory_publication(tmp_path, monkeypatch):
    anchor, project, run, binding, files = _fixture(tmp_path, False)
    directory = runs.describe(binding, "isolated", binding["source_revision"], files)
    args = anchor, project, run, binding, directory, files
    populate = runs._populate

    def interrupt(*args):
        populate(*args)
        raise OSError("interrupted before publication")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(runs, "_populate", interrupt)
        with pytest.raises(OSError, match="before publication"):
            runs.use(*args, None)
    assert not list(anchor.rglob("checkout"))
    assert runs.use(*args, None) == files
    checkout, = anchor.rglob("checkout")
    assert (checkout / files[0]["path"]).read_bytes() == b"Original\r\n"
