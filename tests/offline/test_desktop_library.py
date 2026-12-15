"""The default library and checked move must preserve project identity."""

from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID, uuid4

import pytest

from research_multiplier.cli import main
from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import LOCATION_FILE, MANAGED_FILE, LibraryError, workspace_registration
from research_multiplier.workbench import desktop
from research_multiplier.workflows import desktop_library, desktop_references, desktop_source
from research_multiplier.workflows.desktop_workspace import WorkspaceCreationError


pytestmark = [pytest.mark.offline, pytest.mark.skipif(os.name != "posix", reason="Mac file lease behavior.")]


@pytest.fixture
def library(monkeypatch, tmp_path):
    def create(workspace, *, minimal=False):
        assert minimal
        result = paths.initialize_workspace(workspace, minimal=minimal)
        paths.bind_database(result, uuid4())
        return result

    def check(workspace, row):
        assert str(paths.workspace_id(workspace)) == row["id"]
        assert str(paths.database_id(workspace)) == row["database"]

    monkeypatch.setattr(desktop_library, "create_workspace", create)
    monkeypatch.setattr(desktop_library, "_check_binding", check)
    monkeypatch.setenv("RM_TRELLIN_HOME", str(tmp_path / "app support"))
    return desktop_library.Library()


def test_first_start_creates_one_minimal_default_and_keeps_old_folders(library, tmp_path):
    anchor = library.anchor
    assert not anchor.exists()
    legacy = paths.initialize_workspace(tmp_path / "legacy" / "Trellin")
    paths.bind_database(legacy, uuid4())
    legacy_text = legacy / "inputs" / "source.md"
    legacy_text.write_text("Existing research")

    # Merely resolving an old session need not initialize a library.
    assert library.resolve_existing(legacy) == legacy
    assert not anchor.exists()
    default = library.open_default()
    assert desktop_library.Library().open_default() == default
    assert default.parent == anchor / "Library" / "Workspaces"
    assert not any((default / item).exists() for item in paths.WORKSPACE_DIRECTORIES)

    captured = library.register_external(legacy)
    assert library.register_external(legacy) == captured
    named = library.create("Other theorem")
    state = library.status()
    assert state["default_id"] == str(paths.workspace_id(default))
    assert [
        (row["name"], row["path"], row["managed"]) for row in state["projects"]
    ] == [("My research", str(default), True), ("legacy", str(legacy), False), ("Other theorem", str(named), True)]
    assert legacy_text.read_text() == "Existing research"
    assert not (legacy / MANAGED_FILE).exists()
    assert len({paths.database_id(workspace) for workspace in (default, legacy, named)}) == 3
    assert library.describe(legacy)["id"] == str(paths.workspace_id(legacy))


def test_cli_init_creates_inputs_when_first_used(library):
    workspace = library.open_default()
    draft = workspace / "inputs" / "question.json"
    assert not draft.parent.exists()
    assert main(["--workspace", str(workspace), "init", str(draft)]) == 0
    assert json.loads(draft.read_text())["kind"] == "open"
    assert not (workspace / "runs").exists()


def test_default_retries_the_same_provision_after_postgres_is_available(monkeypatch, library):
    slots = []
    create = desktop_library.create_workspace

    def launch(workspace, *, minimal=False):
        slots.append(workspace)
        if len(slots) == 1:
            raise WorkspaceCreationError("create-postgres")
        return create(workspace, minimal=minimal)

    monkeypatch.setattr(desktop_library, "create_workspace", launch)
    with pytest.raises(LibraryError, match="create-postgres"):
        library.open_default()
    assert library.status()["projects"] == []
    assert slots[0] == library.open_default() == slots[1]


def test_default_retries_after_incomplete_provision_without_touching_its_files(monkeypatch, library):
    create = desktop_library.create_workspace
    interrupted = []

    def launch(workspace, *, minimal=False):
        if not interrupted:
            interrupted.append(workspace)
            workspace.mkdir()
            (workspace / "unfinished").write_text("Retain for recovery")
            raise WorkspaceCreationError("create-failed")
        return create(workspace, minimal=minimal)

    monkeypatch.setattr(desktop_library, "create_workspace", launch)
    with pytest.raises(LibraryError, match="create-failed"):
        library.open_default()
    recovered = library.open_default()
    assert recovered != interrupted[0]
    assert library.open_default() == recovered
    assert (interrupted[0] / "unfinished").read_text() == "Retain for recovery"
    assert [item["path"] for item in library.status()["projects"]] == [str(recovered)]


def test_complete_unpublished_default_is_reused_after_transient_database_failure(monkeypatch, library, tmp_path):
    create = desktop_library.create_workspace
    check = desktop_library._check_binding
    pending = []
    saved_login = tmp_path / "existing-login"
    monkeypatch.setattr(desktop_library.credentials, "location", lambda _: saved_login)

    def launch(workspace, *, minimal=False):
        pending.append(workspace)
        create(workspace, minimal=minimal)
        saved_login.touch()
        raise WorkspaceCreationError("create-failed")

    def unavailable(*_):
        raise LibraryError("storage-database")

    monkeypatch.setattr(desktop_library, "create_workspace", launch)
    with pytest.raises(LibraryError, match="create-failed"):
        library.open_default()
    monkeypatch.setattr(desktop_library, "_check_binding", unavailable)
    with pytest.raises(LibraryError, match="storage-database"):
        library.open_default()
    monkeypatch.setattr(desktop_library, "_check_binding", check)
    assert library.open_default() == pending[0]
    assert len(pending) == 1


def test_incidental_external_alias_does_not_block_managed_library(library, tmp_path):
    default = library.open_default()
    legacy = paths.initialize_workspace(tmp_path / "old" / "Trellin")
    paths.bind_database(legacy, uuid4())
    saved = library.register_external(legacy)
    relocated_parent = legacy.parent.rename(tmp_path / "relocated")
    legacy.parent.symlink_to(relocated_parent, target_is_directory=True)

    assert library.open_default() == default
    assert library.resolve_project(saved["id"]) == relocated_parent / legacy.name
    assert library.register_external(relocated_parent / legacy.name) == saved
    move = library.preview(tmp_path / "new library")
    assert move["project_count"] == 1


def test_sidebar_preflight_rejects_a_reused_registered_path(library, tmp_path, monkeypatch, capsys):
    external = paths.initialize_workspace(tmp_path / "external")
    paths.bind_database(external, uuid4())
    registered = library.register_external(external)
    monkeypatch.setattr(sys, "argv", ["desktop", "--storage-resolve", registered["id"]])
    assert desktop.main() == 0
    assert json.loads(capsys.readouterr().out) == {"version": 1, "status": "ready", "workspace": str(external)}

    with monkeypatch.context() as unavailable:
        def offline(_path, _row):
            raise LibraryError("storage-database")

        unavailable.setattr(desktop_library, "_check_binding", offline)
        assert desktop.main() == 2
        assert json.loads(capsys.readouterr().out) == {"version": 1, "status": "error", "code": "storage-database"}

    external.rename(tmp_path / "moved")
    replacement = paths.initialize_workspace(external)
    paths.bind_database(replacement, uuid4())
    assert desktop.main() == 2
    assert json.loads(capsys.readouterr().out) == {"version": 1, "status": "error", "code": "storage-verification"}


def test_default_recovers_after_registry_publication_interruption(library):
    root = library.anchor / "Library"
    (root / "Workspaces").mkdir(parents=True)
    interrupted = root / ".trellin-failed"
    interrupted.write_bytes(b'{"incomplete')
    assert library.open_default().parent == root / "Workspaces"
    assert interrupted.read_bytes() == b'{"incomplete'


def test_move_preserves_workspace_ids_bytes_and_external_registration(library, tmp_path):
    default = library.open_default()
    secondary = library.create("Second theorem")
    legacy = paths.initialize_workspace(tmp_path / "legacy")
    paths.bind_database(legacy, uuid4())
    library.register_external(legacy)
    for index, workspace in enumerate((default, secondary)):
        (workspace / "objects").mkdir()
        (workspace / "objects" / "receipt.json").write_text(json.dumps({"evidence": f"receipt-{index}"}))

    destination = tmp_path / "other disk" / "Trellin Library"
    destination.parent.mkdir()
    preview = library.preview(destination)
    assert preview["project_count"] == 2
    assert not destination.exists()
    moved = library.move(destination, preview["sha256"])
    assert moved["root"] == str(destination)
    assert moved["backup"] == str(default.parent.parent)
    assert library.status()["root"] == str(destination)
    for workspace in (default, secondary):
        new = library.resolve_existing(workspace)
        assert new == destination / "Workspaces" / workspace.name
        assert library.resolve_project(str(paths.workspace_id(workspace))) == new
        assert (workspace / "objects" / "receipt.json").read_bytes() == (new / "objects" / "receipt.json").read_bytes()
        assert paths.database_id(new) == paths.database_id(workspace)
        with paths.use_workspace(new, strict=True):
            assert paths.active_workspace() == new
        with pytest.raises(LibraryError, match="storage-stale"), paths.use_workspace(workspace, strict=True):
            pytest.fail("A stale path must not reopen the retired copy for writes.")
        with pytest.raises(LibraryError, match="storage-stale"):
            paths.initialize_workspace(workspace)
    assert library.resolve_existing(legacy) == legacy
    assert library.describe(legacy)["path"] == str(legacy)
    assert not (destination / legacy.name).exists()


def test_move_refuses_stale_plan_busy_workspace_link_and_failed_binding(monkeypatch, library, tmp_path):
    workspace = library.open_default()
    source_info = library.status()
    target = tmp_path / "moved"
    preview = library.preview(target)
    with paths.use_workspace(workspace, strict=True):
        with pytest.raises(LibraryError, match="storage-busy"):
            library.move(target, preview["sha256"])

    file = workspace / "new.md"
    file.write_text("Changing source")
    with pytest.raises(LibraryError, match="storage-stale"):
        library.move(target, preview["sha256"])
    assert library.status() == source_info

    link = workspace / "linked notes"
    link.symlink_to(file)
    with pytest.raises(LibraryError, match="storage-verification"):
        library.preview(target)
    link.unlink()

    def reject(*_):
        raise LibraryError("storage-database")

    monkeypatch.setattr(desktop_library, "_check_binding", reject)
    preview = library.preview(target)
    with pytest.raises(LibraryError, match="storage-database"):
        library.move(target, preview["sha256"])
    assert not target.exists()
    assert list(tmp_path.glob(".trellin-move-*")) == []
    assert file.read_text() == "Changing source"
    assert library.open_default() == workspace


def test_initialized_status_preview_and_describe_share_active_workspace_lease(library, tmp_path):
    workspace = library.open_default()
    target = tmp_path / "moved"
    with paths.use_workspace(workspace, strict=True):
        state = library.status()
        assert state["projects"] == [library.describe(workspace) | {"default": True, "hidden": False}]
        assert library.preview(target)["project_count"] == 1


def test_move_does_not_use_nonempty_nested_or_program_destination(library, tmp_path):
    workspace = library.open_default()
    occupied = tmp_path / "already exists"
    occupied.mkdir()
    planted = occupied / "keep.md"
    planted.write_text("Keep")
    package = tmp_path / "Example.app"
    package.mkdir()
    for target in (occupied, workspace / "copy", workspace.parent / "copy", library.anchor,
                   package / "copy", Path("relative"), tmp_path / "missing parent" / "copy"):
        with pytest.raises(LibraryError, match="storage-destination"):
            library.preview(target)
    assert planted.read_text() == "Keep"


def test_failed_commit_keeps_original_registered_and_validated_copy(monkeypatch, library, tmp_path):
    workspace = library.open_default()
    target = tmp_path / "validated"
    preview = library.preview(target)
    save = desktop_library.publish_metadata

    def fail_pointer(file, document):
        if file.name == LOCATION_FILE:
            raise OSError("Simulate a local pointer publication failure")
        save(file, document)

    monkeypatch.setattr(desktop_library, "publish_metadata", fail_pointer)
    with pytest.raises(LibraryError, match="storage-unavailable"):
        library.move(target, preview["sha256"])
    assert library.open_default() == workspace
    assert library.status()["root"] == str(workspace.parent.parent)
    saved_copy = target / "Workspaces" / workspace.name
    assert workspace_registration(saved_copy) == workspace_registration(workspace)
    assert paths.workspace_id(saved_copy) == paths.workspace_id(workspace)
    with paths.use_workspace(workspace, strict=True):
        assert paths.active_workspace() == workspace


def test_missing_location_cannot_activate_retained_copy(library, tmp_path):
    workspace = library.open_default()
    target = tmp_path / "validated"
    library.move(target, library.preview(target)["sha256"])
    (library.anchor / LOCATION_FILE).unlink()
    with pytest.raises(LibraryError, match="storage-unavailable"), paths.use_workspace(workspace, strict=True):
        pytest.fail("A retained copy must remain inactive when the control pointer is missing.")
    with pytest.raises(LibraryError, match="storage-invalid"):
        library.open_default()


def test_a_project_from_another_library_home_opens_a_new_default_library(monkeypatch, library, tmp_path):
    # #285: a trial build with the same bundle identifier saved a project of its own library home.
    monkeypatch.setenv("RM_TRELLIN_HOME", str(tmp_path / "trial home"))
    other = desktop_library.Library().open_default()
    monkeypatch.setenv("RM_TRELLIN_HOME", str(library.anchor))
    assert not library.anchor.exists()

    opened = []

    class Server:
        launch_url = "test"

        def __init__(self, workspace):
            self.workspace = Path(workspace)

        def serve_forever(self, *, poll_interval):
            pass

        def shutdown(self):
            pass

    def open_project(path, _resources, *, expected_project):
        opened.append(Path(path))
        return Server(path)

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "credentials"))
    monkeypatch.setattr(desktop, "_open", open_project)
    monkeypatch.setattr(desktop.shutil, "which", lambda _: "/fixture/lean")
    failures = []
    for launch in ({"workspace_path": str(other)}, {"workspace_path": None, "project_id": paths.workspace_id(other)}):
        output = StringIO()
        assert desktop.run(lifetime=BytesIO(), output=output, library=desktop_library.Library(), **launch) == 0
        reply = json.loads(output.getvalue())
        default = Path(desktop_library.Library().status()["projects"][0]["path"])
        assert default.parent == library.anchor / "Library" / "Workspaces"
        assert (reply["workspace"], reply["name"]) == (str(default), "My research")
        failures.append(reply["reopen_failed"])
    # First launch: the library did not exist yet. Second: it exists but does not hold that project.
    assert failures == ["storage-unavailable", "storage-project"]
    assert other not in opened
    # The trial library is left as it was.
    assert desktop_library.Library(tmp_path / "trial home").status()["projects"][0]["path"] == str(other)


# #302: the default project has a name of its own, leaves the switcher while empty, and projects can be
# renamed or removed from the list without touching their folders.

def _registry(library):
    return json.loads((library.anchor / "Library" / "registry.json").read_text())


def test_an_older_default_named_library_is_renamed_on_the_next_launch(library):
    default = library.open_default()
    registry = _registry(library)
    registry["projects"][0]["name"] = "Library"
    (library.anchor / "Library" / "registry.json").write_text(json.dumps(registry))
    assert [row["name"] for row in library.status()["projects"]] == ["My research"]
    assert _registry(library)["projects"][0]["name"] == "My research"
    # A researcher's own project named Library keeps its name.
    library.create("Library")
    assert [row["name"] for row in library.status()["projects"]] == ["My research", "Library"]
    assert library.open_default() == default


def test_the_empty_default_is_hidden_only_once_another_project_exists(library, tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_library, "_has_claims", lambda _row: False)
    default = library.open_default()
    assert [row["hidden"] for row in library.status()["projects"]] == [False]
    library.create("Own research")
    state = library.status()
    assert [(row["name"], row["default"], row["hidden"]) for row in state["projects"]] == [
        ("My research", True, True), ("Own research", False, False),
    ]
    # Inputs or claims make the default a project of its own again.
    (default / "inputs").mkdir()
    (default / "inputs" / "notes.md").write_text("Notes")
    assert library.status()["projects"][0]["hidden"] is False
    (default / "inputs" / "notes.md").unlink()
    monkeypatch.setattr(desktop_library, "_has_claims", lambda _row: True)
    assert library.status()["projects"][0]["hidden"] is False
    # It stays the fallback either way.
    assert library.open_default() == default


def test_an_unreadable_database_keeps_the_default_listed(library, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no logins"))
    library.open_default()
    library.create("Own research")
    # No saved login for this project: the claim check cannot answer, so nothing is hidden.
    assert [row["hidden"] for row in library.status()["projects"]] == [False, False]


def test_projects_are_renamed_and_removed_without_touching_their_folders(library, tmp_path):
    default = library.open_default()
    external = paths.initialize_workspace(tmp_path / "external")
    paths.bind_database(external, uuid4())
    outside = library.register_external(external)
    managed = library.create("Draft")
    managed_id = str(paths.workspace_id(managed))

    assert library.rename(outside["id"], "  Field notes ")["name"] == "Field notes"
    with pytest.raises(LibraryError, match="storage-project"):
        library.rename(outside["id"], " ")
    with pytest.raises(LibraryError, match="storage-project"):
        library.rename(str(uuid4()), "Missing")

    with pytest.raises(LibraryError, match="storage-project"):
        library.unregister(str(paths.workspace_id(default)))
    assert library.unregister(outside["id"])["name"] == "Field notes"
    assert library.unregister(managed_id)["name"] == "Draft"
    assert [row["name"] for row in library.status()["projects"]] == ["My research"]
    assert external.is_dir() and paths.workspace_id(external) is not None
    assert managed.is_dir() and workspace_registration(managed) is not None

    # Opening a removed folder again puts it back in the list: the managed one under its last name.
    assert library.resolve_existing(managed) == managed
    assert library.register_external(external)["name"] == "external"
    assert [row["name"] for row in library.status()["projects"]] == ["My research", "Draft", "external"]
    assert library.unregister(managed_id)["name"] == "Draft"
    library.resolve_existing(managed)
    assert not json.loads((library.anchor / "Library" / "removed.json").read_text())["projects"]


def test_storage_cli_renames_and_removes(library, monkeypatch, capsys):
    library.open_default()
    project = str(paths.workspace_id(library.create("Draft")))
    monkeypatch.setattr(sys, "argv", ["desktop", "--storage-rename", project, "Thesis"])
    assert desktop.main() == 0
    assert json.loads(capsys.readouterr().out)["project"]["name"] == "Thesis"
    monkeypatch.setattr(sys, "argv", ["desktop", "--storage-remove", project])
    assert desktop.main() == 0
    assert json.loads(capsys.readouterr().out)["project"]["id"] == project
    monkeypatch.setattr(sys, "argv", ["desktop", "--storage-remove", project])
    assert desktop.main() == 2
    assert json.loads(capsys.readouterr().out) == {"version": 1, "status": "error", "code": "storage-project"}


def _stub_desktop_open(monkeypatch, tmp_path):
    opened = []

    class Server:
        launch_url = "test"

        def __init__(self, workspace):
            self.workspace = Path(workspace)

        def serve_forever(self, *, poll_interval):
            pass

        def shutdown(self):
            pass

    def open_project(path, _resources, *, expected_project):
        opened.append(Path(path))
        return Server(path)

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "credentials"))
    monkeypatch.setattr(desktop, "_open", open_project)
    monkeypatch.setattr(desktop.shutil, "which", lambda _: "/fixture/lean")
    return opened


def test_blank_project_launch_retry_reuses_registered_id(monkeypatch, library, tmp_path, capsys):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    open_project = desktop._open

    def fail_first_open(path, resources, *, expected_project):
        monkeypatch.setattr(desktop, "_open", open_project)
        raise desktop._StartError("startup")

    def create(name, operation):
        monkeypatch.setattr(sys, "argv", ["desktop", "--new-managed", name, str(operation)])
        monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO()))
        code = desktop.main()
        return code, json.loads(capsys.readouterr().out)

    monkeypatch.setattr(desktop, "_open", fail_first_open)
    operation = uuid4()
    assert create("Synthetic project", operation) == (2, {"version": 1, "status": "error", "code": "startup"})
    original, = library.status()["projects"]
    code, ready = create("Synthetic project", operation)
    assert (code, ready["project_id"], ready["workspace"]) == (0, original["id"], original["path"])
    assert opened == [Path(original["path"])]
    assert library.status()["projects"] == [original]

    assert create("Changed title", operation) == (2, {"version": 1, "status": "error", "code": "storage-stale"})
    code, second = create("Synthetic project", uuid4())
    assert code == 0 and second["project_id"] != original["id"]
    assert len(library.status()["projects"]) == 2


def test_blank_project_retry_after_provisioning_failure(monkeypatch, library):
    provision = desktop_library.create_workspace
    destinations = []

    def create(workspace, *, minimal=False):
        destinations.append(workspace)
        if len(destinations) == 1:
            raise WorkspaceCreationError("create-postgres")
        return provision(workspace, minimal=minimal)

    monkeypatch.setattr(desktop_library, "create_workspace", create)
    operation = uuid4()
    with pytest.raises(LibraryError, match="create-postgres"):
        library.create("A blank project", operation_id=str(operation))
    assert library.status()["projects"] == []
    workspace = library.create("A blank project", operation_id=str(operation))
    assert destinations == [workspace, workspace]
    assert library.create("A blank project", operation_id=str(operation)) == workspace
    assert len(destinations) == 2


def test_retry_recovers_provisioned_unpublished_blank_project(monkeypatch, library):
    publish = library._write_managed_marker

    def interrupt(*args, **kwargs):
        monkeypatch.setattr(library, "_write_managed_marker", publish)
        raise LibraryError("storage-unavailable")

    monkeypatch.setattr(library, "_write_managed_marker", interrupt)
    operation = uuid4()
    with pytest.raises(LibraryError, match="storage-unavailable"):
        library.create("An interrupted project", operation_id=str(operation))
    original = library.anchor / "Library" / "Workspaces" / str(operation)
    identity = paths.workspace_id(original)
    assert identity is not None
    monkeypatch.setattr(desktop_library.credentials, "read",
                        lambda identifier: dict.fromkeys(desktop_library.credentials.KEYS, "fixture"))
    assert library.create("An interrupted project", operation_id=str(operation)) == original
    registered, = library.status()["projects"]
    assert registered["id"] == str(identity)


def test_schema_recovery_can_open_an_exact_alternative_without_reopening_default(monkeypatch, library, tmp_path, capsys):
    default = library.open_default()
    alternative = library.create("Synthetic alternative")
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    open_project = desktop._open

    def open_without_default(path, resources, *, expected_project):
        if Path(path) == default:
            opened.append(default)
            raise desktop._StartError("schema")
        return open_project(path, resources, expected_project=expected_project)

    def launch(*args):
        monkeypatch.setattr(sys, "argv", ["desktop", *args])
        monkeypatch.setattr(sys, "stdin", TextIOWrapper(BytesIO()))
        code = desktop.main()
        return code, json.loads(capsys.readouterr().out)

    monkeypatch.setattr(desktop, "_open", open_without_default)
    before = _folder_snapshot(default)
    assert launch("--reopen") == (2, {
        "version": 1, "status": "error", "code": "schema", "workspace": str(default),
    })
    assert opened == [default]

    alternative_id = str(paths.workspace_id(alternative))
    code, reply = launch("--open-registered-project", alternative_id)
    assert code == 0 and (reply["project_id"], reply["workspace"]) == (alternative_id, str(alternative))
    assert opened == [default, alternative]

    library.unregister(alternative_id)
    assert launch("--open-registered-project", alternative_id) == (2, {
        "version": 1, "status": "error", "code": "storage-project",
    })
    assert opened == [default, alternative]
    assert _folder_snapshot(default) == before
    assert len(library.status()["projects"]) == 1


def test_deleted_registry_and_lock_file_rebuild_all_managed_projects(library, tmp_path):
    default = library.open_default()
    second = library.create("Second theorem")
    renamed = library.create("Initial title")
    library.rename(str(paths.workspace_id(renamed)), "Field notes")
    removed = library.create("Unregistered draft")
    library.unregister(str(paths.workspace_id(removed)))

    # Leave an incomplete folder without a managed marker; repair must preserve it untouched.
    root = library.anchor / "Library"
    incomplete = root / "Workspaces" / str(uuid4())
    incomplete.mkdir()
    (incomplete / "keep.txt").write_text("Pending")

    (root / "registry.json").unlink()
    (library.anchor / ".library.lock").unlink()

    rebuilt = library.status()
    assert rebuilt["default_id"] == str(paths.workspace_id(default))
    assert {(row["id"], row["name"], row["path"], row["default"]) for row in rebuilt["projects"]} == {
        (str(paths.workspace_id(default)), "My research", str(default), True),
        (str(paths.workspace_id(second)), "Second theorem", str(second), False),
        (str(paths.workspace_id(renamed)), "Field notes", str(renamed), False),
    }
    assert library.open_default() == default
    assert library.resolve_project(str(paths.workspace_id(second))) == second
    assert (incomplete / "keep.txt").read_text() == "Pending"


def _select_folder(library, folder):
    output = StringIO()
    code = desktop.run(str(folder), BytesIO(), output, select=True, library=library)
    return code, json.loads(output.getvalue())


def _storage_source_command(monkeypatch, capsys, flag, project, request=None):
    payload = json.dumps(request).encode("utf-8") if request is not None else b""
    with monkeypatch.context() as command, TextIOWrapper(BytesIO(payload), encoding="utf-8") as stdin:
        command.setattr(sys, "argv", ["desktop", flag, project])
        command.setattr(sys, "stdin", stdin)
        result = desktop.main()
    return result, json.loads(capsys.readouterr().out)


def _source_reference_process(operation, project, request=None):
    process = subprocess.run(
        [sys.executable, "-m", "research_multiplier.workbench.desktop", f"--storage-{operation}", project],
        cwd=Path(__file__).resolve().parents[2],
        input=json.dumps(request) if request is not None else "",
        capture_output=True, text=True, check=False, timeout=15,
    )
    assert not process.stderr
    return process.returncode, json.loads(process.stdout)


def _source_reference_reply(source):
    return 0, {"version": 1, "status": "ready", "source": source}


def _expect_storage_source(result, project, folder, status="available"):
    code, reply = result
    assert code == 0
    revision = reply["source"]["revision"]
    assert str(UUID(revision)) == revision
    expected = {"source_id": project, "root": str(folder), "status": status, "revision": revision}
    assert reply == {"version": 1, "status": "ready", "source": expected}
    return expected


def _folder_snapshot(root):
    return {
        entry.relative_to(root): (entry.stat().st_mode, entry.read_bytes() if entry.is_file() else None)
        for entry in (root, *root.rglob("*"))
    }


def test_native_folder_selection_binds_existing_files_without_changing_them(monkeypatch, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    source = tmp_path / "research"
    child = source / "Trellin"
    child.mkdir(parents=True)
    notes = source / "notes.md"
    notes.write_bytes(b"Original research notes")
    report = child / "draft.txt"
    report.write_bytes(b"User-owned folder")
    before = {path.relative_to(source): path.lstat().st_mode for path in source.rglob("*")}
    alias = tmp_path / "source alias"
    alias.symlink_to(source, target_is_directory=True)

    code, first = _select_folder(library, source)
    assert code == 0 and first["status"] == "ready"
    workspace = Path(first["workspace"])
    assert workspace.parent == library.anchor / "Library" / "Workspaces"
    assert first["project_id"] == str(paths.workspace_id(workspace))
    assert paths.database_id(workspace) is not None
    assert _select_folder(desktop_library.Library(), alias) == (0, first)

    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=desktop_library.Library(),
                       project_id=paths.workspace_id(workspace)) == 0
    assert json.loads(output.getvalue()) == first
    assert opened == [workspace, workspace, workspace]
    assert [project["id"] for project in library.status()["projects"]] == [first["project_id"]]
    assert {path.relative_to(source): path.lstat().st_mode for path in source.rglob("*")} == before
    assert notes.read_bytes() == b"Original research notes"
    assert report.read_bytes() == b"User-owned folder"


def test_native_folder_selection_reuses_initialized_legacy_workspace(monkeypatch, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    workspace = paths.initialize_workspace(tmp_path / "old research" / "Trellin")
    database = uuid4()
    paths.bind_database(workspace, database)

    code, first = _select_folder(library, workspace.parent)
    assert code == 0 and first["workspace"] == str(workspace)
    assert first["project_id"] == str(paths.workspace_id(workspace))
    assert _select_folder(desktop_library.Library(), workspace) == (0, first)
    assert opened == [workspace, workspace]
    assert paths.database_id(workspace) == database
    assert not (workspace / MANAGED_FILE).exists()
    assert not list((library.anchor / "Library" / "Workspaces").iterdir())


def test_linked_folder_binding_survives_library_lifecycle(library, tmp_path):
    source = tmp_path / "research"
    source.mkdir()
    workspace = library.open_folder(source)
    identifier = str(paths.workspace_id(workspace))
    database = paths.database_id(workspace)
    binding = library.source_info(identifier)
    root = workspace.parent.parent
    library.rename(identifier, "Renamed research")
    library.unregister(identifier)
    assert not library.status()["projects"]
    assert desktop_library.Library().open_folder(source) == workspace

    (root / "registry.json").unlink()
    recovered = desktop_library.Library().status()
    assert recovered["default_id"] is None
    assert [(row["id"], row["name"]) for row in recovered["projects"]] == [(identifier, "Renamed research")]
    assert library.open_folder(source) == workspace

    target = tmp_path / "relocated library"
    library.move(target, library.preview(target)["sha256"])
    relocated = target / "Workspaces" / workspace.name
    assert desktop_library.Library().open_folder(source) == relocated
    assert desktop_library.Library().resolve_project(identifier) == relocated
    assert desktop_library.Library().source_info(identifier) == binding
    assert paths.database_id(relocated) == database
    assert not list(source.iterdir())


def test_native_source_rebind_preserves_project_identity_and_both_folders(monkeypatch, capsys, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    original = tmp_path / "original"
    replacement = tmp_path / "replacement"
    for folder in (original, replacement):
        folder.mkdir()
        (folder / "notes").mkdir(mode=0o700)
        report = folder / "notes" / "paper.md"
        report.write_bytes(folder.name.encode("utf-8"))
        report.chmod(0o640)
    before = {folder: _folder_snapshot(folder) for folder in (original, replacement)}

    code, selection = _select_folder(library, original)
    assert code == 0
    workspace = Path(selection["workspace"])
    project = selection["project_id"]
    database = paths.database_id(workspace)
    marker = workspace / MANAGED_FILE
    original_marker = json.loads(marker.read_text())

    def command(flag, request=None):
        return _storage_source_command(monkeypatch, capsys, flag, project, request)

    initial = _expect_storage_source(command("--storage-source"), project, original)
    request = {"expected_root": str(original), "root": str(replacement)}
    assert command("--storage-rebind-source", request) == (
        2, {"version": 1, "status": "error", "code": "storage-invalid"},
    )
    request["expected_revision"] = initial["revision"]
    rebound = _expect_storage_source(command("--storage-rebind-source", request), project, replacement)
    assert rebound["revision"] != initial["revision"]
    assert {folder: _folder_snapshot(folder) for folder in before} == before

    relocated = replacement.rename(tmp_path / "relocated")
    unavailable = _expect_storage_source(command("--storage-source"), project, replacement, "unavailable")
    assert unavailable["revision"] == rebound["revision"]
    moved = _expect_storage_source(command("--storage-rebind-source", {
        "expected_root": str(replacement), "root": str(relocated), "expected_revision": rebound["revision"],
    }), project, relocated)
    assert moved["revision"] != rebound["revision"]
    assert not replacement.exists()
    assert _folder_snapshot(relocated) == before[replacement]
    assert _folder_snapshot(original) == before[original]
    updated_marker = json.loads(marker.read_text())
    assert updated_marker["source_root"] == str(relocated)
    assert updated_marker["source_revision"] == moved["revision"]
    assert all(updated_marker[key] == original_marker[key] for key in ("anchor", "slot", "name", "default"))

    (workspace.parent.parent / "registry.json").unlink()
    assert [row["id"] for row in desktop_library.Library().status()["projects"]] == [project]
    assert _expect_storage_source(command("--storage-source"), project, relocated) == moved
    assert desktop_library.Library().resolve_project(project, verify_database=True) == workspace
    assert _select_folder(desktop_library.Library(), relocated) == (0, selection)
    assert paths.database_id(workspace) == database
    assert opened == [workspace, workspace]
    assert list(workspace.parent.iterdir()) == [workspace]


@pytest.mark.parametrize(
    "problem", ["stale", "duplicate", "app path", "app ancestor", "legacy", "legacy child", "inside legacy"],
)
def test_source_rebind_rejects_invalid_destination_without_changes(library, tmp_path, problem):
    original = tmp_path / "original"
    original.mkdir()
    (original / "notes.md").write_bytes(b"Source notes")
    workspace = library.open_folder(original)
    project = str(paths.workspace_id(workspace))
    before = library.source_info(project)
    expected_root = original
    target = tmp_path / "replacement"
    if problem == "app ancestor":
        target = library.anchor.parent
    else:
        if problem == "app path":
            target = library.anchor / "replacement"
        target.mkdir()
    if problem == "stale":
        expected_root = tmp_path / "previous"
    elif problem == "duplicate":
        library.open_folder(target)
    elif problem in {"legacy", "legacy child"}:
        paths.initialize_workspace(target / "Trellin" if problem == "legacy child" else target)
    elif problem == "inside legacy":
        target = paths.initialize_workspace(target) / "inputs"

    marker = workspace / MANAGED_FILE
    previous_marker = marker.read_bytes()
    registry = workspace.parent.parent / "registry.json"
    previous_registry = registry.read_bytes()
    folders = {folder: _folder_snapshot(folder) for folder in (original, target)}
    code = "storage-stale" if problem == "stale" else "storage-destination"
    with pytest.raises(LibraryError, match=f"^{code}$"):
        library.rebind_source(project, str(expected_root), str(target), expected_revision=before["revision"])
    assert library.source_info(project) == before
    assert marker.read_bytes() == previous_marker
    assert registry.read_bytes() == previous_registry
    assert {folder: _folder_snapshot(folder) for folder in folders} == folders


def test_source_rebind_retains_the_original_binding_after_failed_publication(monkeypatch, library, tmp_path):
    original = tmp_path / "original"
    target = tmp_path / "replacement"
    for folder in (original, target):
        folder.mkdir()
        (folder / "paper.md").write_text(folder.name)
    workspace = library.open_folder(original)
    project = str(paths.workspace_id(workspace))
    binding = library.source_info(project)
    marker = workspace / MANAGED_FILE
    previous_marker = marker.read_bytes()
    before = {folder: _folder_snapshot(folder) for folder in (original, target)}
    attempts = []
    publish = desktop_library.publish_metadata

    def fail_marker(path, document):
        if path == marker:
            attempts.append(document["source_root"])
            raise OSError("Interrupted marker write")
        return publish(path, document)

    monkeypatch.setattr(desktop_library, "publish_metadata", fail_marker)
    with pytest.raises(LibraryError, match="^storage-unavailable$"):
        library.rebind_source(project, str(original), str(target), expected_revision=binding["revision"])
    assert attempts == [str(target)]
    assert library.source_info(project) == binding
    assert marker.read_bytes() == previous_marker
    assert {folder: _folder_snapshot(folder) for folder in before} == before


def test_native_source_check_reports_external_saves_and_deletion(monkeypatch, capsys, library, tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    paper = source / "paper.md"
    initial = b"First draft"
    revised = b"Saved outside Trellin"
    paper.write_bytes(initial)
    project = str(paths.workspace_id(library.open_folder(source)))
    reference = {"path": paper.name, "sha256": sha256(initial).hexdigest()}

    def check(source_status, *files):
        assert _storage_source_command(monkeypatch, capsys, "--storage-check-source", project, {
            "references": [reference],
        }) == (0, {
            "version": 1, "status": "ready",
            "source": {"source_id": project, "status": source_status, "files": list(files)},
        })

    before = _folder_snapshot(source)
    check("available", {"path": paper.name, "status": "unchanged", "sha256": reference["sha256"]})
    assert _folder_snapshot(source) == before
    paper.write_bytes(revised)
    check("available", {"path": paper.name, "status": "changed", "sha256": sha256(revised).hexdigest()})
    assert paper.read_bytes() == revised
    paper.unlink()
    check("available", {"path": paper.name, "status": "missing"})
    source.rmdir()
    check("unavailable")
    assert not source.exists()


def _unexpected_source_read(*_, **_kwargs):
    pytest.fail("Source verification attempted to open a referenced file without a confirmed root.")


def test_same_path_replacement_keeps_project_available_but_blocks_file_reads(monkeypatch, capsys, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    source = tmp_path / "research"
    source.mkdir()
    old_contents = b"Original research"
    new_contents = b"Different research at the same path"
    (source / "paper.md").write_bytes(old_contents)
    code, selection = _select_folder(library, source)
    assert code == 0
    workspace = Path(selection["workspace"])
    project = selection["project_id"]
    database = paths.database_id(workspace)
    binding = library.source_info(project)
    reference = {"path": "paper.md", "sha256": sha256(old_contents).hexdigest()}
    marker = workspace / MANAGED_FILE
    old_marker = marker.read_bytes()

    displaced = source.rename(tmp_path / "original")
    source.mkdir()
    (source / "paper.md").write_bytes(new_contents)
    folders = {folder: _folder_snapshot(folder) for folder in (source, displaced)}

    with monkeypatch.context() as blocked:
        blocked.setattr(desktop_source, "_regular_file", _unexpected_source_read)
        assert library.source_info(project) == {**binding, "status": "identity_changed"}
        assert _storage_source_command(monkeypatch, capsys, "--storage-check-source", project, {
            "references": [reference],
        }) == (0, {
            "version": 1, "status": "ready",
            "source": {"source_id": project, "status": "identity_changed", "files": []},
        })
        output = StringIO()
        assert desktop.run(None, BytesIO(), output, library=library, project_id=UUID(project)) == 0
        assert json.loads(output.getvalue()) == selection
        assert _select_folder(library, source) == (0, selection)
    assert opened == [workspace, workspace, workspace]
    assert marker.read_bytes() == old_marker

    def confirm(revision):
        return library.rebind_source(project, str(source), str(source), expected_revision=revision)

    confirmed = confirm(binding["revision"])
    assert confirmed["revision"] != binding["revision"]
    assert confirmed == {**binding, "revision": confirmed["revision"]}
    confirmed_marker = marker.read_bytes()
    assert confirm(confirmed["revision"]) == confirmed
    with pytest.raises(LibraryError, match="^storage-stale$"):
        confirm(binding["revision"])
    assert marker.read_bytes() == confirmed_marker
    assert library.check_source(project, [reference]) == {
        "source_id": project, "status": "available",
        "files": [{"path": reference["path"], "status": "changed", "sha256": sha256(new_contents).hexdigest()}],
    }
    assert paths.database_id(workspace) == database
    assert list(workspace.parent.iterdir()) == [workspace]
    assert {folder: _folder_snapshot(folder) for folder in folders} == folders


def test_legacy_linked_marker_requires_explicit_confirmation(monkeypatch, library, tmp_path):
    source = tmp_path / "research"
    source.mkdir()
    contents = b"Old research"
    (source / "paper.md").write_bytes(contents)
    workspace = library.open_folder(source)
    project = str(paths.workspace_id(workspace))
    marker = workspace / MANAGED_FILE
    old_document = json.loads(marker.read_text())
    del old_document["source_identity"]
    del old_document["source_revision"]
    marker.write_text(json.dumps(old_document))
    old_marker = marker.read_bytes()
    before = _folder_snapshot(source)
    reference = {"path": "paper.md", "sha256": sha256(contents).hexdigest()}

    with monkeypatch.context() as blocked:
        blocked.setattr(desktop_source, "_regular_file", _unexpected_source_read)
        binding = library.source_info(project)
        assert binding == {
            "source_id": project, "root": str(source), "revision": str(UUID(binding["revision"])),
            "status": "needs_confirmation",
        }
        assert desktop_library.Library().source_info(project) == binding
        assert library.check_source(project, [reference]) == {
            "source_id": project, "status": "needs_confirmation", "files": [],
        }
        assert desktop_library.Library().open_folder(source) == workspace
    assert marker.read_bytes() == old_marker

    confirmed = library.rebind_source(project, str(source), str(source), expected_revision=binding["revision"])
    assert confirmed["revision"] != binding["revision"]
    assert confirmed == {**binding, "status": "available", "revision": confirmed["revision"]}
    assert library.check_source(project, [reference]) == {
        "source_id": project, "status": "available", "files": [{**reference, "status": "unchanged"}],
    }
    assert _folder_snapshot(source) == before


def test_source_returns_to_a_previous_root_without_reusing_its_revision(library, tmp_path):
    original = tmp_path / "original"
    replacement = tmp_path / "replacement"
    original.mkdir()
    replacement.mkdir()
    workspace = library.open_folder(original)
    project = str(paths.workspace_id(workspace))
    binding = library.source_info(project)

    moved = library.rebind_source(project, str(original), str(replacement), expected_revision=binding["revision"])
    returned = library.rebind_source(project, str(replacement), str(original), expected_revision=moved["revision"])
    assert returned == {**binding, "revision": returned["revision"]}
    assert len({binding["revision"], moved["revision"], returned["revision"]}) == 3
    with pytest.raises(LibraryError, match="^storage-stale$"):
        library.rebind_source(project, str(original), str(replacement), expected_revision=binding["revision"])
    assert library.source_info(project) == returned


def test_native_tracked_reference_survives_process_restart_atomic_save_and_rename(library, tmp_path):
    source = tmp_path / "research"
    source.mkdir()
    paper = source / "paper.md"
    paper.write_bytes(b"Original accepted paper")
    paper.chmod(0o640)
    workspace = library.open_folder(source)
    project = str(paths.workspace_id(workspace))
    binding = library.source_info(project)
    revision = binding["revision"]
    digest = sha256(paper.read_bytes()).hexdigest()
    source_header = {"source_id": project, "revision": revision}
    before_tracking = _folder_snapshot(workspace)
    before_source = _folder_snapshot(source)

    def command(operation, request=None):
        return _source_reference_process(operation, project, request)

    assert command("list-source-references") == _source_reference_reply({**source_header, "references": []})
    assert _folder_snapshot(workspace) == before_tracking
    track = {"expected_revision": revision, "path": paper.name}
    result = command("track-source-reference", track)
    record = result[1]["source"]["reference"]
    assert result == _source_reference_reply({**source_header, "reference": {
        "id": str(UUID(record["id"])), "revision": str(UUID(record["revision"])), "path": paper.name, "sha256": digest,
    }})
    assert _folder_snapshot(source) == before_source
    assert command("list-source-references") == _source_reference_reply({**source_header, "references": [record]})

    def check(file_status, *, path=paper.name, **observed):
        assert command("check-source-references", {"reference_ids": [record["id"]]}) == _source_reference_reply({
            **source_header,
            "status": "available",
            "files": [{"reference_id": record["id"], "path": path, "status": file_status, "recorded_sha256": digest,
                       **observed}],
        })

    check("unchanged", sha256=digest)
    draft = source / "editor-save.tmp"
    draft.write_bytes(b"An external atomic save")
    draft.chmod(0o640)
    draft.replace(paper)
    changed = _folder_snapshot(source)
    check("changed", sha256=sha256(paper.read_bytes()).hexdigest())
    assert command("track-source-reference", track) == result
    assert command("list-source-references") == _source_reference_reply({**source_header, "references": [record]})
    assert _folder_snapshot(source) == changed

    paper.write_bytes(b"Original accepted paper")
    renamed = paper.rename(source / "renamed.md")
    before_repair = _folder_snapshot(source)
    check("missing")
    repair = {"expected_revision": revision, "reference_id": record["id"],
              "expected_reference_revision": record["revision"], "path": renamed.name}
    result = command("repair-source-reference", repair)
    repaired = result[1]["source"]["reference"]
    assert result == _source_reference_reply({**source_header, "reference": {
        **record, "revision": str(UUID(repaired["revision"])), "path": renamed.name,
    }})
    assert repaired["revision"] != record["revision"]
    assert command("repair-source-reference", {**repair, "expected_reference_revision": repaired["revision"]}) == result
    assert command("repair-source-reference", {**repair, "path": paper.name}) == (
        2, {"version": 1, "status": "error", "code": "storage-stale"},
    )
    assert command("list-source-references") == _source_reference_reply({**source_header, "references": [repaired]})
    check("unchanged", path=renamed.name, sha256=digest)
    assert _folder_snapshot(source) == before_repair


@pytest.mark.parametrize("change", ["binding", "locator"])
def test_pinned_source_stops_before_hashing_a_changed_binding_or_locator(library, tmp_path, monkeypatch, change):
    source = tmp_path / "linked source"
    source.mkdir()
    paper = source / "paper.md"
    paper.write_bytes(b"Approved fixture")
    project = str(paths.workspace_id(library.open_folder(source)))
    revision = library.source_info(project)["revision"]
    reference = library.track_source_reference(project, paper.name, expected_revision=revision)["reference"]
    files = [{"reference_id": reference["id"], "path": paper.name, "reference_revision": reference["revision"],
              "sha256": reference["sha256"]}]

    assert library.check_pinned_source(project, revision, files) == ("ready", [])
    if change == "binding":
        replacement = tmp_path / "replacement source"
        replacement.mkdir()
        (replacement / paper.name).write_bytes(paper.read_bytes())
        library.rebind_source(project, str(source), str(replacement), expected_revision=revision)
        conflict = {"reason": "binding_changed"}
    else:
        moved = paper.rename(source / "renamed.md")
        library.repair_source_reference(project, reference["id"], moved.name, expected_revision=revision,
                                        expected_reference_revision=reference["revision"])
        conflict = {"reason": "locator_changed", "reference_id": reference["id"]}

    def unexpected_check(*args, **kwargs):
        pytest.fail("The previously approved path scope changed before the content check.")

    monkeypatch.setattr(desktop_references, "check_references", unexpected_check)
    assert library.check_pinned_source(project, revision, files) == ("changed", [conflict])


def test_pinned_source_compares_the_reviewed_digest_instead_of_registration(library, tmp_path):
    source = tmp_path / "linked source"
    source.mkdir()
    paper = source / "paper.md"
    paper.write_bytes(b"Initial registration")
    project = str(paths.workspace_id(library.open_folder(source)))
    revision = library.source_info(project)["revision"]
    reference = library.track_source_reference(project, paper.name, expected_revision=revision)["reference"]

    reviewed = b"Subsequently reviewed input"
    paper.write_bytes(reviewed)
    files = [{"reference_id": reference["id"], "path": paper.name, "reference_revision": reference["revision"],
              "sha256": sha256(reviewed).hexdigest()}]
    assert library.check_pinned_source(project, revision, files) == ("ready", [])
    assert library.list_source_references(project)["references"] == [reference]

    paper.write_bytes(b"Unreviewed input")
    assert library.check_pinned_source(project, revision, files) == ("changed", [
        {"reason": "file_changed", "reference_id": reference["id"]},
    ])
    assert paper.read_bytes() == b"Unreviewed input"


def test_tracked_references_wait_for_source_confirmation_and_follow_library_move(
    monkeypatch, capsys, library, tmp_path,
):
    source = tmp_path / "research"
    source.mkdir()
    paper = source / "paper.md"
    paper.write_bytes(b"Accepted content")
    paper.chmod(0o640)
    workspace = library.open_folder(source)
    project = str(paths.workspace_id(workspace))
    database = paths.database_id(workspace)
    binding = library.source_info(project)

    def command(operation, request=None):
        return _source_reference_process(operation, project, request)

    track = {"expected_revision": binding["revision"], "path": paper.name}
    result = command("track-source-reference", track)
    record = result[1]["source"]["reference"]
    displaced = source.rename(tmp_path / "displaced")
    source.mkdir()
    paper.write_bytes(b"Different file at the old address")
    folders = {folder: _folder_snapshot(folder) for folder in (source, displaced)}
    check = {"reference_ids": [record["id"]]}
    with monkeypatch.context() as blocked:
        blocked.setattr(desktop_source, "_regular_file", _unexpected_source_read)
        assert _storage_source_command(monkeypatch, capsys, "--storage-check-source-references", project, check) == (
            _source_reference_reply({
                "source_id": project, "revision": binding["revision"], "status": "identity_changed", "files": [],
            })
        )

    rebound = library.rebind_source(project, str(source), str(displaced), expected_revision=binding["revision"])
    assert command("track-source-reference", track) == (
        2, {"version": 1, "status": "error", "code": "storage-stale"},
    )
    new_library = tmp_path / "relocated library"
    library.move(new_library, library.preview(new_library)["sha256"])
    relocated = desktop_library.Library().resolve_project(project, verify_database=True)
    assert relocated == new_library / "Workspaces" / workspace.name
    assert paths.database_id(relocated) == database
    header = {"source_id": project, "revision": rebound["revision"]}
    assert command("list-source-references") == _source_reference_reply({**header, "references": [record]})
    assert command("check-source-references", check) == _source_reference_reply({
        **header, "status": "available",
        "files": [{"reference_id": record["id"], "path": paper.name, "status": "unchanged",
                   "recorded_sha256": record["sha256"], "sha256": record["sha256"]}],
    })
    assert {folder: _folder_snapshot(folder) for folder in folders} == folders


def test_native_reference_repair_publication_failure_keeps_old_locator(monkeypatch, capsys, library, tmp_path):
    source = tmp_path / "research"
    source.mkdir()
    paper = source / "paper.md"
    paper.write_bytes(b"Contents to verify")
    workspace = library.open_folder(source)
    project = str(paths.workspace_id(workspace))
    revision = library.source_info(project)["revision"]
    result = _source_reference_process("track-source-reference", project, {
        "expected_revision": revision, "path": paper.name,
    })
    assert result[0] == 0
    record = result[1]["source"]["reference"]
    renamed = paper.rename(source / "renamed.md")
    before = _folder_snapshot(source)
    metadata = workspace / desktop_references.REFERENCES_FILE
    previous = metadata.read_bytes()
    attempts = []
    publish = desktop_references.publish_metadata

    def fail_metadata(path, document):
        if path == metadata:
            attempts.extend(document["references"])
            raise OSError("Interrupted locator write")
        return publish(path, document)

    monkeypatch.setattr(desktop_references, "publish_metadata", fail_metadata)
    assert _storage_source_command(monkeypatch, capsys, "--storage-repair-source-reference", project, {
        "expected_revision": revision, "reference_id": record["id"],
        "expected_reference_revision": record["revision"], "path": renamed.name,
    }) == (2, {"version": 1, "status": "error", "code": "storage-unavailable"})
    attempted, = attempts
    assert attempted == {**record, "path": renamed.name, "revision": attempted["revision"]}
    assert attempted["revision"] != record["revision"]
    assert _source_reference_process("list-source-references", project) == _source_reference_reply({
        "source_id": project, "revision": revision, "references": [record],
    })
    assert metadata.read_bytes() == previous
    assert _folder_snapshot(source) == before


@pytest.mark.parametrize("kind", ["app managed", "legacy external"])
def test_native_reference_commands_leave_projects_without_sources_open(monkeypatch, library, tmp_path, kind):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    if kind == "legacy external":
        workspace = paths.initialize_workspace(tmp_path / "legacy")
        paths.bind_database(workspace, uuid4())
        library.register_external(workspace)
    else:
        workspace = library.create("Managed project")
    identifier = paths.workspace_id(workspace)
    before = _folder_snapshot(workspace)

    assert _source_reference_process("list-source-references", str(identifier)) == (
        2, {"version": 1, "status": "error", "code": "storage-project"},
    )
    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=library, project_id=identifier) == 0
    assert json.loads(output.getvalue())["project_id"] == str(identifier)
    assert opened == [workspace]
    assert _folder_snapshot(workspace) == before


def test_linked_folder_reuses_workspace_after_interrupted_registry_publication(monkeypatch, library, tmp_path):
    source = tmp_path / "research"
    source.mkdir()
    publish = desktop_library.publish_metadata
    root = library.anchor / "Library"
    interrupted = []

    def interrupt(path, document):
        if path == root / "registry.json" and document["projects"] and not interrupted:
            (workspace,) = (root / "Workspaces").iterdir()
            assert workspace_registration(workspace) is not None
            interrupted.append(workspace)
            raise OSError("Interrupted registry write")
        return publish(path, document)

    monkeypatch.setattr(desktop_library, "publish_metadata", interrupt)
    with pytest.raises(LibraryError, match="storage-unavailable"):
        library.open_folder(source)
    (workspace,) = interrupted
    assert desktop_library.Library().open_folder(source) == workspace
    assert list((root / "Workspaces").iterdir()) == [workspace]
    assert [row["id"] for row in library.status()["projects"]] == [str(paths.workspace_id(workspace))]
    assert not list(source.iterdir())


def test_folder_selection_does_not_initialize_library_inside_source(monkeypatch, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    source = library.anchor.parent
    assert not library.anchor.exists()

    assert _select_folder(library, source) == (
        2, {"version": 1, "status": "error", "code": "storage-destination"},
    )
    assert not library.anchor.exists()
    assert not opened


def test_deleted_registry_rebuilds_legacy_three_field_markers(library):
    default = library.open_default()
    other = library.create("Legacy named")
    for workspace in (default, other):
        marker_file = workspace / MANAGED_FILE
        marker = json.loads(marker_file.read_text())
        marker_file.write_text(json.dumps({
            "format_version": 1, "anchor": marker["anchor"], "slot": marker["slot"],
        }))
    (library.anchor / "Library" / "registry.json").unlink()

    state = library.status()
    assert len(state["projects"]) == 2
    assert {row["id"] for row in state["projects"]} == {str(paths.workspace_id(default)), str(paths.workspace_id(other))}
    assert state["default_id"] in {str(paths.workspace_id(default)), str(paths.workspace_id(other))}


def test_last_project_and_position_restore_from_library_and_migrate_legacy_once(monkeypatch, library, tmp_path):
    opened = _stub_desktop_open(monkeypatch, tmp_path)
    default = library.open_default()
    second = library.create("Second theorem")
    second_id = str(paths.workspace_id(second))
    claim_id = str(uuid4())
    node_id = f"goal:{claim_id}"

    # Opening second project records it in library settings; saving position persists by project ID.
    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=library, project_id=paths.workspace_id(second)) == 0
    reply = json.loads(output.getvalue())
    assert reply["project_id"] == second_id
    assert "position" not in reply

    saved_output = StringIO()
    assert desktop._storage(library, ["--storage-save-position", second_id, claim_id, node_id], saved_output) == 0
    assert json.loads(saved_output.getvalue())["position"] == {"claimId": claim_id, "nodeId": node_id}

    # Reopen restores from the library's own settings and ignores any legacy macOS preference payload.
    output = StringIO()
    legacy = {"path": str(default), "projectId": str(paths.workspace_id(default))}
    assert desktop.run(None, BytesIO(), output, library=library, reopen=True, legacy=legacy) == 0
    reopened = json.loads(output.getvalue())
    assert reopened["workspace"] == str(second)
    assert reopened["project_id"] == second_id
    assert reopened["position"] == {"claimId": claim_id, "nodeId": node_id}
    assert "reopen_failed" not in reopened

    # Corrupt settings never block startup: Trellin opens the default project cleanly.
    (library.anchor / "Library" / "settings.json").write_text("{corrupt")
    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=library, reopen=True) == 0
    recovered = json.loads(output.getvalue())
    assert recovered["workspace"] == str(default)
    assert "reopen_failed" not in recovered
    assert opened[-1] == default


def test_legacy_migration_from_another_library_home_creates_default_library(monkeypatch, library, tmp_path):
    monkeypatch.setenv("RM_TRELLIN_HOME", str(tmp_path / "trial home"))
    other = desktop_library.Library().open_default()
    monkeypatch.setenv("RM_TRELLIN_HOME", str(library.anchor))
    assert not library.anchor.exists()

    opened = _stub_desktop_open(monkeypatch, tmp_path)
    legacy = {"path": str(other), "projectId": str(paths.workspace_id(other))}
    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=desktop_library.Library(), reopen=True, legacy=legacy) == 0
    reply = json.loads(output.getvalue())
    default = Path(desktop_library.Library().status()["projects"][0]["path"])
    assert reply["workspace"] == str(default)
    assert reply["reopen_failed"] == "storage-project"
    assert other not in opened


def test_move_data_repairs_deleted_registry_and_restores_last_project_at_new_location(monkeypatch, library, tmp_path):
    _stub_desktop_open(monkeypatch, tmp_path)
    default = library.open_default()
    second = library.create("Moved study")
    second_id = str(paths.workspace_id(second))
    claim_id = str(uuid4())
    node_id = f"obligation:{claim_id}:1"

    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=library, project_id=paths.workspace_id(second)) == 0
    library.save_position(second_id, claim_id, node_id)

    destination = tmp_path / "other disk" / "Trellin Library"
    destination.parent.mkdir()
    preview = library.preview(destination)
    library.move(destination, preview["sha256"])

    # Delete registry and lock file at the new location after Move Data.
    (destination / "registry.json").unlink()
    (library.anchor / ".library.lock").unlink()

    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=desktop_library.Library(), reopen=True) == 0
    reply = json.loads(output.getvalue())
    expected_workspace = destination / "Workspaces" / second.name
    assert reply["workspace"] == str(expected_workspace)
    assert reply["name"] == "Moved study"
    assert reply["project_id"] == second_id
    assert reply["position"] == {"claimId": claim_id, "nodeId": node_id}
    assert "reopen_failed" not in reply

    state = desktop_library.Library().status()
    assert state["root"] == str(destination)
    assert {row["name"] for row in state["projects"]} == {"My research", "Moved study"}
    assert library.open_default() == destination / "Workspaces" / default.name


def test_build_script_uses_distinct_bundle_identifiers_for_dev_and_trial():
    script = Path(__file__).resolve().parents[2] / "desktop" / "macos" / "build.sh"
    assert subprocess.check_output(["bash", str(script), "--print-bundle-id"], text=True).strip() == (
        "org.researchmultiplier.trellin.dev"
    )
    assert subprocess.check_output(["bash", str(script), "--dev", "--print-bundle-id"], text=True).strip() == (
        "org.researchmultiplier.trellin.dev"
    )
    assert subprocess.check_output(["bash", str(script), "--trial", "--print-bundle-id"], text=True).strip() == (
        "org.researchmultiplier.trellin.trial"
    )
    assert subprocess.check_output(["bash", str(script), "--release", "--print-bundle-id"], text=True).strip() == (
        "org.researchmultiplier.trellin"
    )
    assert subprocess.check_output(
        ["bash", str(script), "--bundle-id", "org.researchmultiplier.trellin.review", "--print-bundle-id"], text=True,
    ).strip() == "org.researchmultiplier.trellin.review"
    invalid = subprocess.run(["bash", str(script), "--bundle-id", "bad id", "--print-bundle-id"], capture_output=True)
    assert invalid.returncode != 0


@pytest.fixture
def external_source(library, tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "restored")
    paths.bind_database(workspace, uuid4())
    identifier = library.register_external(workspace)["id"]
    source = tmp_path / "source"
    source.mkdir()
    (source / "selection.md").write_bytes(b"approved")
    selected = {"path": "selection.md", "sha256": sha256(b"approved").hexdigest()}
    return workspace, identifier, source, selected


def test_external_attach_verifies_selection_before_atomic_publication(library, external_source, monkeypatch):
    workspace, project, source, selected = external_source
    untouched = _folder_snapshot(workspace), _folder_snapshot(source)
    catalog = library.anchor / "Library" / "ExternalSources" / project
    for references, error in [
        ([], "storage-invalid"), ([{"path": selected["path"]}], "storage-invalid"),
        ([selected, selected], "storage-invalid"), ([{**selected, "sha256": "invalid"}], "storage-invalid"),
        ([{**selected, "sha256": "1" * 64}], "storage-verification"),
        ([selected, {**selected, "path": "missing.md"}], "storage-verification"),
    ]:
        with pytest.raises(LibraryError, match=error):
            library.attach_source(project, str(source), references)
        assert not catalog.exists()
    with monkeypatch.context() as failure:
        def unavailable(*_):
            raise LibraryError("storage-database")

        failure.setattr(desktop_library, "_check_binding", unavailable)
        with pytest.raises(LibraryError, match="storage-database"):
            library.attach_source(project, str(source), [selected])
        assert not catalog.exists()

    publish = desktop_library.publish_metadata

    def interrupt(file, document):
        if file.name == desktop_references.REFERENCES_FILE:
            assert (file.parent / "binding.json").is_file()
            assert not catalog.exists()
            raise OSError("simulated interruption")
        publish(file, document)

    with monkeypatch.context() as failure:
        failure.setattr(desktop_library, "publish_metadata", interrupt)
        with pytest.raises(LibraryError, match="storage-unavailable"):
            library.attach_source(project, str(source), [selected])
    assert not list(catalog.parent.iterdir())
    assert not library.has_linked_source(project)
    assert untouched == (_folder_snapshot(workspace), _folder_snapshot(source))


def test_external_attach_replay_identity_and_library_move(library, external_source, tmp_path, monkeypatch, capsys):
    workspace, project, source, selected = external_source
    untouched = _folder_snapshot(workspace), _folder_snapshot(source)
    code, reply = _storage_source_command(monkeypatch, capsys, "--storage-attach-source", project, {
        "root": str(source), "references": [selected],
    })
    assert code == 0 and reply.pop("version") == 1 and reply.pop("status") == "ready"
    record, = reply["references"]
    assert record == {**selected, "id": str(UUID(record["id"])), "revision": str(UUID(record["revision"]))}
    assert reply["source"] == library.source_info(project)
    library.unregister(project)
    with pytest.raises(LibraryError, match="storage-project"):
        library.attach_source(project, str(source), [selected])
    with pytest.raises(LibraryError, match="storage-destination"):
        library.preview(source / "library")
    assert library.register_external(workspace)["id"] == project
    assert library.attach_source(project, str(source), [selected]) == reply
    original = library.open_folder(source)
    assert reply["source"]["revision"] != library.source_info(str(paths.workspace_id(original)))["revision"]
    assert library.open_folder(source) == original
    assert library.resolve_project(project) == workspace
    assert library.check_source_references(project, [record["id"]])["files"][0]["status"] == "unchanged"

    proposed = tmp_path / "moved library"
    with pytest.raises(LibraryError, match="storage-destination"):
        library.preview(source / "library")
    library.move(proposed, library.preview(proposed)["sha256"])
    assert library.has_linked_source(project)
    assert library.attach_source(project, str(source), [selected]) == reply
    assert untouched == (_folder_snapshot(workspace), _folder_snapshot(source))

    catalog = proposed / "ExternalSources" / project
    metadata = catalog / "binding.json"
    content = metadata.read_bytes()
    for key, value in [("id", str(uuid4())), ("database", str(uuid4())), ("path", str(tmp_path / "other"))]:
        desktop_library.publish_metadata(metadata, {**json.loads(content), key: value})
        with pytest.raises(LibraryError, match="storage-verification"):
            library.check_source_references(project, [record["id"]])
    metadata.write_bytes(content)
    references_file = catalog / desktop_references.REFERENCES_FILE
    references_file.rename(catalog / "saved-locators")
    with pytest.raises(LibraryError, match="storage-invalid"):
        library.attach_source(project, str(source), [selected])
    assert not references_file.exists()
    _stub_desktop_open(monkeypatch, tmp_path)
    output = StringIO()
    assert desktop.run(None, BytesIO(), output, library=library, project_id=UUID(project)) == 0
    assert json.loads(output.getvalue())["project_id"] == project
    (catalog / "saved-locators").rename(references_file)
    source.rename(tmp_path / "previous source")
    source.mkdir()
    (source / selected["path"]).write_bytes(b"approved")
    with pytest.raises(LibraryError, match="storage-stale"):
        library.attach_source(project, str(source), [selected])
    assert library.source_info(project)["status"] == "identity_changed"


def test_external_attach_rejects_wrong_project_overlap_and_symlinks(library, external_source, tmp_path):
    workspace, project, source, selected = external_source
    managed = library.open_default()
    for identifier in (str(uuid4()), str(paths.workspace_id(managed))):
        with pytest.raises(LibraryError, match="storage-project"):
            library.attach_source(identifier, str(source), [selected])
    for root in (workspace, workspace.parent, library.anchor, library.anchor / "Library"):
        with pytest.raises(LibraryError, match="storage-destination"):
            library.attach_source(project, str(root), [selected])
    alias = tmp_path / "alias"
    alias.symlink_to(source, target_is_directory=True)
    with pytest.raises(LibraryError, match="storage-destination"):
        library.attach_source(project, str(alias), [selected])
    (source / "indirect.md").symlink_to(source / selected["path"])
    with pytest.raises(LibraryError, match="storage-verification"):
        library.attach_source(project, str(source), [{**selected, "path": "indirect.md"}])
    catalog_parent = library.anchor / "Library" / "ExternalSources"
    if catalog_parent.exists():
        catalog_parent.rmdir()
    catalog_parent.symlink_to(workspace, target_is_directory=True)
    with pytest.raises(LibraryError, match="storage-invalid"):
        library.attach_source(project, str(source), [selected])
    assert not (workspace / project).exists()


@pytest.mark.parametrize("relocation", ["moved", "replaced"])
def test_external_source_replacement_requires_current_revision_and_recorded_witness(
    library, external_source, tmp_path, monkeypatch, capsys, relocation,
):
    workspace, project, source, selected = external_source
    untouched = _folder_snapshot(workspace)
    catalog = library.anchor / "Library" / "ExternalSources" / project

    def attach(folder, references, **confirmation):
        return _storage_source_command(monkeypatch, capsys, "--storage-attach-source", project, {
            "root": str(folder), "references": references, **confirmation,
        })

    def failure(code):
        return 2, {"version": 1, "status": "error", "code": code}

    assert attach(source, [selected], expected_revision=None) == failure("storage-invalid")
    assert attach(source, [selected], expected_revision=str(uuid4())) == failure("storage-stale")
    (source / "other.md").write_bytes(b"extra")
    original = library.attach_source(project, str(source), [
        selected, {"path": "other.md", "sha256": sha256(b"extra").hexdigest()},
    ])
    before = _folder_snapshot(catalog)
    old_revision = original["source"]["revision"]
    if relocation == "moved":
        candidate = source.rename(tmp_path / "new source")
    else:
        source.rename(tmp_path / "retained source")
        source.mkdir()
        candidate = source
    (candidate / selected["path"]).write_bytes(b"changed")
    assert attach(candidate, [selected]) == failure("storage-stale")
    assert attach(candidate, [selected], expected_revision=old_revision) == failure("storage-verification")
    assert attach(candidate, [{**selected, "sha256": sha256(b"changed").hexdigest()}],
                  expected_revision=old_revision) == failure("storage-stale")
    (candidate / "unknown.md").write_bytes(b"approved")
    assert attach(candidate, [{**selected, "path": "unknown.md"}], expected_revision=old_revision) == failure("storage-stale")
    (candidate / selected["path"]).write_bytes(b"approved")

    def interrupt(file, document):
        assert file == catalog / "binding.json"
        raise OSError("simulated write failure")

    with monkeypatch.context() as failure_injection:
        failure_injection.setattr(desktop_library, "publish_metadata", interrupt)
        assert attach(candidate, [selected], expected_revision=old_revision) == failure("storage-unavailable")
    assert _folder_snapshot(catalog) == before
    code, reply = attach(candidate, [selected], expected_revision=old_revision)
    assert code == 0 and reply["references"] == original["references"][:1]
    assert reply["source"] == library.source_info(project)
    assert reply["source"]["root"] == str(candidate)
    assert reply["source"]["status"] == "available" and reply["source"]["revision"] != old_revision
    assert library.list_source_references(project)["references"] == original["references"]
    assert attach(candidate, [selected], expected_revision=old_revision) == failure("storage-stale")
    assert attach(candidate, [selected], expected_revision=reply["source"]["revision"]) == (code, reply)
    after = _folder_snapshot(catalog)
    assert {path for path in after if after[path] != before[path]} == {Path("binding.json")}
    assert _folder_snapshot(workspace) == untouched
