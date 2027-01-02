"""Workspace-local Squad settings, reusable methodology presets, and workflow plan resolution."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
import json
import sqlite3
from typing import Literal, overload

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError, uuid_text

from . import workbench_research_issues
from .workbench_agent_work import AgentWorkError


MAX_REQUEST_BYTES = 16384
_MAX_SQUADS = 100
_MAX_PRESETS = 50
_MAX_REVISION = 2**53 - 1
_ROLES = ("executor", "reviewer")
_GUIDANCE_ROLES = ("proposer", "executor", "reviewer")
ADVANCEMENT_POLICIES = ("human_gate", "ready_to_approve")
PROMOTION_POLICIES = ("report_only", "promote_to_library", "apply_to_folder")
_CAPABILITIES = {
    "work.read", "input-pin.read", "delivery.read", "research.draft", "delivery.review", "input-content.read",
}
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_squads (
        workspace_id TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
        name TEXT NOT NULL, template_id TEXT NOT NULL, template_version INTEGER NOT NULL,
        executor_id TEXT NOT NULL, reviewer_id TEXT NOT NULL,
        proposer_id TEXT, methodology_preset_id TEXT, role_guidance TEXT,
        advancement_policy TEXT, promotion_policy TEXT,
        PRIMARY KEY (workspace_id, id), CHECK (executor_id <> reviewer_id)
    )
"""
_PRESETS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS methodology_presets (
        workspace_id TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
        name TEXT NOT NULL, summary TEXT NOT NULL,
        proposer_rules TEXT NOT NULL, executor_rules TEXT NOT NULL, reviewer_rules TEXT NOT NULL,
        PRIMARY KEY (workspace_id, id)
    )
"""
_BASE_FIELDS = ("id", "revision", "name", "template_id", "template_version", "executor_id", "reviewer_id")
_OPTIONAL_FIELDS = ("proposer_id", "methodology_preset_id", "role_guidance", "advancement_policy", "promotion_policy")
_ALL_COLUMNS = _BASE_FIELDS + _OPTIONAL_FIELDS
_COLUMNS = ", ".join(_ALL_COLUMNS)
_PRESET_FIELDS = ("id", "revision", "name", "summary", "proposer_rules", "executor_rules", "reviewer_rules")
_PRESET_COLUMNS = ", ".join(_PRESET_FIELDS)

_BUILTIN_PRESETS = (
    {
        "id": "rigorous-proof",
        "revision": 1,
        "builtin": True,
        "name": "Rigorous proof & derivation",
        "summary": "State hypotheses, domain, and quantifiers explicitly; separate proved steps from gaps and check boundary cases.",
        "proposer_rules": (
            "Frame each Research Issue with exact assumptions, target claim or lemma statement, "
            "and verifiable acceptance criteria."
        ),
        "executor_rules": (
            "Separate proved steps from assumptions or open obligations. Check boundary cases and cite exact "
            "input evidence before claiming completion."
        ),
        "reviewer_rules": (
            "Audit every logical step, quantifier scope, hidden assumption, and edge case. Return for rework "
            "if any step is unverified or hand-waved."
        ),
    },
    {
        "id": "counterexample-first",
        "revision": 1,
        "builtin": True,
        "name": "Counterexample-first verification",
        "summary": "Stress-test conjectures on small or adversarial cases before investing in a full proof.",
        "proposer_rules": (
            "Include concrete small or extreme test regimes and explicit falsification targets in the acceptance criteria."
        ),
        "executor_rules": (
            "Test degenerate, boundary, and adversarial regimes first. Report any counterexample or sharpened "
            "hypothesis immediately instead of forcing an invalid proof."
        ),
        "reviewer_rules": (
            "Verify whether edge cases were genuinely checked rather than skipped, and check whether any "
            "counterexample invalidates the claimed scope."
        ),
    },
    {
        "id": "literature-synthesis",
        "revision": 1,
        "builtin": True,
        "name": "Literature & extension synthesis",
        "summary": "Compare candidate extensions, corollaries, and prior results on equal footing with traceable evidence.",
        "proposer_rules": (
            "Anchor each proposed issue to existing results, specifying whether it explores an extension, "
            "corollary, or potential cross-result link."
        ),
        "executor_rules": (
            "Compare against existing results under matched assumptions, tasks, and metrics. Distinguish proved "
            "theorems, numerical checks, and unverified conjectures."
        ),
        "reviewer_rules": (
            "Check that every comparison aligns scope and assumptions, and that every claimed delta or link "
            "is grounded in the supplied evidence."
        ),
    },
    {
        "id": "general-explicit-cost",
        "revision": 1,
        "builtin": True,
        "name": "General task with explicit cost terms",
        "summary": "Keep existing notation and record non-ideal assumptions as explicit computable cost terms rather than dropping cases.",
        "proposer_rules": (
            "Preserve established notation and state which non-ideal regimes should be handled through explicit "
            "computable cost terms rather than excluded."
        ),
        "executor_rules": (
            "Reuse existing notation without cosmetic renames. When an ideal assumption fails, quantify the "
            "mismatch as an explicit computable cost term."
        ),
        "reviewer_rules": (
            "Check notation consistency and verify that non-ideal cases are bounded by explicit computable terms "
            "rather than silently assumed away."
        ),
    },
)


class SquadError(ValueError):
    pass


def _templates():
    """Build fresh descriptors for the exact template versions shipped by this installation."""
    return [
        {
            "id": "execute-and-review", "version": 1, "max_rework": 1,
            "stages": [
                {"id": "execute", "role": "executor", "after": "approval"},
                {"id": "review", "role": "reviewer", "after": "delivery"},
                {"id": "rework", "role": "executor", "after": "return"},
                {"id": "review-rework", "role": "reviewer", "after": "revised_delivery"},
                {"id": "report", "after": "terminal_outcome"},
            ],
        },
        {
            "id": "literature-research", "version": 1, "max_rework": 1,
            "max_concurrency": 2, "partial_policy": "require_all",
            "stages": [
                {"id": "gather", "role": "executor", "after": "approval"},
                {"id": "join", "role": "executor", "after": "branches"},
                {"id": "review", "role": "reviewer", "after": "delivery"},
                {"id": "rework", "role": "executor", "after": "return"},
                {"id": "review-rework", "role": "reviewer", "after": "revised_delivery"},
                {"id": "report", "after": "terminal_outcome"},
            ],
        },
    ]


def builtin_presets():
    """Return fresh copies of shipped methodology presets."""
    return [dict(item) for item in _BUILTIN_PRESETS]


def _find_template(squad):
    version = squad["template_version"]
    if type(version) is int:
        for template in _templates():
            if (squad["template_id"], version) == (template["id"], template["version"]):
                return template
    return None


def _is_clean_text(value, *, max_len, allow_newlines=False, allow_empty=False):
    if not isinstance(value, str) or len(value) > max_len:
        return False
    stripped = value.strip()
    if not allow_empty and not stripped:
        return False
    check = value.replace("\n", " ").replace("\r", " ") if allow_newlines else value
    return check.isprintable()


def _validated_guidance(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw.keys()) - set(_GUIDANCE_ROLES):
        raise SquadError("team_squads.invalid")
    cleaned = {}
    for role, text in raw.items():
        if not _is_clean_text(text, max_len=1000, allow_newlines=True, allow_empty=True):
            raise SquadError("team_squads.invalid")
        stripped = text.strip()
        if stripped:
            cleaned[role] = stripped
    return cleaned or None


def _validated(document):
    if not isinstance(document, dict):
        raise SquadError("team_squads.invalid")
    keys = set(document.keys())
    if not set(_BASE_FIELDS).issubset(keys) or keys - set(_ALL_COLUMNS):
        raise SquadError("team_squads.invalid")
    name = document["name"]
    if (not _is_clean_text(name, max_len=80) or _find_template(document) is None
            or type(document["revision"]) is not int or not 0 <= document["revision"] <= _MAX_REVISION):
        raise SquadError("team_squads.invalid")
    try:
        for key in ("id", "executor_id", "reviewer_id"):
            uuid_text(document[key])
    except LibraryError:
        raise SquadError("team_squads.invalid") from None
    if document["executor_id"] == document["reviewer_id"]:
        raise SquadError("team_squads.distinct_roles_required")

    result = {key: document[key] for key in _BASE_FIELDS}
    result["name"] = name.strip()

    proposer_id = document.get("proposer_id")
    if proposer_id is not None and proposer_id != "":
        try:
            result["proposer_id"] = uuid_text(proposer_id)
        except LibraryError:
            raise SquadError("team_squads.invalid") from None

    preset_id = document.get("methodology_preset_id")
    if preset_id is not None and preset_id != "":
        if not _is_clean_text(preset_id, max_len=80):
            raise SquadError("team_squads.invalid")
        result["methodology_preset_id"] = preset_id.strip()

    guidance = _validated_guidance(document.get("role_guidance"))
    if guidance:
        result["role_guidance"] = guidance

    advancement = document.get("advancement_policy")
    if advancement is not None and advancement != "":
        if advancement not in ADVANCEMENT_POLICIES:
            raise SquadError("team_squads.invalid")
        result["advancement_policy"] = advancement

    promotion = document.get("promotion_policy")
    if promotion is not None and promotion != "":
        if promotion not in PROMOTION_POLICIES:
            raise SquadError("team_squads.invalid")
        result["promotion_policy"] = promotion

    return result


def _validated_preset(document):
    if not isinstance(document, dict) or set(document.keys()) != set(_PRESET_FIELDS):
        raise SquadError("team_squads.preset_invalid")
    try:
        preset_id = uuid_text(document["id"])
    except LibraryError:
        raise SquadError("team_squads.preset_invalid") from None
    revision = document["revision"]
    if type(revision) is not int or not 0 <= revision <= _MAX_REVISION:
        raise SquadError("team_squads.preset_invalid")
    if not _is_clean_text(document["name"], max_len=80):
        raise SquadError("team_squads.preset_invalid")
    if not _is_clean_text(document["summary"], max_len=240, allow_empty=True):
        raise SquadError("team_squads.preset_invalid")
    rules = {}
    for field in ("proposer_rules", "executor_rules", "reviewer_rules"):
        if not _is_clean_text(document[field], max_len=1500, allow_newlines=True, allow_empty=True):
            raise SquadError("team_squads.preset_invalid")
        rules[field] = document[field].strip()
    if not any(rules.values()):
        raise SquadError("team_squads.preset_invalid")
    return {
        "id": preset_id,
        "revision": revision,
        "name": document["name"].strip(),
        "summary": document["summary"].strip(),
        **rules,
    }


def _row_to_squad(row):
    item = {key: row[key] for key in _BASE_FIELDS}
    if "proposer_id" in row.keys() and row["proposer_id"]:
        item["proposer_id"] = row["proposer_id"]
    if "methodology_preset_id" in row.keys() and row["methodology_preset_id"]:
        item["methodology_preset_id"] = row["methodology_preset_id"]
    if "role_guidance" in row.keys() and row["role_guidance"]:
        try:
            parsed = json.loads(row["role_guidance"])
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and parsed:
            item["role_guidance"] = parsed
    if "advancement_policy" in row.keys() and row["advancement_policy"]:
        item["advancement_policy"] = row["advancement_policy"]
    if "promotion_policy" in row.keys() and row["promotion_policy"]:
        item["promotion_policy"] = row["promotion_policy"]
    return item


def _ensure_schema(database):
    database.execute(_SCHEMA)
    existing = {row[1] for row in database.execute("PRAGMA table_info(team_squads)")}
    for column in _OPTIONAL_FIELDS:
        if column not in existing:
            database.execute(f"ALTER TABLE team_squads ADD COLUMN {column} TEXT")
    database.execute(_PRESETS_SCHEMA)


def _select_squad_columns(database):
    existing = {row[1] for row in database.execute("PRAGMA table_info(team_squads)")}
    return ", ".join(column for column in _ALL_COLUMNS if column in existing)


def _role_profiles(squad, profiles):
    agents = {agent["id"]: agent for agent in profiles}
    bindings = {}
    for role in _ROLES:
        agent = agents.get(squad[role + "_id"])
        if agent is None:
            raise SquadError(f"team_squads.{role}_missing")
        bindings[role] = agent
    if squad.get("proposer_id"):
        proposer = agents.get(squad["proposer_id"])
        if proposer is None:
            raise SquadError("team_squads.proposer_missing")
    return bindings


def compose_role_instructions(squad, role, base_instructions, presets):
    """Append the Squad's attached methodology preset and per-role guidance to base agent instructions."""
    parts = []
    base = (base_instructions or "").strip()
    if base:
        parts.append(base)
    preset_id = squad.get("methodology_preset_id")
    if preset_id:
        preset = next((item for item in presets if item["id"] == preset_id), None)
        if preset is not None:
            rule_text = (preset.get(f"{role}_rules") or "").strip()
            if rule_text:
                parts.append(f"[Methodology preset: {preset['name']}]\n{rule_text}")
    guidance_text = ((squad.get("role_guidance") or {}).get(role) or "").strip()
    if guidance_text:
        parts.append(f"[Squad {role} guidance]\n{guidance_text}")
    if not parts:
        return base_instructions or ""
    if len(parts) == 1 and base and not preset_id and not guidance_text:
        return base_instructions
    return "\n\n".join(parts)


def require_template_capabilities(offer):
    """Check the fixed workflow's capabilities. Role bindings do not grant tool or source access."""
    required = offer["direction"].get("required_capabilities")
    if (not isinstance(required, list) or not required
            or any(not isinstance(item, str) or item not in _CAPABILITIES for item in required)
            or ("input-content.read" in required and not offer["inputs"])):
        raise AgentWorkError("capabilityUnavailable")


def _resolve(workspace_id, squad, offer, profiles, connections, presets=None):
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

    # Keep plan["squad"] free of raw instruction text so plans remain safe to store and fingerprint.
    plan_squad = {key: value for key, value in squad.items() if key != "role_guidance"}
    workflow = {}
    if squad.get("proposer_id"):
        proposer = next((agent for agent in profiles if agent["id"] == squad["proposer_id"]), None)
        if proposer is None:
            raise SquadError("team_squads.proposer_missing")
        proposer_conn = usable.get(proposer["connection_id"])
        if proposer_conn is None:
            raise SquadError("team_squads.proposer_connection_unavailable")
        workflow["proposer"] = {
            "agent_id": proposer["id"],
            "name": proposer["name"],
            "revision": proposer["revision"],
            "connection_id": proposer_conn["id"],
            "connection_fingerprint": proposer_conn["fingerprint"],
        }
    if squad.get("methodology_preset_id"):
        catalog = presets if presets is not None else builtin_presets()
        preset = next((item for item in catalog if item["id"] == squad["methodology_preset_id"]), None)
        if preset is None:
            raise SquadError("team_squads.preset_missing")
        workflow["methodology_preset"] = {
            "id": preset["id"],
            "name": preset["name"],
            "builtin": bool(preset.get("builtin")),
            "revision": preset["revision"],
        }
    if squad.get("role_guidance"):
        workflow["role_guidance_sha256"] = fingerprint(squad["role_guidance"])
    if squad.get("advancement_policy"):
        workflow["advancement_policy"] = squad["advancement_policy"]
    if squad.get("promotion_policy"):
        workflow["promotion_policy"] = squad["promotion_policy"]

    offer_content = {"direction": offer["direction"], "inputs": offer["inputs"]}
    plan = {
        "workspace_id": workspace_id, "squad": plan_squad, "roles": roles, "template": template,
        "offer": {"id": offer["id"], "fingerprint": fingerprint(offer_content),
                  "inputs": offer["inputs"]},
    }
    if workflow:
        plan["workflow"] = workflow
    return {"plan": {**plan, "id": fingerprint(plan)}, "execution_authorized": False}


class TeamSquads:
    def __init__(self, workspace):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self.workspace_id = str(identifier) if identifier is not None else None

    @overload
    def _database(self, *, write: Literal[True]) -> AbstractContextManager[sqlite3.Connection]: ...

    @overload
    def _database(self, *, write: bool = False) -> AbstractContextManager[sqlite3.Connection | None]: ...

    @contextmanager
    def _database(self, *, write: bool = False) -> Iterator[sqlite3.Connection | None]:
        if self.workspace_id is None:
            raise SquadError("team_squads.unavailable")
        try:
            with private_database(settings_directory() / "team-squads.sqlite3", write=write) as database:
                if write:
                    if database is None:
                        raise SquadError("team_squads.unavailable")
                    database.row_factory = sqlite3.Row
                    _ensure_schema(database)
                elif database is not None:
                    database.row_factory = sqlite3.Row
                yield database
        except (OSError, sqlite3.Error, LibraryError):
            raise SquadError("team_squads.unavailable") from None

    def _get(self, database, identifier):
        if has_table(database, "team_squads"):
            cols = _select_squad_columns(database)
            row = database.execute(f"SELECT {cols} FROM team_squads WHERE workspace_id = ? AND id = ?",
                                   (self.workspace_id, identifier)).fetchone()
            if row is not None:
                return _row_to_squad(row)
        return None

    def _custom_presets(self, database):
        if not has_table(database, "methodology_presets"):
            return []
        return [
            {**dict(row), "builtin": False}
            for row in database.execute(
                f"SELECT {_PRESET_COLUMNS} FROM methodology_presets WHERE workspace_id = ? ORDER BY name COLLATE NOCASE, id",
                (self.workspace_id,),
            )
        ]

    def list_presets(self):
        with self._database() as database:
            custom = self._custom_presets(database) if database is not None else []
        return builtin_presets() + custom

    def snapshot(self):
        with self._database() as database:
            squads = []
            custom = []
            if database is not None:
                if has_table(database, "team_squads"):
                    cols = _select_squad_columns(database)
                    squads = [_row_to_squad(row) for row in database.execute(
                        f"SELECT {cols} FROM team_squads WHERE workspace_id = ? ORDER BY name COLLATE NOCASE, id",
                        (self.workspace_id,),
                    )]
                custom = self._custom_presets(database)
        return {"templates": _templates(), "squads": squads, "presets": builtin_presets() + custom}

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
            if squad.get("methodology_preset_id"):
                catalog = builtin_presets() + self._custom_presets(database)
                if not any(item["id"] == squad["methodology_preset_id"] for item in catalog):
                    raise SquadError("team_squads.preset_missing")
            if current is None:
                count, = database.execute("SELECT count(*) FROM team_squads WHERE workspace_id = ?",
                                          (self.workspace_id,)).fetchone()
                if count >= _MAX_SQUADS:
                    raise SquadError("team_squads.limit")
            saved = {**squad, "revision": revision + 1}
            params = {
                "workspace_id": self.workspace_id,
                "id": saved["id"],
                "revision": saved["revision"],
                "name": saved["name"],
                "template_id": saved["template_id"],
                "template_version": saved["template_version"],
                "executor_id": saved["executor_id"],
                "reviewer_id": saved["reviewer_id"],
                "proposer_id": saved.get("proposer_id"),
                "methodology_preset_id": saved.get("methodology_preset_id"),
                "role_guidance": json.dumps(saved["role_guidance"], sort_keys=True) if saved.get("role_guidance") else None,
                "advancement_policy": saved.get("advancement_policy"),
                "promotion_policy": saved.get("promotion_policy"),
            }
            database.execute("""
                INSERT INTO team_squads (
                    workspace_id, id, revision, name, template_id, template_version, executor_id, reviewer_id,
                    proposer_id, methodology_preset_id, role_guidance, advancement_policy, promotion_policy
                )
                VALUES (
                    :workspace_id, :id, :revision, :name, :template_id, :template_version, :executor_id, :reviewer_id,
                    :proposer_id, :methodology_preset_id, :role_guidance, :advancement_policy, :promotion_policy
                )
                ON CONFLICT(workspace_id, id) DO UPDATE SET revision = excluded.revision, name = excluded.name,
                    template_id = excluded.template_id, template_version = excluded.template_version,
                    executor_id = excluded.executor_id, reviewer_id = excluded.reviewer_id,
                    proposer_id = excluded.proposer_id, methodology_preset_id = excluded.methodology_preset_id,
                    role_guidance = excluded.role_guidance, advancement_policy = excluded.advancement_policy,
                    promotion_policy = excluded.promotion_policy
            """, params)
            return saved

    def save_preset(self, document):
        preset = _validated_preset(document)
        revision = preset["revision"]
        if any(item["id"] == preset["id"] for item in _BUILTIN_PRESETS):
            raise SquadError("team_squads.preset_invalid")
        with self._database(write=True) as database:
            row = database.execute(
                f"SELECT {_PRESET_COLUMNS} FROM methodology_presets WHERE workspace_id = ? AND id = ?",
                (self.workspace_id, preset["id"]),
            ).fetchone()
            current = dict(row) if row is not None else None
            if current and revision in (current["revision"] - 1, current["revision"]) and (
                {**preset, "revision": current["revision"]} == current
            ):
                return {**current, "builtin": False}
            if revision != (current["revision"] if current else 0) or revision == _MAX_REVISION:
                raise SquadError("team_squads.conflict")
            if current is None:
                count, = database.execute("SELECT count(*) FROM methodology_presets WHERE workspace_id = ?",
                                          (self.workspace_id,)).fetchone()
                if count >= _MAX_PRESETS:
                    raise SquadError("team_squads.limit")
            saved = {**preset, "revision": revision + 1}
            database.execute("""
                INSERT INTO methodology_presets (
                    workspace_id, id, revision, name, summary, proposer_rules, executor_rules, reviewer_rules
                )
                VALUES (
                    :workspace_id, :id, :revision, :name, :summary, :proposer_rules, :executor_rules, :reviewer_rules
                )
                ON CONFLICT(workspace_id, id) DO UPDATE SET revision = excluded.revision, name = excluded.name,
                    summary = excluded.summary, proposer_rules = excluded.proposer_rules,
                    executor_rules = excluded.executor_rules, reviewer_rules = excluded.reviewer_rules
            """, {**saved, "workspace_id": self.workspace_id})
            return {**saved, "builtin": False}

    def delete_preset(self, document):
        if not isinstance(document, dict) or set(document.keys()) != {"id"}:
            raise SquadError("team_squads.preset_invalid")
        try:
            preset_id = uuid_text(document["id"])
        except LibraryError:
            raise SquadError("team_squads.preset_invalid") from None
        with self._database(write=True) as database:
            database.execute(
                "DELETE FROM methodology_presets WHERE workspace_id = ? AND id = ?",
                (self.workspace_id, preset_id),
            )
            database.execute(
                "UPDATE team_squads SET methodology_preset_id = NULL WHERE workspace_id = ? AND methodology_preset_id = ?",
                (self.workspace_id, preset_id),
            )
        return {"deleted": preset_id}

    def _selected(self, store, squad_id):
        if str(store.workspace_id) != self.workspace_id:
            raise SquadError("team_squads.not_found")
        with self._database() as database:
            squad = self._get(database, str(squad_id))
        if squad is None:
            raise SquadError("team_squads.not_found")
        return squad

    def role_instructions(self, store, squad_id, role, base_instructions):
        squad = self._selected(store, squad_id)
        return compose_role_instructions(squad, role, base_instructions, self.list_presets())

    def preview(self, store, squad_id, offer_id, profiles, registry, current_observations):
        squad = self._selected(store, squad_id)
        offer = workbench_research_issues.read_offer(store, offer_id, current_observations)
        require_template_capabilities(offer)
        return _resolve(self.workspace_id, squad, offer, profiles.list(), registry.list(), self.list_presets())

    def resolve_offer(self, store, squad_id, offer, profiles, registry):
        return _resolve(self.workspace_id, self._selected(store, squad_id), offer, profiles.list(), registry.list(),
                        self.list_presets())
