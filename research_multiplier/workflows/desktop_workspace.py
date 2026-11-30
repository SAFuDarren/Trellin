"""Prepare a newly chosen Trellin workspace on an existing local database service."""

import os
from pathlib import Path
import stat
import sys
import unicodedata

from research_multiplier.storage import credentials, migrate, paths, project_archive
from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows import agent_guide
from research_multiplier.workflows.setup import Setup


_MINIMUM_DESKTOP_UPGRADE_REVISION = "0070"


class WorkspaceCreationError(ValueError):
    """Fixed launcher error. Driver responses and connection strings stay private."""


class WorkspaceUpgradeError(ValueError):
    """Safe error code for the native project upgrade operation."""


def _upgrade_status(connection, workspace):
    expected = paths.database_id(workspace), paths.workspace_id(workspace)
    state = connection.exec_driver_sql("""
        SELECT database_id, workspace_id, (SELECT version_num FROM public.rm_alembic_version)
        FROM rm.current_workspace_binding()
    """).fetchone()
    if state is None or state[:2] != expected or None in expected:
        raise WorkspaceUpgradeError("unbound")
    return state[2]


def _verify_upgrade_human(workspace):
    from research_multiplier.storage.postgres import Store

    with Store() as store:
        # Opening a strict Store verifies the bound project and required human role.
        store.query("human", "SELECT 1")
        if (store.database, store.workspace_id) != (paths.database_id(workspace), paths.workspace_id(workspace)):
            raise WorkspaceUpgradeError("unbound")


def _verified_upgrade_backup(workspace, revision):
    try:
        backup = project_archive.backup()["directory"]
        verified = project_archive.verify(backup)
        if (verified["schema_revision"] != revision
                or verified["database_id"] != str(paths.database_id(workspace))
                or paths.workspace_id(Path(verified["directory"]) / "project") != paths.workspace_id(workspace)):
            raise ValueError("The archive does not match the selected workspace and database revision.")
    except Exception:
        raise WorkspaceUpgradeError("upgrade-backup") from None
    return backup


def upgrade_project_database(workspace):
    """Upgrade the bound project only after checking its package ancestry and verified archive."""
    if not paths.strict_workspace() or paths.require_workspace() != workspace:
        raise WorkspaceUpgradeError("workspace")
    dsn = os.environ.get("RM_MIGRATION_DSN", "").strip()
    if not dsn:
        raise WorkspaceUpgradeError("login-missing")
    supported = migrate.migration_lineage(_MINIMUM_DESKTOP_UPGRADE_REVISION)
    if not supported:
        raise WorkspaceUpgradeError("upgrade-unsupported")
    target = supported[0]
    backup = None

    def prepare_and_apply(connection, apply):
        nonlocal backup
        revision = _upgrade_status(connection, workspace)
        _verify_upgrade_human(workspace)
        if revision == target:
            return
        if revision not in supported:
            raise WorkspaceUpgradeError("upgrade-unsupported")
        backup = _verified_upgrade_backup(workspace, revision)
        apply()
        if _upgrade_status(connection, workspace) != target:
            raise WorkspaceUpgradeError("upgrade-failed")

    migrate.upgrade(dsn, target, locked_upgrade=prepare_and_apply)
    return backup


class _DesktopSetup(Setup):
    def say(self, text=""):
        # Desktop launch has a single structured reply, with no setup logs.
        pass


def resolve_selected_folder(location):
    """Return the canonical picker path and the directory identity observed at selection."""
    try:
        selected = Path(location)
        if not selected.is_absolute() or ".." in selected.parts:
            raise ValueError
        picked = selected.stat()
        parent = selected.resolve(strict=True)
        if not stat.S_ISDIR(picked.st_mode) or not os.path.samestat(picked, parent.stat()):
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        raise WorkspaceCreationError("workspace") from None

    return parent, picked


def inspect_folder(location):
    """Return the chosen directory and an existing workspace, if one is recognizable."""
    parent, _ = resolve_selected_folder(location)
    try:
        marker = parent / paths.WORKSPACE_FILE
        if marker.exists() or marker.is_symlink():
            # An explicitly selected workspace must pass the normal open checks.
            if marker.is_symlink() or not marker.is_file():
                raise ValueError
            return parent, parent
        child = parent / "Trellin"
        child_marker = child / paths.WORKSPACE_FILE
        legacy = child.is_symlink() or child_marker.exists() or child_marker.is_symlink()
    except (OSError, RuntimeError, ValueError):
        raise WorkspaceCreationError("workspace") from None

    if legacy:
        try:
            if (child.is_symlink() or child_marker.is_symlink() or not child_marker.is_file()
                    or paths.workspace_details(child) != child):
                raise ValueError
        except (OSError, ValueError):
            raise WorkspaceCreationError("workspace-occupied") from None
        return parent, child
    return parent, None


def _new_destination(location):
    selected = Path(location)
    name = selected.name
    if (not selected.is_absolute() or ".." in selected.parts or not name or name.startswith(".")
            or name.strip() != name or any(char in ":\\" or unicodedata.category(char).startswith("C") for char in name)):
        raise ValueError
    parent = selected.parent.resolve(strict=True)
    # macOS presents these system aliases as ordinary directories in the picker.
    parent_spelling = selected.parent
    for alias in (Path("/tmp"), Path("/var")):
        system_path = Path("/private") / alias.name
        if parent_spelling.is_relative_to(alias) and parent.is_relative_to(system_path):
            parent_spelling = system_path / parent_spelling.relative_to(alias)
            break
    if parent_spelling != parent or not parent.is_dir():
        raise ValueError

    target = parent / name
    paths._reject_program_path(target)
    if (target.exists() or target.is_symlink() or paths._workspace_above(parent) is not None
            or any(target.is_relative_to(item) for item in Path(sys.executable).resolve().parents
                   if item.suffix == ".app")):
        raise ValueError
    return target


def _local_endpoint():
    socket = os.environ.get("RM_DESKTOP_PG_SOCKET", "/tmp")
    port = os.environ.get("RM_DESKTOP_PG_PORT", "5432")
    if (not Path(socket).is_absolute() or "\x00" in socket or "," in socket or not Path(socket).is_dir()
            or not port.isascii() or not port.isdecimal() or not 0 < int(port) < 65536):
        raise ValueError
    return socket, int(port)


def create_workspace(location, *, minimal=False, before_commit=None):
    """Provision and bind a new leaf directory, leaving an existing project untouched."""
    try:
        destination = _new_destination(location)
    except (OSError, RuntimeError, ValueError):
        raise WorkspaceCreationError("create-path") from None

    for key in tuple(os.environ):
        if key.startswith("PG") or key in (*credentials.KEYS, "RM_ADMIN_DSN", "RM_DATA_ROOT", "RM_ARTIFACT_ROOT"):
            os.environ.pop(key, None)

    try:
        host, port = _local_endpoint()
        setup = _DesktopSetup(destination, host=host, port=port, skip_lean=True, interactive=False)
        admin = setup.admin_connection()
    except Exception:
        raise WorkspaceCreationError("create-postgres") from None

    with admin:
        try:
            setup.check_server(admin)
        except Exception:
            raise WorkspaceCreationError("create-postgres") from None

        # Reserve the exact leaf atomically after preflight. Never use setup's
        # normal existing-directory mode for desktop creation.
        try:
            destination.mkdir(mode=0o700)
        except OSError:
            raise WorkspaceCreationError("create-path") from None

        try:
            paths.initialize_workspace(destination, minimal=minimal)
            agent_guide.install(destination)
            workspace_id = paths.workspace_id(destination)
            login = credentials.location(workspace_id)
            if login.exists() or login.is_symlink():
                raise ValueError
            with setup.fresh_database(admin) as values:
                from research_multiplier.storage.postgres import bind_workspace

                with paths.use_workspace(destination, strict=True):
                    os.environ.update(values)
                    bind_workspace(destination)
                if before_commit is not None:
                    try:
                        before_commit()
                    except LibraryError as error:
                        # Propagate the fixed intake rejection through the provisioning
                        # rollback while database and logins are still owned by this attempt.
                        raise WorkspaceCreationError(error.code) from None
                credentials.write(workspace_id, values)
        except WorkspaceCreationError:
            raise
        except Exception:
            # Keep an incomplete folder intact. A subsequent Create must use a
            # different destination, and startup still requires a valid binding.
            raise WorkspaceCreationError("create-failed") from None

    return destination
