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


def _delivered(tmp_path, git):
    anchor, project, run, binding, files = _fixture(tmp_path, git)
    directory = runs.describe(binding, "isolated", binding["source_revision"], files)
    args = anchor, project, run, binding, directory, files
    changes = [{"reference_id": files[0]["reference_id"], "content": "Accepted"}]
    runs.use(*args, None, result="a" * 64, changes=changes)
    checkout, = anchor.rglob("checkout")
    return (*args, "a" * 64, fingerprint(runs.delivery_file_versions(files, changes)), "b" * 64), checkout


@pytest.mark.parametrize("git", [False, True])
def test_retirement_preserves_concurrent_writes_and_recovers_after_publication(tmp_path, monkeypatch, git):
    args, checkout = _delivered(tmp_path, git)
    target = checkout / args[5][0]["path"]
    directory_identity = source_identity(checkout)
    assert runs.retire(*args, confirm=False) == "ready" and target.is_file()
    publish = runs.publish_metadata

    def interrupt(path, doc):
        if doc.get("retirement", {}).get("state") == "retired":
            raise OSError("interrupted after move")
        publish(path, doc)

    with target.open("ab") as writer, monkeypatch.context() as patch:
        patch.setattr(runs, "publish_metadata", interrupt)
        with pytest.raises(OSError, match="interrupted after move"):
            runs.retire(*args, confirm=True)
        writer.write(b" concurrent change")
    assert not checkout.exists()
    preserved = checkout.with_name("retired-checkout")
    assert source_identity(preserved) == directory_identity
    assert (preserved / args[5][0]["path"]).read_bytes() == b"Accepted concurrent change"
    if git:
        registration = _git(args[3]["source_root"], "worktree", "list", "--porcelain").stdout
        assert os.fsencode(preserved) in registration and os.fsencode(checkout) not in registration
    assert runs.retire(*args, confirm=True) == runs.retire(*args, confirm=True) == "retired_preserved"
    with pytest.raises(LibraryError, match="storage-stale"):
        runs.use(*args[:6], None)
    assert (args[3]["source_root"] / args[5][0]["path"]).read_bytes() == b"Original\r\n"


@pytest.mark.parametrize("git", [False, True])
@pytest.mark.parametrize("conflict", ["edited", "foreign", "directory", "destination", "receipt", "binding"])
def test_retirement_leaves_foreign_data_and_wrong_receipts_in_place(tmp_path, git, conflict):
    args, checkout = _delivered(tmp_path, git)
    target = checkout / args[5][0]["path"]
    if conflict == "edited":
        target.write_text("Foreign")
    elif conflict == "foreign":
        (checkout / "foreign.txt").write_text("Foreign")
        if git:
            (args[3]["source_root"] / ".git" / "info" / "exclude").write_text("foreign.txt\n")
    elif conflict == "directory":
        (checkout / "empty").mkdir()
    elif conflict == "destination":
        checkout.with_name("retired-checkout").mkdir()
    elif conflict == "receipt":
        args = (*args[:6], "c" * 64, *args[7:])
    else:
        args = (*args[:3], {**args[3], "source_revision": str(uuid4())}, *args[4:])
    with pytest.raises(LibraryError):
        runs.retire(*args, confirm=True)
    assert target.is_file()
    if conflict == "edited":
        assert target.read_text() == "Foreign"
    elif conflict == "foreign":
        assert (checkout / "foreign.txt").read_text() == "Foreign"
    assert "retirement" not in runs.read_metadata(checkout.parent / "delivery.json")


def test_recovers_git_move_interrupted_before_backlink(tmp_path, monkeypatch):
    args, checkout = _delivered(tmp_path, True)
    run_git = runs.worktree._Git.run

    def stop_after_rename(self, root, *command, **options):
        if command[:2] == ("worktree", "move"):
            runs._preserve_copy(checkout, checkout.with_name("retired-checkout"))
            raise OSError("after native rename")
        return run_git(self, root, *command, **options)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(runs.worktree._Git, "run", stop_after_rename)
        with pytest.raises(OSError, match="after native rename"):
            runs.retire(*args, confirm=True)
    assert runs.retire(*args, confirm=False) == "retiring" and not checkout.exists()
    assert runs.retire(*args, confirm=True) == "retired_preserved"
    assert (checkout.with_name("retired-checkout") / args[5][0]["path"]).read_bytes() == b"Accepted"


@pytest.mark.parametrize("git", [False, True])
def test_destination_claimed_during_retirement_stays_with_its_owner(tmp_path, monkeypatch, git):
    args, checkout = _delivered(tmp_path, git)
    destination = checkout.with_name("retired-checkout")
    publish = runs.publish_metadata

    def claim_destination(path, doc):
        publish(path, doc)
        if doc.get("retirement", {}).get("state") == "retiring":
            destination.mkdir()
            (destination / "foreign").write_text("Other work")

    monkeypatch.setattr(runs, "publish_metadata", claim_destination)
    with pytest.raises(LibraryError):
        runs.retire(*args, confirm=True)
    assert (checkout / args[5][0]["path"]).read_bytes() == b"Accepted"
    assert list(destination.iterdir()) == [destination / "foreign"]
