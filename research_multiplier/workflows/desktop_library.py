"""Provision, register and relocate Trellin's user-owned library on a local Mac."""

from contextlib import contextmanager, suppress
import os
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import credentials, paths
from research_multiplier.storage.managed_workspaces import (
    LibraryError, LOCATION_FILE, MANAGED_FILE, _stored_source_identity, application_home, canonical_path, library_lock,
    library_root, publish_metadata, read_metadata, stored_absolute_path, uuid_text, workspace_marker,
    workspace_registration,
)
from research_multiplier.workflows import desktop_intake_confirm as intake_confirm, desktop_references
from research_multiplier.workflows.desktop_source import source_identity
from research_multiplier.workflows.desktop_workspace import WorkspaceCreationError, create_workspace, inspect_folder
from .desktop_library_helpers import (
    DEFAULT_NAME,
    _BINDING_FILE,
    _EXTERNAL_SOURCES,
    _LEGACY_DEFAULT_NAME,
    _NODE_ID,
    _REGISTRY,
    _REMOVED,
    _ROOT_INFO,
    _SETTINGS,
    _destination,
    _directory,
    _external_source,
    _inventory,
    _legacy_default,
    _name,
    _new_source_binding,
    _position,
    _project_markers,
    _publish_external_binding as _publish_external_binding_impl,
    _read_external_binding,
    _read_settings,
    _reject_storage_path,
    _require_source_revision,
    _same_source,
    _scan_error,
    _separate_source,
    _source_reply,
    _source_revision,
    _sync_copy,
    _sync_file,
    _workspace_path,
    _write_settings,
)
from .desktop_library_sources import LinkedSourceMixin


def _publish_external_binding(catalog, row, binding):
    return _publish_external_binding_impl(catalog, row, binding, publisher=publish_metadata)


def _check_binding(workspace, row):
    """Read the workspace's saved role directly without changing other project logins."""
    if _project_markers(workspace) != (row["id"], row["database"]):
        raise LibraryError("storage-verification")
    try:
        import psycopg

        logins = credentials.read(row["id"])
        if logins is None:
            raise ValueError
        with psycopg.connect(logins["RM_HUMAN_DSN"], connect_timeout=5,
                             options="-c statement_timeout=10000 -c default_transaction_read_only=on") as connection:
            identity = connection.execute("SELECT database_id, workspace_id FROM rm.current_workspace_binding()").fetchone()
            if identity is None or tuple(map(str, identity)) != (row["database"], row["id"]):
                raise ValueError
    except Exception:
        # Driver diagnostics can contain credentials. Never send them to the UI.
        raise LibraryError("storage-database") from None


def _has_claims(row):
    """Ask the project's database whether it records any claim. Unknown answers count as yes."""
    try:
        import psycopg

        logins = credentials.read(row["id"])
        if logins is None:
            return True
        with psycopg.connect(logins["RM_HUMAN_DSN"], connect_timeout=5,
                             options="-c statement_timeout=5000 -c default_transaction_read_only=on") as connection:
            # Any claim counts, archived ones included: a project with history is never hidden.
            exists_row = connection.execute("SELECT EXISTS (SELECT 1 FROM rm.claims)").fetchone()
            return exists_row is None or exists_row[0] is not False
    except Exception:
        # Driver diagnostics can contain credentials. Never send them to the UI.
        return True


def _is_empty(root, row):
    """A project with no inputs and no claims. Anything unreadable counts as not empty, so it stays listed."""
    inputs = _workspace_path(root, row) / "inputs"
    try:
        if inputs.exists() and any(not entry.name.startswith(".") for entry in inputs.iterdir()):
            return False
    except OSError:
        return False
    return not _has_claims(row)


class Library(LinkedSourceMixin):
    """One local registry. Older projects remain at their own paths."""

    def _check_project_binding(self, workspace, row):
        return _check_binding(workspace, row)

    def _publish_metadata(self, path, payload):
        return publish_metadata(path, payload)

    def _publish_binding(self, catalog, row, binding):
        return _publish_external_binding(catalog, row, binding)

    def __init__(self, anchor=None):
        self.anchor = application_home(anchor)
        try:
            _reject_storage_path(self.anchor)
            if paths._workspace_above(self.anchor) is not None:
                raise ValueError
        except (OSError, ValueError):
            raise LibraryError("storage-destination") from None

    @contextmanager
    def _locked(self, *, exclusive=True):
        try:
            self.anchor.mkdir(mode=0o700, parents=True, exist_ok=True)
            with library_lock(self.anchor, exclusive=exclusive):
                yield
        except OSError:
            raise LibraryError("storage-unavailable") from None

    def _write_managed_marker(self, workspace, slot, name, *, default=False, binding=None):
        document = {"anchor": str(self.anchor), "slot": slot, "name": name, "default": bool(default)}
        if binding is None:
            binding = workspace_marker(workspace)
        if binding is not None and binding["source_root"] is not None:
            document["source_root"] = str(binding["source_root"])
            if binding["source_identity"] is not None:
                document["source_identity"] = binding["source_identity"]
                document["source_revision"] = binding["source_revision"]
        publish_metadata(workspace / MANAGED_FILE, document)

    def _managed_markers(self, root):
        for workspace in (root / "Workspaces").iterdir():
            if not stat.S_ISDIR(workspace.lstat().st_mode):
                continue
            marker = workspace_marker(workspace)
            if marker is not None:
                if marker["anchor"] != self.anchor or marker["slot"] != workspace.name:
                    raise LibraryError("storage-invalid")
                yield workspace, marker

    def _source_matches(self, root, source):
        return [(workspace, marker) for workspace, marker in self._managed_markers(root)
                if marker["source_root"] is not None and _same_source(source, marker["source_root"])]

    def _rebuild_registry(self, root):
        """Rebuild a missing registry from managed workspaces' .trellin-managed.json markers (#285)."""
        _directory(root)
        projects_dir = root / "Workspaces"
        _directory(projects_dir)
        removed = self._removed(root)
        discovered = []
        seen_ids = set()
        for entry, marker in self._managed_markers(root):
            if marker["slot"] in removed:
                continue
            identifier, database = _project_markers(entry)
            if identifier in seen_ids:
                raise LibraryError("storage-invalid")
            seen_ids.add(identifier)
            discovered.append((entry.lstat().st_mtime_ns, marker["slot"], marker, identifier, database))

        default_item = None
        # A paper project intentionally has no linked folder. It is always a named
        # intake, including when a registry is rebuilt before the first default exists.
        default_candidates = [item for item in discovered if item[2]["source_root"] is None
                              and (item[2]["default"] or not (root / "Workspaces" / item[1] /
                                                              "inputs" / "project-intake.json").exists())]
        if default_candidates:
            flagged = [item for item in default_candidates if item[2]["default"]]
            if flagged:
                named = [item for item in flagged if item[2]["name"] in (DEFAULT_NAME, _LEGACY_DEFAULT_NAME)]
                default_item = min(named or flagged, key=lambda item: (item[0], item[1]))
            else:
                named = [item for item in default_candidates if item[2]["name"] in (DEFAULT_NAME, _LEGACY_DEFAULT_NAME)]
                default_item = named[0] if len(named) == 1 else min(default_candidates, key=lambda item: (item[0], item[1]))

        ordered = sorted(discovered, key=lambda item: (item is not default_item, item[0], item[1]))
        projects = []
        for _, slot, marker, identifier, database in ordered:
            is_default = default_item is not None and slot == default_item[1]
            name = marker["name"]
            if is_default:
                name = DEFAULT_NAME if name in (None, _LEGACY_DEFAULT_NAME) else name
            elif name is None:
                name = f"Project {slot[:8]}"
            projects.append({"id": identifier, "database": database, "name": _name(name), "slot": slot})

        document = {
            "default_id": default_item[3] if default_item is not None else None,
            "default_slot": default_item[1] if default_item is not None else str(uuid4()),
            "projects": projects,
        }
        publish_metadata(root / _REGISTRY, document)
        return self._read(root)

    def _state(self, *, initialize=False, repair=False):
        root = library_root(self.anchor, required=not initialize)
        if initialize and not (self.anchor / LOCATION_FILE).exists():
            if root != self.anchor / "Library" or root.is_symlink():
                raise LibraryError("storage-invalid")
            root.mkdir(mode=0o700, exist_ok=True)
            _directory(root)
            projects = root / "Workspaces"
            projects.mkdir(mode=0o700, exist_ok=True)
            _directory(projects)
            if not (root / _REGISTRY).exists():
                # An interrupted atomic initial write can leave its temporary
                # file. Leave it intact while rebuilding the empty registry.
                if any(projects.iterdir()) or any(
                    entry != projects and (not entry.name.startswith(".trellin-")
                                           or not stat.S_ISREG(entry.lstat().st_mode))
                    for entry in root.iterdir()
                ):
                    raise LibraryError("storage-invalid")
                publish_metadata(root / _REGISTRY, {"default_id": None, "default_slot": str(uuid4()), "projects": []})
            registry = self._read(root)
            if registry["projects"] or any(projects.iterdir()):
                raise LibraryError("storage-invalid")
            publish_metadata(self.anchor / LOCATION_FILE, {"root": str(root)})
            return root, registry
        if repair and not (root / _REGISTRY).exists():
            return root, self._rebuild_registry(root)
        return root, self._read(root)

    def _read(self, root):
        _directory(root)
        _directory(root / "Workspaces")
        try:
            data = read_metadata(root / _REGISTRY)
        except FileNotFoundError:
            raise LibraryError("storage-invalid") from None
        if set(data) != _ROOT_INFO or not isinstance(data["projects"], list):
            raise LibraryError("storage-invalid")
        default_slot = uuid_text(data["default_slot"])
        ids, slots, external = set(), set(), set()
        for row in data["projects"]:
            if not isinstance(row, dict) or set(row) not in (
                {"id", "database", "name", "slot"}, {"id", "database", "name", "path"},
            ):
                raise LibraryError("storage-invalid")
            identifier = uuid_text(row["id"])
            uuid_text(row["database"])
            _name(row["name"])
            if identifier in ids:
                raise LibraryError("storage-invalid")
            ids.add(identifier)
            if "slot" in row:
                slot = uuid_text(row["slot"])
                if slot in slots or (slot == default_slot) != (identifier == data["default_id"]):
                    raise LibraryError("storage-invalid")
                slots.add(slot)
            else:
                path = stored_absolute_path(row["path"])
                if path.is_relative_to(root) or path in external:
                    raise LibraryError("storage-invalid")
                external.add(path)
        if data["default_id"] is not None:
            if uuid_text(data["default_id"]) not in ids or default_slot not in slots:
                raise LibraryError("storage-invalid")
        return data

    @staticmethod
    def _project(root, row):
        return {"id": row["id"], "name": row["name"], "path": str(_workspace_path(root, row)),
                "managed": "slot" in row}

    def status(self):
        with self._locked(exclusive=False):
            if (self.anchor / LOCATION_FILE).exists():
                root = library_root(self.anchor, required=True)
                if (root / _REGISTRY).exists():
                    data = self._read(root)
                    if not _legacy_default(data):
                        return self._status(root, data)
        with self._locked():
            root, data = self._state(initialize=True, repair=True)
            if _legacy_default(data):
                row = self._project_row(data, data["default_id"])
                row["name"] = DEFAULT_NAME
                if "slot" in row:
                    self._write_managed_marker(_workspace_path(root, row), row["slot"], DEFAULT_NAME, default=True)
                publish_metadata(root / _REGISTRY, data)
            return self._status(root, data)

    def ensure_ready(self):
        """Create the default library if missing and repair a deleted registry before restore (#285)."""
        return self.status()

    def settings(self):
        """Read the library's remembered project ID and saved node positions (#285)."""
        with self._locked(exclusive=False):
            if not (self.anchor / LOCATION_FILE).exists():
                return {"last_project_id": None, "positions": {}}
            root = library_root(self.anchor, required=True)
            if (root / _REGISTRY).exists():
                self._read(root)
                return _read_settings(root)
        with self._locked():
            root, _ = self._state(repair=True)
            return _read_settings(root)

    def remember_project(self, identifier):
        """Record the active project ID in the library's own settings and return its saved position."""
        project_id = uuid_text(identifier)
        with self._locked():
            root, data = self._state(repair=True)
            self._project_row(data, project_id)
            saved = _read_settings(root)
            if saved["last_project_id"] != project_id:
                saved["last_project_id"] = project_id
                _write_settings(root, saved)
            return saved["positions"].get(project_id)

    def save_position(self, identifier, claim_id, node_id):
        """Save a project's selected graph node in the library's own settings."""
        project_id = uuid_text(identifier)
        position = _position({"claimId": claim_id, "nodeId": node_id})
        with self._locked():
            root, data = self._state(repair=True)
            self._project_row(data, project_id)
            saved = _read_settings(root)
            if saved["positions"].get(project_id) != position:
                saved["positions"][project_id] = position
                _write_settings(root, saved)
            return position

    def import_legacy_positions(self, positions):
        """Migrate valid UUID-keyed legacy positions into library settings without overwriting existing ones."""
        if not isinstance(positions, dict) or not positions:
            return
        with self._locked():
            root, _ = self._state(initialize=True, repair=True)
            saved = _read_settings(root)
            changed = False
            for key, value in positions.items():
                try:
                    project_id = uuid_text(key)
                    position = _position(value)
                except LibraryError:
                    continue
                if project_id not in saved["positions"]:
                    saved["positions"][project_id] = position
                    changed = True
            if changed:
                _write_settings(root, saved)

    def _status(self, root, data):
        projects = [self._project(root, row) | {"default": row["id"] == data["default_id"]}
                    for row in data["projects"]]
        for project, row in zip(projects, data["projects"]):
            # The empty default stays the fallback but leaves the switcher once the researcher has a project.
            project["hidden"] = project["default"] and len(projects) > 1 and _is_empty(root, row)
        return {"root": str(root), "default_id": data["default_id"], "projects": projects}

    def rename(self, identifier, name):
        name = _name(name)
        with self._locked():
            root, data = self._state(repair=True)
            row = self._project_row(data, uuid_text(identifier))
            row["name"] = name
            if "slot" in row:
                self._write_managed_marker(
                    _workspace_path(root, row), row["slot"], name, default=row["id"] == data["default_id"],
                )
            publish_metadata(root / _REGISTRY, data)
            return self._project(root, row)

    def unregister(self, identifier):
        """Remove a project from the list. Its folder and database stay where they are."""
        with self._locked():
            root, data = self._state(repair=True)
            row = self._project_row(data, uuid_text(identifier))
            if row["id"] == data["default_id"]:
                raise LibraryError("storage-project")
            if "slot" in row:
                removed = self._removed(root)
                removed[row["slot"]] = {"id": row["id"], "name": row["name"]}
                publish_metadata(root / _REMOVED, {"projects": removed})
            data["projects"].remove(row)
            publish_metadata(root / _REGISTRY, data)
            saved = _read_settings(root)
            if saved["last_project_id"] == row["id"]:
                saved["last_project_id"] = None
                _write_settings(root, saved)
            return self._project(root, row)

    @staticmethod
    def _removed(root):
        try:
            data = read_metadata(root / _REMOVED)
        except FileNotFoundError:
            return {}
        projects = data.get("projects") if set(data) == {"format_version", "projects"} else None
        if not isinstance(projects, dict) or any(
            not isinstance(entry, dict) or set(entry) != {"id", "name"} for entry in projects.values()
        ):
            raise LibraryError("storage-invalid")
        for slot, entry in projects.items():
            uuid_text(slot)
            uuid_text(entry["id"])
            _name(entry["name"])
        return dict(projects)

    def _create(self, root, data, name, slot, *, default=False, binding=None, recover_existing=False):
        workspace = root / "Workspaces" / slot
        if workspace.exists() or workspace.is_symlink():
            # Recover a completed but unpublished workspace after an interrupted start.
            if not (default or recover_existing) or workspace.is_symlink():
                raise LibraryError("storage-project")
            identifier, database = _project_markers(workspace)
            _check_binding(workspace, {"id": identifier, "database": database})
            if workspace_registration(workspace) not in (None, (self.anchor, slot)):
                raise LibraryError("storage-project")
        else:
            try:
                create_workspace(workspace, minimal=True)
            except WorkspaceCreationError as error:
                raise LibraryError(str(error)) from None
            identifier, database = _project_markers(workspace)
        self._write_managed_marker(workspace, slot, name, default=default, binding=binding)
        data["projects"].append({"id": identifier, "database": database, "name": name, "slot": slot})
        if default:
            data["default_id"] = identifier
        publish_metadata(root / _REGISTRY, data)
        return workspace

    def open_default(self):
        with self._locked():
            root, data = self._state(initialize=True, repair=True)
            if data["default_id"] is not None:
                return self._registered_path(root, self._project_row(data, data["default_id"]))
            self._recover_pending_default(root, data)
            return self._create(root, data, DEFAULT_NAME, data["default_slot"], default=True)

    def _recover_pending_default(self, root, data):
        workspace = root / "Workspaces" / data["default_slot"]
        if not workspace.exists() and not workspace.is_symlink():
            return
        _directory(workspace)
        if workspace_registration(workspace) is not None:
            # Publication of this marker follows successful provisioning.
            return
        identifier = paths.workspace_id(workspace)
        if identifier is not None and paths.database_id(workspace) is not None:
            try:
                credentials.location(identifier).lstat()
            except FileNotFoundError:
                pass
            else:
                # The complete candidate must retain its slot if PostgreSQL
                # validation fails transiently on this launch.
                return
        # An interrupted or failed provisioning left an incomplete folder.
        # Preserve its contents and reserve an unused slot for the new attempt.
        data["default_slot"] = str(uuid4())
        publish_metadata(root / _REGISTRY, data)

    def create(self, name, *, operation_id=None):
        name = _name(name)
        slot = str(uuid4()) if operation_id is None else uuid_text(operation_id)
        with self._locked():
            root, data = self._state(initialize=True, repair=True)
            if operation_id is None:
                return self._create(root, data, name, slot)
            if slot == data["default_slot"] or slot in self._removed(root):
                raise LibraryError("storage-stale")
            existing = next((row for row in data["projects"] if row.get("slot") == slot), None)
            if existing is not None:
                if existing["name"] != name:
                    raise LibraryError("storage-stale")
                return self._registered_path(root, existing)
            workspace = root / "Workspaces" / slot
            recover = workspace.exists() and not workspace.is_symlink() and self._workspace_is_provisioned(workspace)
            return self._create(root, data, name, slot, recover_existing=recover)

    def confirm_intake(self, *, operation_id, mode, root, identity, draft):
        operation_id = uuid_text(operation_id)
        source = stored_absolute_path(root)
        identity = _stored_source_identity(identity)
        request_hash = intake_confirm.digest({"mode": mode, "root": root, "identity": identity, "draft": draft})
        _separate_source(source, self.anchor)
        with self._locked():
            library = library_root(self.anchor)
            receipt = library / f".trellin-intake-{operation_id}.json"
            slot = intake_confirm.reserved_slot(receipt, request_hash, mode, source, identity)
            if slot is None:
                _separate_source(source, library)
            library, state = self._state(initialize=True, repair=True)
            if slot and slot in self._removed(library):
                raise LibraryError("storage-project")
            row = next((row for row in state["projects"] if slot and row.get("slot") == slot), None)
            if row is not None:
                workspace = self._registered_path(library, row)
                _directory(workspace)
                stored = intake_confirm.stored(workspace)
                if stored is None or intake_confirm.digest(stored) != intake_confirm.digest(draft):
                    raise LibraryError("storage-verification")
                return self._project(library, row)

            pins = intake_confirm.references(draft, mode)
            name = _name(draft["title"])
            if mode == "folder" and any(marker["slot"] != slot for _, marker in self._source_matches(library, source)):
                raise LibraryError("workspace-occupied")
            workspace = library / "Workspaces" / slot if slot else None
            stored = marker = None
            if workspace is not None and (workspace.exists() or workspace.is_symlink()):
                _directory(workspace)
                stored = intake_confirm.stored(workspace)
                marker = workspace_marker(workspace)
                if stored is not None and intake_confirm.digest(stored) != intake_confirm.digest(draft):
                    raise LibraryError("storage-verification")
                if marker is not None and (stored is None or marker["anchor"] != self.anchor or marker["slot"] != slot
                                           or marker["name"] != name or marker["default"]
                                           or marker["source_root"] != (source if mode == "folder" else None)
                                           or marker["source_identity"] != (identity if mode == "folder" else None)):
                    raise LibraryError("storage-verification")
                if not self._workspace_is_provisioned(workspace):
                    if stored is not None:
                        raise LibraryError("storage-database")
                    # An interrupted provisioning may have created a directory or database.
                    # Leave it intact; only an unused slot can be provisioned again.
                    slot = None
            if stored is None:
                # Only accepted proposals can replay when the library moved beside their source.
                _separate_source(source, library)
                intake_confirm.verify(source, identity, draft, pins)
            if slot is None:
                slot = intake_confirm.reserve(receipt, request_hash, mode, source, identity)
                workspace = library / "Workspaces" / slot
            assert workspace is not None
            creating = not workspace.exists()
            if creating:
                try:
                    create_workspace(workspace, minimal=True,
                                     before_commit=lambda: intake_confirm.settle(source, identity, pins))
                except WorkspaceCreationError as error:
                    raise LibraryError(str(error)) from None
            identifier, database = _project_markers(workspace)
            row = {"id": identifier, "database": database, "slot": slot, "name": name}
            if any(item["id"] == identifier for item in state["projects"]):
                raise LibraryError("storage-verification")
            if not creating:
                _check_binding(workspace, row)
                if stored is None:
                    intake_confirm.settle(source, identity, pins)
            if stored is None:
                intake_confirm.publish(workspace, draft)
            if marker is None:
                binding = _new_source_binding(source, identity) if mode == "folder" else None
                self._write_managed_marker(workspace, slot, name, binding=binding)
            state["projects"].append(row)
            publish_metadata(library / _REGISTRY, state)
            return self._project(library, row)

    @staticmethod
    def _workspace_is_provisioned(workspace):
        try:
            identifier, _ = _project_markers(workspace)
        except LibraryError:
            return False
        try:
            saved = credentials.read(identifier)
        except (OSError, ValueError):
            raise LibraryError("storage-database") from None
        return saved is not None and all(saved.get(key) for key in credentials.KEYS)

    def read_intake(self, identifier):
        with self._reading_state() as (root, state):
            row = self._project_row(state, uuid_text(identifier))
            if "slot" not in row:
                raise LibraryError("storage-project")
            workspace = self._registered_path(root, row)
            _directory(workspace)
            draft = intake_confirm.stored(workspace)
            if draft is None:
                raise LibraryError("storage-project")
            return draft

    def project_for_source(self, source):
        """Find an active linked project without provisioning or repairing the library."""
        if not (self.anchor / LOCATION_FILE).exists():
            return None
        with self._locked(exclusive=False):
            root = library_root(self.anchor, required=True)
            data = self._read(root)
            matches = self._source_matches(root, source)
            if len(matches) > 1:
                raise LibraryError("storage-invalid")
            if not matches:
                return None
            _, marker = matches[0]
            row = next((item for item in data["projects"] if item.get("slot") == marker["slot"]), None)
            if row is None:
                return None
            self._registered_path(root, row)
            return self._project(root, row)

    def open_folder(self, location):
        """Open a known workspace or bind an ordinary directory to an app-owned one."""
        source, existing = inspect_folder(location)
        if existing is not None:
            return self.resolve_existing(existing)
        _separate_source(source, self.anchor)
        with self._locked():
            _separate_source(source, library_root(self.anchor))
            root, data = self._state(initialize=True, repair=True)
            matches = self._source_matches(root, source)
            if len(matches) > 1:
                raise LibraryError("storage-invalid")
            if matches:
                workspace, marker = matches[0]
                registration = marker["anchor"], marker["slot"]
                self._restore_managed(root, data, workspace, registration)
                return self._registered_path(root, self._managed_row(data, workspace, registration))
            try:
                name = _name(source.name)
            except LibraryError:
                name = "Research project"
            identity = source_identity(source)
            if identity is None:
                raise LibraryError("storage-destination")
            return self._create(root, data, name, str(uuid4()), binding=_new_source_binding(source, identity))

    def register_external(self, path):
        workspace = canonical_path(path)
        if workspace_registration(workspace) is not None:
            return
        identifier, database = _project_markers(workspace)
        with self._locked():
            root, data = self._state(initialize=True, repair=True)
            if workspace.is_relative_to(root):
                raise LibraryError("storage-project")
            known = next((row for row in data["projects"] if row["id"] == identifier), None)
            if known is not None:
                if (canonical_path(_workspace_path(root, known)) != workspace
                        or known["database"] != database):
                    raise LibraryError("storage-project")
                return self._project(root, known)
            name = workspace.parent.name if workspace.name == "Trellin" else workspace.name
            row = {"id": identifier, "database": database, "name": _name(name), "path": str(workspace)}
            data["projects"].append(row)
            publish_metadata(root / _REGISTRY, data)
            return self._project(root, row)

    @staticmethod
    def _project_row(data, identifier):
        row = next((entry for entry in data["projects"] if entry["id"] == identifier), None)
        if row is None:
            raise LibraryError("storage-project")
        return row

    def _registered_path(self, root, row):
        workspace = _workspace_path(root, row)
        if "path" in row:
            workspace = canonical_path(workspace)
            if workspace.is_relative_to(root):
                raise LibraryError("storage-verification")
        if _project_markers(workspace) != (row["id"], row["database"]):
            raise LibraryError("storage-verification")
        if "slot" in row and workspace_registration(workspace) != (self.anchor, row["slot"]):
            raise LibraryError("storage-verification")
        return workspace

    def _resolve_in_state(self, root, data, identifier, *, verify_database=False):
        row = self._project_row(data, uuid_text(identifier))
        workspace = self._registered_path(root, row)
        if verify_database:
            _check_binding(workspace, row)
        return workspace

    @contextmanager
    def _reading_state(self):
        with self._locked(exclusive=False):
            root = library_root(self.anchor, required=True)
            if (root / _REGISTRY).exists():
                yield root, self._read(root)
                return
        with self._locked():
            yield self._state(repair=True)

    def resolve_project(self, identifier, *, verify_database=False):
        with self._reading_state() as (root, data):
            return self._resolve_in_state(root, data, identifier, verify_database=verify_database)

    def _managed_row(self, data, workspace, registration):
        anchor, slot = registration
        if anchor != self.anchor:
            raise LibraryError("storage-project")
        row = next((item for item in data["projects"] if item.get("slot") == slot), None)
        if row is None or str(paths.workspace_id(workspace)) != row["id"]:
            raise LibraryError("storage-verification")
        return row

    def resolve_existing(self, location):
        workspace = canonical_path(location)
        registration = workspace_registration(workspace)
        if registration is None:
            return workspace
        with self._locked():
            root, data = self._state(repair=True)
            self._restore_managed(root, data, workspace, registration)
            row = self._managed_row(data, workspace, registration)
            return self._registered_path(root, row)

    def _restore_managed(self, root, data, workspace, registration):
        """Restore a removed project or finish publishing an already provisioned linked folder."""
        anchor, slot = registration
        if anchor != self.anchor or any(row.get("slot") == slot for row in data["projects"]):
            return
        removed = self._removed(root)
        entry = removed.get(slot)
        if workspace != root / "Workspaces" / slot:
            return
        if entry is None:
            marker = workspace_marker(workspace)
            if marker is None or marker["source_root"] is None:
                return
        identifier, database = _project_markers(workspace)
        if (entry is not None and identifier != entry["id"]) or any(row["id"] == identifier for row in data["projects"]):
            raise LibraryError("storage-verification")
        if entry is not None:
            name = entry["name"]
            self._write_managed_marker(workspace, slot, name)
        else:
            name = _name(marker["name"])
            _check_binding(workspace, {"id": identifier, "database": database})
        data["projects"].append({"id": identifier, "database": database, "name": name, "slot": slot})
        publish_metadata(root / _REGISTRY, data)
        if entry is not None:
            del removed[slot]
            publish_metadata(root / _REMOVED, {"projects": removed})

    def _describe_in_state(self, root, data, path, registration):
        if registration is not None:
            row = self._managed_row(data, path, registration)
            self._registered_path(root, row)
            return self._project(root, row)
        row = next((entry for entry in data["projects"] if _workspace_path(root, entry) == path), None)
        return self._project(root, row) if row is not None else None

    def describe(self, location):
        path = canonical_path(location)
        registration = workspace_registration(path)
        with self._locked(exclusive=False):
            root = library_root(self.anchor, required=True)
            if (root / _REGISTRY).exists():
                return self._describe_in_state(root, self._read(root), path, registration)
        with self._locked():
            root, data = self._state(repair=True)
            return self._describe_in_state(root, data, path, registration)

    def _preview(self, root, target, data, inventory):
        files, directories = inventory
        projects = [row for row in data["projects"] if "slot" in row]
        if any(Path(row["path"]).is_relative_to(target) for row in data["projects"] if "path" in row):
            raise LibraryError("storage-destination")
        # Unlisted external workspaces retain their verified attachment just as
        # removed managed workspaces retain their source marker.
        for relative in directories:
            catalog = Path(relative)
            if catalog.parent == Path(_EXTERNAL_SOURCES) and not catalog.name.startswith(".trellin-attach-"):
                _separate_source(_read_external_binding(root / catalog)["source_root"], target)
        for _, marker in self._managed_markers(root):
            if marker["source_root"] is not None:
                _separate_source(marker["source_root"], target)
        return {
            "source": str(root), "destination": str(target), "files": len(files),
            "bytes": sum(record["bytes"] for record in files.values()), "project_count": len(projects),
            "sha256": fingerprint({"source": str(root), "destination": str(target),
                                  "files": files, "directories": directories}),
        }

    def preview(self, destination):
        with self._locked(exclusive=False):
            root = library_root(self.anchor, required=True)
            if (root / _REGISTRY).exists():
                data = self._read(root)
                target = _destination(root, self.anchor, destination)
                return self._preview(root, target, data, _inventory(root))
        with self._locked():
            root, data = self._state(repair=True)
            target = _destination(root, self.anchor, destination)
            return self._preview(root, target, data, _inventory(root))

    def move(self, destination, sha256):
        with self._locked():
            root, data = self._state(repair=True)
            target = _destination(root, self.anchor, destination)
            inventory = _inventory(root)
            preview = self._preview(root, target, data, inventory)
            if preview["sha256"] != sha256:
                raise LibraryError("storage-stale")
            try:
                with TemporaryDirectory(dir=target.parent, prefix=".trellin-move-") as directory:
                    staged = Path(directory) / "library"
                    shutil.copytree(root, staged, symlinks=True)
                    if _inventory(staged) != inventory:
                        raise LibraryError("storage-verification")
                    for row in data["projects"]:
                        if "slot" not in row:
                            continue
                        workspace = _workspace_path(staged, row)
                        if workspace_registration(workspace) != (self.anchor, row["slot"]):
                            raise LibraryError("storage-verification")
                        _check_binding(workspace, row)
                    _sync_copy(staged, inventory)
                    if _inventory(root) != inventory:
                        raise LibraryError("storage-stale")
                    # Claim the exact destination without replacing a directory
                    # selected by another app or process after preview.
                    target.mkdir(mode=0o700)
                    reserved = target.lstat()
                    try:
                        staged.rename(target)
                    except OSError:
                        with suppress(OSError):
                            if reserved.st_ino == target.lstat().st_ino:
                                target.rmdir()
                        raise
                    _sync_file(target.parent)
                # The switched location is published last. The validated
                # source copy remains available for recovery.
                for row in data["projects"]:
                    if "slot" in row:
                        self._registered_path(target, row)
                publish_metadata(self.anchor / LOCATION_FILE, {"root": str(target)})
            except OSError:
                raise LibraryError("storage-unavailable") from None
            return {**preview, "root": str(target), "backup": str(root)}
