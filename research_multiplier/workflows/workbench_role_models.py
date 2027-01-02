"""Workspace-scoped per-role model selection for Planning, Proving, and Checking (#359).

Stored in private local settings (no database migration or signed-policy change). Every role
defaults to None so existing tasks inherit their current model unchanged until chosen.
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Literal, overload
from uuid import UUID

from research_multiplier.models.connections import ConnectionError
from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError


MAX_REQUEST_BYTES = 8192
ROLES = ("planning", "proving", "checking")
_MAX_REVISION = 2**53 - 1
_USABLE_STATUSES = frozenset({"connected", "untested"})
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS workspace_role_models (
        workspace_id TEXT PRIMARY KEY,
        revision INTEGER NOT NULL CHECK (revision > 0),
        roles TEXT NOT NULL
    )
"""


class RoleModelError(ValueError):
    """A stable workbench message key for per-role model settings."""


def _settings_file():
    return settings_directory() / "role-models.sqlite3"


def _empty_roles():
    return {role: None for role in ROLES}


def _connection_id(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) != 36:
        raise RoleModelError("role_models.invalid")
    try:
        parsed = UUID(value)
    except ValueError:
        raise RoleModelError("role_models.invalid") from None
    if str(parsed) != value:
        raise RoleModelError("role_models.invalid")
    return value


def _validated_document(document):
    if not isinstance(document, dict) or not {"revision", "roles"} <= document.keys() <= {
        "revision", "roles", "confirm_external",
    }:
        raise RoleModelError("role_models.invalid")
    revision = document["revision"]
    if type(revision) is not int or not 0 <= revision <= _MAX_REVISION:
        raise RoleModelError("role_models.invalid")
    confirm_external = document.get("confirm_external", False)
    if type(confirm_external) is not bool:
        raise RoleModelError("role_models.invalid")
    raw_roles = document["roles"]
    if not isinstance(raw_roles, dict) or raw_roles.keys() - set(ROLES):
        raise RoleModelError("role_models.invalid")
    roles = {role: _connection_id(raw_roles.get(role)) for role in ROLES}
    return revision, roles, confirm_external


def _authorized_grants(registry, workspace_id):
    if not hasattr(registry, "intake_grants"):
        return set()
    try:
        grants = registry.intake_grants(workspace_id)
    except ConnectionError:
        return set()
    return set(grants.keys()) if isinstance(grants, dict) else set()


def _validate_connections(workspace_id, roles, registry, *, confirm_external):
    selected = {cid for cid in roles.values() if cid is not None}
    if not selected:
        return
    try:
        listed = {
            row["id"]: row for row in registry.list()
            if row.get("fingerprint") and row.get("status") in _USABLE_STATUSES
        }
    except ConnectionError:
        raise RoleModelError("role_models.connection_unavailable") from None

    grants = _authorized_grants(registry, workspace_id)
    for cid in selected:
        if cid not in listed:
            raise RoleModelError("role_models.connection_unavailable")
        try:
            config, _identity = registry.resolve(cid)
        except (ConnectionError, KeyError, ValueError):
            raise RoleModelError("role_models.connection_unavailable") from None
        if not config.private and not confirm_external and cid not in grants:
            raise RoleModelError("role_models.cloud_authorization_required")


class RoleModels:
    """Persist per-role model selections for one workspace in local private settings."""

    def __init__(self, workspace, *, settings_file=None):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self._workspace_id = str(identifier) if identifier is not None else None
        self._file = Path(settings_file) if settings_file is not None else None

    @overload
    def _database(self, *, write: Literal[True]) -> AbstractContextManager[sqlite3.Connection]: ...

    @overload
    def _database(self, *, write: bool = False) -> AbstractContextManager[sqlite3.Connection | None]: ...

    @contextmanager
    def _database(self, *, write: bool = False) -> Iterator[sqlite3.Connection | None]:
        if self._workspace_id is None:
            raise RoleModelError("role_models.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=write) as database:
                if write:
                    if database is None:
                        raise RoleModelError("role_models.unavailable")
                    database.execute(_SCHEMA)
                yield database
        except (OSError, sqlite3.Error, json.JSONDecodeError, LibraryError):
            raise RoleModelError("role_models.unavailable") from None

    def read(self, registry=None):
        with self._database() as database:
            if database is None or not has_table(database, "workspace_role_models"):
                roles, revision = _empty_roles(), 0
            else:
                row = database.execute(
                    "SELECT revision, roles FROM workspace_role_models WHERE workspace_id = ?",
                    (self._workspace_id,),
                ).fetchone()
                if row is None:
                    roles, revision = _empty_roles(), 0
                else:
                    revision = row[0]
                    stored = json.loads(row[1])
                    roles = {role: stored.get(role) for role in ROLES}
        authorized = sorted(_authorized_grants(registry, self._workspace_id)) if registry is not None else []
        return {"roles": roles, "revision": revision, "authorized_connections": authorized}

    def save(self, document, registry):
        revision, roles, confirm_external = _validated_document(document)
        serialized = json.dumps(roles, ensure_ascii=False, sort_keys=True)
        with self._database(write=True) as database:
            current = database.execute(
                "SELECT revision, roles FROM workspace_role_models WHERE workspace_id = ?",
                (self._workspace_id,),
            ).fetchone()
            if current is not None and current[1] == serialized and revision in {current[0], current[0] - 1}:
                authorized = sorted(_authorized_grants(registry, self._workspace_id))
                return {"roles": roles, "revision": current[0], "authorized_connections": authorized}
            if revision == _MAX_REVISION or revision != (current[0] if current else 0):
                raise RoleModelError("role_models.conflict")
            _validate_connections(self._workspace_id, roles, registry, confirm_external=confirm_external)
            next_revision = revision + 1
            database.execute(
                """
                INSERT INTO workspace_role_models (workspace_id, revision, roles) VALUES (?, ?, ?)
                ON CONFLICT (workspace_id) DO UPDATE SET revision = excluded.revision, roles = excluded.roles
                """,
                (self._workspace_id, next_revision, serialized),
            )
        authorized = sorted(_authorized_grants(registry, self._workspace_id))
        return {"roles": roles, "revision": next_revision, "authorized_connections": authorized}


def resolve_role_config(
    workspace,
    role,
    *,
    fallback_config,
    registry,
    allow_external=True,
    settings_file=None,
):
    """Resolve the ModelConfig for a research role, inheriting fallback_config when unset."""
    if role not in ROLES:
        raise RoleModelError("role_models.invalid")
    store = RoleModels(workspace, settings_file=settings_file)
    try:
        current = store.read(registry)
    except RoleModelError:
        return fallback_config
    connection_id = current["roles"].get(role)
    if not connection_id:
        return fallback_config
    try:
        config, _identity = registry.resolve(connection_id)
    except (ConnectionError, KeyError, ValueError):
        raise RoleModelError("role_models.connection_unavailable") from None
    if not config.private and not allow_external:
        raise RoleModelError("role_models.cloud_authorization_required")
    return config


def run_role_step(
    workspace,
    role,
    *,
    fallback_config,
    registry,
    invoke,
    allow_external=True,
    settings_file=None,
):
    """Execute one bounded role step with its configured model and return structured attempt metadata."""
    config = resolve_role_config(
        workspace,
        role,
        fallback_config=fallback_config,
        registry=registry,
        allow_external=allow_external,
        settings_file=settings_file,
    )
    reply = invoke(config)
    return {
        "role": role,
        "model_provider": config.provider,
        "model_id": getattr(reply, "model_id", None) or config.model,
        "input_tokens": getattr(reply, "input_tokens", None),
        "output_tokens": getattr(reply, "output_tokens", None),
        "cost_usd": getattr(reply, "cost_usd", None),
        "output": getattr(reply, "output", reply),
    }
