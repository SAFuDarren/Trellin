# SPDX-License-Identifier: Apache-2.0
"""Filesystem, external-source binding, inventory, and settings helpers for desktop_library."""

from contextlib import suppress
import os
from pathlib import Path
import re
import shutil
import stat
from uuid import uuid4

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import (
    LibraryError,
    MANAGED_FILE,
    _stored_source_identity,
    canonical_path,
    publish_metadata,
    read_metadata,
    stored_absolute_path,
    uuid_text,
    workspace_marker,
)
from research_multiplier.storage.project_archive import _fingerprint
from research_multiplier.workflows import desktop_references


_REGISTRY = "registry.json"
_EXTERNAL_SOURCES = "ExternalSources"
_BINDING_FILE = "binding.json"
# Managed projects removed from the list keep their folder; this records their name so Open Folder restores it.
_REMOVED = "removed.json"
_SETTINGS = "settings.json"
DEFAULT_NAME = "My research"
# Earlier releases named the default project after the library itself (#302).
_LEGACY_DEFAULT_NAME = "Library"
_ROOT_INFO = {"format_version", "default_id", "default_slot", "projects"}
_NODE_ID = re.compile(r"^[a-z-]+:[0-9a-f:-]+$")


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 120 or not value.isprintable():
        raise LibraryError("storage-project")
    return value.strip()


def _directory(path):
    try:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError
    except (OSError, ValueError):
        raise LibraryError("storage-unavailable") from None


def _workspace_path(root, row):
    return Path(row["path"]) if "path" in row else root / "Workspaces" / row["slot"]


def _separate_source(source, data_root):
    if (any(_same_source(source, parent) for parent in (data_root, *data_root.parents))
            or any(_same_source(data_root, parent) for parent in (source, *source.parents))):
        raise LibraryError("storage-destination")


def _same_source(source, saved):
    if source == saved:
        return True
    if str(source).casefold() == str(saved).casefold():
        # Path.resolve can preserve spelling on a case-insensitive volume.
        with suppress(OSError):
            return source.samefile(saved)
    return False


def _new_source_binding(root, identity):
    return {"source_root": root, "source_identity": identity, "source_revision": str(uuid4())}


def _source_revision(identifier, binding):
    return binding["source_revision"] or identifier


def _require_source_revision(identifier, binding, expected):
    revision = _source_revision(identifier, binding)
    if revision != uuid_text(expected):
        raise LibraryError("storage-stale")
    return revision


def _source_reply(identifier, binding, status):
    return {
        "source_id": identifier, "root": str(binding["source_root"]),
        "revision": _source_revision(identifier, binding), "status": status,
    }


def _external_source(root, row):
    catalog = root / _EXTERNAL_SOURCES / row["id"]
    # A missing directory means no attachment. An incomplete or redirected
    # published directory must never be treated as an unused destination.
    for directory in (catalog.parent, catalog):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            return catalog, None
        if not stat.S_ISDIR(info.st_mode):
            raise LibraryError("storage-invalid")
    return catalog, _read_external_binding(catalog, row)


def _read_external_binding(catalog, row=None):
    try:
        doc = read_metadata(catalog / _BINDING_FILE)
        if not stat.S_ISREG((catalog / desktop_references.REFERENCES_FILE).lstat().st_mode):
            raise LibraryError("storage-invalid")
    except FileNotFoundError:
        raise LibraryError("storage-invalid") from None
    if doc.keys() != {"format_version", "id", "database", "path", "source_root", "source_identity", "source_revision"}:
        raise LibraryError("storage-invalid")
    if doc["id"] != uuid_text(catalog.name) or (row is not None and any(
        doc[key] != row[key] for key in ("database", "path")
    )):
        raise LibraryError("storage-verification")
    return {
        "source_root": stored_absolute_path(doc["source_root"]),
        "source_identity": _stored_source_identity(doc["source_identity"]),
        "source_revision": uuid_text(doc["source_revision"]),
    }


def _publish_external_binding(catalog, row, binding, *, publisher=publish_metadata):
    publisher(catalog / _BINDING_FILE, {
        "id": row["id"], "database": row["database"], "path": row["path"],
        **binding, "source_root": str(binding["source_root"]),
    })


def _project_markers(workspace):
    try:
        paths.workspace_details(workspace)
        identifier = paths.workspace_id(workspace)
        database = paths.database_id(workspace)
        if identifier is None or database is None:
            raise ValueError
    except (OSError, ValueError):
        raise LibraryError("storage-project") from None
    return str(identifier), str(database)


def _inventory(root):
    """Compare files, directory structure and permissions without following links."""
    files, directories = {}, {}
    try:
        _directory(root)
        for parent, children, names in os.walk(root, onerror=_scan_error):
            parent = Path(parent)
            for child in children:
                directory = parent / child
                info = directory.lstat()
                if not stat.S_ISDIR(info.st_mode):
                    raise LibraryError("storage-verification")
                directories[directory.relative_to(root).as_posix()] = stat.S_IMODE(info.st_mode)
            for name in names:
                file = parent / name
                info = file.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise LibraryError("storage-verification")
                files[file.relative_to(root).as_posix()] = {**_fingerprint(file), "mode": stat.S_IMODE(info.st_mode)}
    except OSError:
        raise LibraryError("storage-verification") from None
    return files, directories


def _scan_error(error):
    raise error


def _reject_storage_path(path):
    paths._reject_program_path(path)
    if any(parent.suffix.casefold() == ".app" for parent in (path, *path.parents)):
        raise ValueError


def _sync_file(path):
    descriptor = os.open(path, os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _sync_copy(staged, inventory):
    files, directories = inventory
    for relative in files:
        _sync_file(staged / relative)
    for relative in sorted(directories, key=lambda name: name.count("/"), reverse=True):
        _sync_file(staged / relative)
    _sync_file(staged)


def _destination(source, anchor, location):
    try:
        entered = Path(location)
        target = canonical_path(entered)
        if (target.is_relative_to(source) or source.is_relative_to(target) or anchor.is_relative_to(target)
                or target != canonical_path(entered.parent) / entered.name
                or target.exists() or target.is_symlink() or not target.parent.is_dir()
                or paths._workspace_above(target.parent) is not None):
            raise ValueError
        _reject_storage_path(target)
    except (OSError, TypeError, ValueError):
        raise LibraryError("storage-destination") from None
    return target


def _legacy_default(data):
    default = data["default_id"]
    return default is not None and any(
        row["id"] == default and row["name"] == _LEGACY_DEFAULT_NAME for row in data["projects"]
    )


def _position(value):
    if not isinstance(value, dict) or set(value) != {"claimId", "nodeId"}:
        raise LibraryError("storage-invalid")
    claim_id = uuid_text(value["claimId"])
    node_id = value["nodeId"]
    if not isinstance(node_id, str) or len(node_id.encode("utf-8")) > 100 or _NODE_ID.fullmatch(node_id) is None:
        raise LibraryError("storage-invalid")
    return {"claimId": claim_id, "nodeId": node_id}


def _read_settings(root):
    """Saved preferences are a hint for what to open, never a condition for opening (#285)."""
    empty = {"last_project_id": None, "positions": {}}
    try:
        raw = read_metadata(root / _SETTINGS)
    except (FileNotFoundError, LibraryError):
        return empty
    if not (set(raw) <= {"format_version", "last_project_id", "positions"}):
        return empty
    last_id = None
    if raw.get("last_project_id") is not None:
        with suppress(LibraryError):
            last_id = uuid_text(raw["last_project_id"])
    positions = {}
    raw_positions = raw.get("positions")
    if isinstance(raw_positions, dict):
        for key, value in raw_positions.items():
            with suppress(LibraryError):
                positions[uuid_text(key)] = _position(value)
    return {"last_project_id": last_id, "positions": positions}


def _write_settings(root, data):
    publish_metadata(root / _SETTINGS, {"last_project_id": data["last_project_id"], "positions": data["positions"]})
