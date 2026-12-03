"""Workspace-local Squad settings and read-only previews of the fixed Team workflow."""

from contextlib import contextmanager
import sqlite3

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError, uuid_text

from . import workbench_research_issues
from .workbench_agent_work import AgentWorkError


MAX_REQUEST_BYTES = 4096
_MAX_SQUADS = 100
_MAX_REVISION = 2**53 - 1
_ROLES = ("executor", "reviewer")
_CAPABILITIES = {
    "work.read", "input-pin.read", "delivery.read", "research.draft", "delivery.review", "input-content.read",
}
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_squads (
        workspace_id TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
        name TEXT NOT NULL, template_id TEXT NOT NULL, template_version INTEGER NOT NULL,
        executor_id TEXT NOT NULL, reviewer_id TEXT NOT NULL,
        PRIMARY KEY (workspace_id, id), CHECK (executor_id <> reviewer_id)
    )
"""
_FIELDS = ("id", "revision", "name", "template_id", "template_version", "executor_id", "reviewer_id")
_COLUMNS = ", ".join(_FIELDS)


class SquadError(ValueError):
    pass


def _templates():
    """Build fresh descriptors for the exact template versions shipped by this installation."""
    return [{
        "id": "execute-and-review", "version": 1, "max_rework": 1,
        "stages": [
            {"id": "execute", "role": "executor", "after": "approval"},
            {"id": "review", "role": "reviewer", "after": "delivery"},
            {"id": "rework", "role": "executor", "after": "return"},
            {"id": "review-rework", "role": "reviewer", "after": "revised_delivery"},
            {"id": "report", "after": "terminal_outcome"},
        ],
    }]


def _find_template(squad):
    version = squad["template_version"]
    if type(version) is int:
        for template in _templates():
            if (squad["template_id"], version) == (template["id"], template["version"]):
                return template
    return None


def _validated(document):
    if not isinstance(document, dict) or document.keys() != set(_FIELDS):
        raise SquadError("team_squads.invalid")
    name = document["name"]
    if (not isinstance(name, str) or not 1 <= len(name) <= 80 or not name.strip() or not name.isprintable()
            or _find_template(document) is None or type(document["revision"]) is not int
            or not 0 <= document["revision"] <= _MAX_REVISION):
        raise SquadError("team_squads.invalid")
    try:
        for key in ("id", "executor_id", "reviewer_id"):
            uuid_text(document[key])
    except LibraryError:
        raise SquadError("team_squads.invalid") from None
    if document["executor_id"] == document["reviewer_id"]:
        raise SquadError("team_squads.distinct_roles_required")
    return {**document, "name": name.strip()}


def _role_profiles(squad, profiles):
    agents = {agent["id"]: agent for agent in profiles}
    bindings = {}
    for role in _ROLES:
        agent = agents.get(squad[role + "_id"])
        if agent is None:
            raise SquadError(f"team_squads.{role}_missing")
        bindings[role] = agent
    return bindings


def require_template_capabilities(offer):
    """Check the fixed workflow's capabilities. Role bindings do not grant tool or source access."""
    required = offer["direction"].get("required_capabilities")
    if (not isinstance(required, list) or not required
            or any(not isinstance(item, str) or item not in _CAPABILITIES for item in required)
            or ("input-content.read" in required and not offer["inputs"])):
        raise AgentWorkError("capabilityUnavailable")


def _resolve(workspace_id, squad, offer, profiles, connections):
    """Resolve only from a snapshot of already-read metadata; no transport or queue access."""
    template = _find_template(squad)
    if template is None:
        raise SquadError("team_squads.template_unavailable")
    bindings = _role_profiles(squad, profiles)
    usable = {row["id"]: row for row in connections
              if row["fingerprint"] and row["status"] in {"connected", "untested"}}
    roles = {}
    for role, agent in bindings.items():
        connection = usable.get(agent["connection_id"])
        if connection is None:
            raise SquadError(f"team_squads.{role}_connection_unavailable")
        roles[role] = {"agent_id": agent["id"], "name": agent["name"], "revision": agent["revision"],
                       "connection_id": connection["id"], "connection_fingerprint": connection["fingerprint"]}
    offer_content = {"direction": offer["direction"], "inputs": offer["inputs"]}
    plan = {
        "workspace_id": workspace_id, "squad": squad, "roles": roles, "template": template,
        "offer": {"id": offer["id"], "fingerprint": fingerprint(offer_content),
                  "inputs": offer["inputs"]},
    }
    return {"plan": {**plan, "id": fingerprint(plan)}, "execution_authorized": False}


class TeamSquads:
    def __init__(self, workspace):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self.workspace_id = str(identifier) if identifier is not None else None

    @contextmanager
    def _database(self, *, write=False):
        if self.workspace_id is None:
            raise SquadError("team_squads.unavailable")
        try:
            with private_database(settings_directory() / "team-squads.sqlite3", write=write) as database:
                if database is not None:
                    database.row_factory = sqlite3.Row
                    if write:
                        database.execute(_SCHEMA)
                yield database
        except (OSError, sqlite3.Error, LibraryError):
            raise SquadError("team_squads.unavailable") from None

    def _get(self, database, identifier):
        if has_table(database, "team_squads"):
            row = database.execute(f"SELECT {_COLUMNS} FROM team_squads WHERE workspace_id = ? AND id = ?",
                                   (self.workspace_id, identifier)).fetchone()
            if row is not None:
                return dict(row)
        return None

    def snapshot(self):
        with self._database() as database:
            squads = []
            if has_table(database, "team_squads"):
                squads = [dict(row) for row in database.execute(
                    f"SELECT {_COLUMNS} FROM team_squads WHERE workspace_id = ? ORDER BY name COLLATE NOCASE, id",
                    (self.workspace_id,),
                )]
        return {"templates": _templates(), "squads": squads}

    def save(self, document, profiles):
        squad = _validated(document)
        revision = squad["revision"]
        with self._database(write=True) as database:
            current = self._get(database, squad["id"])
            if current and revision in (current["revision"] - 1, current["revision"]) and (
                {**squad, "revision": current["revision"]} == current
            ):
                return current
            if revision != (current["revision"] if current else 0) or revision == _MAX_REVISION:
                raise SquadError("team_squads.conflict")
            _role_profiles(squad, profiles.list())
            if current is None:
                count, = database.execute("SELECT count(*) FROM team_squads WHERE workspace_id = ?",
                                          (self.workspace_id,)).fetchone()
                if count >= _MAX_SQUADS:
                    raise SquadError("team_squads.limit")
            saved = {**squad, "revision": revision + 1}
            database.execute("""
                INSERT INTO team_squads (workspace_id, id, revision, name, template_id, template_version, executor_id, reviewer_id)
                VALUES (:workspace_id, :id, :revision, :name, :template_id, :template_version, :executor_id, :reviewer_id)
                ON CONFLICT(workspace_id, id) DO UPDATE SET revision = excluded.revision, name = excluded.name,
                    template_id = excluded.template_id, template_version = excluded.template_version,
                    executor_id = excluded.executor_id, reviewer_id = excluded.reviewer_id
            """, {**saved, "workspace_id": self.workspace_id})
            return saved

    def _selected(self, store, squad_id):
        if str(store.workspace_id) != self.workspace_id:
            raise SquadError("team_squads.not_found")
        with self._database() as database:
            squad = self._get(database, str(squad_id))
        if squad is None:
            raise SquadError("team_squads.not_found")
        return squad

    def preview(self, store, squad_id, offer_id, profiles, registry, current_observations):
        squad = self._selected(store, squad_id)
        offer = workbench_research_issues.read_offer(store, offer_id, current_observations)
        require_template_capabilities(offer)
        return _resolve(self.workspace_id, squad, offer, profiles.list(), registry.list())

    def resolve_offer(self, store, squad_id, offer, profiles, registry):
        return _resolve(self.workspace_id, self._selected(store, squad_id), offer, profiles.list(), registry.list())
