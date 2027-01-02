"""Local Team profiles reference model connections without granting dispatch."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID

from research_multiplier.models.connections import ConnectionError
from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError


MAX_REQUEST_BYTES = 120_000
_MAX_PROFILES = 100
_MAX_REVISION = 2**53 - 1
_AVATARS = {"initials", "book", "compass", "spark"}
_FIELDS = {"id", "revision", "connection_id", "name", "description", "avatar", "instructions", "starters"}
_OPTIONAL_FIELDS = {"capabilities", "tools", "skills"}
_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*")
_TOOL_ID = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*")
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_agents (
        workspace_id TEXT NOT NULL,
        id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        profile TEXT NOT NULL,
        PRIMARY KEY (workspace_id, id)
    )
"""
_CONVERSATION_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_conversation_bindings (
        workspace_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        request_fingerprint TEXT NOT NULL,
        PRIMARY KEY (workspace_id, user_id, request_id),
        UNIQUE (workspace_id, user_id, thread_id)
    )
"""
_HISTORY_SCHEMA = """
    CREATE TABLE IF NOT EXISTS team_agent_instruction_history (
        workspace_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        instructions TEXT NOT NULL,
        saved_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, agent_id, revision)
    )
"""


class AgentProfileError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "team-agents.sqlite3"


def _id(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError
    return value


def _text(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    # JSON escape sequences can decode to invalid Unicode or control characters.
    value.encode("utf-8")
    allowed = "\t\r\n" if multiline else ""
    if any((ord(char) < 32 or 127 <= ord(char) < 160) and char not in allowed for char in value):
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _id_list(value, pattern):
    if (not isinstance(value, list) or len(value) > 16
            or any(not isinstance(item, str) or len(item) > 64 or not pattern.fullmatch(item) for item in value)
            or len(set(value)) != len(value)):
        raise ValueError
    return sorted(value)


def _validated(document):
    try:
        if not isinstance(document, dict) or not _FIELDS <= document.keys() <= _FIELDS | _OPTIONAL_FIELDS:
            raise ValueError
        revision, avatar, starters = document["revision"], document["avatar"], document["starters"]
        if (type(revision) is not int or not 0 <= revision <= _MAX_REVISION
                or not isinstance(avatar, str) or avatar not in _AVATARS
                or not isinstance(starters, list) or len(starters) > 3):
            raise ValueError
        profile = {
            "connection_id": _id(document["connection_id"]),
            "name": _text(document["name"], 80, required=True),
            "description": _text(document["description"], 400, multiline=True),
            "avatar": avatar,
            "instructions": _text(document["instructions"], 8000, multiline=True),
            "starters": [_text(starter, 240, required=True) for starter in starters],
        }
        if "capabilities" in document:
            profile["capabilities"] = _id_list(document["capabilities"], _CAPABILITY_ID)
        if "tools" in document:
            profile["tools"] = _id_list(document["tools"], _TOOL_ID)
        if "skills" in document:
            profile["skills"] = _id_list(document["skills"], _CAPABILITY_ID)
        return _id(document["id"]), revision, profile
    except ValueError:
        raise AgentProfileError("team_agents.invalid") from None


def _available(registry, connection_id):
    try:
        return any(connection["id"] == connection_id and connection["fingerprint"]
                   and connection["status"] in {"connected", "untested"} for connection in registry.list())
    except ConnectionError:
        raise AgentProfileError("team_agents.connection_unavailable") from None


def _dispatchable_connection(registry, connection_id):
    try:
        for connection in registry.list():
            if (
                connection.get("id") == connection_id
                and connection.get("fingerprint")
                and connection.get("status") in {"connected", "untested"}
            ):
                return connection
    except ConnectionError:
        raise AgentProfileError("team_agents.connection_unavailable") from None
    raise AgentProfileError("team_agents.connection_unavailable")


def _connection_external(connection):
    locality = str(connection.get("locality") or "").lower()
    if locality == "local":
        return False
    provider = str(connection.get("provider") or "").lower()
    return provider not in {"local", "ollama", "lmstudio"}


def _draft_payload(goal, constraints, locale):
    lines = [f"Goal: {goal}"]
    if constraints:
        lines.append(f"Constraints: {constraints}")
    lines.append(f"Locale: {locale}")
    preview = "\n".join(lines)
    digest = hashlib.sha256(preview.encode("utf-8")).hexdigest()
    return preview, digest


def _draft_fields_from_goal(goal, constraints, locale, installed_skills):
    lower = f"{goal} {constraints}".lower()
    is_zh = locale == "zh-CN"
    if any(k in lower for k in ("review", "audit", "critique", "referee", "审阅", "审查", "复核")):
        avatar = "compass"
        default_name = "独立审阅专家" if is_zh else "Independent Method Reviewer"
        recommended = [
            ("evidence-review", "Evidence review", "built_in", "Inspect claim-to-evidence alignment."),
            ("proof-scope", "Proof scope check", "built_in", "Verify assumptions and scope boundaries."),
        ]
    elif any(k in lower for k in ("lean", "proof", "theorem", "lemma", "证明", "引理", "定理")):
        avatar = "spark"
        default_name = "形式化证明助手" if is_zh else "Formal Proof Drafter"
        recommended = [
            ("lean-core", "Lean verification", "built_in", "Check formal statements and proof steps."),
            ("lean-search", "Lean library search", "optional", "Search existing theorems before proving."),
        ]
    elif any(k in lower for k in ("literature", "paper", "citation", "survey", "文献", "论文", "综述")):
        avatar = "book"
        default_name = "文献与证据整理助手" if is_zh else "Literature & Evidence Scout"
        recommended = [
            ("literature-search", "Literature search", "built_in", "Locate primary papers and verify citations."),
            ("formalpedia", "Formalpedia", "optional", "Cross-check formalized mathematical references."),
        ]
    else:
        avatar = "initials"
        default_name = "研究规划协作者" if is_zh else "Research Coordinator"
        recommended = [
            ("project-map", "Project map", "built_in", "Link claims, notes, and open questions."),
            ("research-plans", "Research plans", "built_in", "Break goals into verifiable milestones."),
        ]

    installed_by_slug = {str(item.get("slug", "")): item for item in installed_skills}
    suggested_skills = []
    seen_slugs = set()
    for slug, title, avail, desc in recommended:
        seen_slugs.add(slug)
        if slug in installed_by_slug:
            item = installed_by_slug[slug]
            suggested_skills.append(
                {
                    "id": slug,
                    "name": str(item.get("name") or title),
                    "availability": "installed",
                    "description": str(item.get("description") or desc),
                }
            )
        else:
            suggested_skills.append(
                {"id": slug, "name": title, "availability": avail, "description": desc}
            )
    for item in installed_skills:
        slug = str(item.get("slug", ""))
        if not slug or slug in seen_slugs:
            continue
        haystack = f"{item.get('name', '')} {item.get('description', '')}".lower()
        if any(tok in haystack for tok in re.findall(r"[a-z0-9]{4,}", lower)):
            seen_slugs.add(slug)
            suggested_skills.append(
                {
                    "id": slug,
                    "name": str(item.get("name") or slug),
                    "availability": "installed",
                    "description": str(item.get("description") or ""),
                }
            )

    short_goal = goal[:120].rstrip(".")
    if is_zh:
        description = f"围绕「{short_goal}」提供受约束的研究协助。"[:400]
        constraint_line = f"\n必须遵守以下约束：{constraints}" if constraints else ""
        instructions = (
            f"核心目标：{goal}{constraint_line}\n"
            "工作原则：先核对现有记录与前置假设，结论先行并标注证据边界；未经研究者明确确认不发起外部派工。"
        )[:8000]
        starters = [
            f"梳理「{short_goal[:60]}」当前最关键的前提与缺口",
            "基于当前项目记录给出第一步可验证的行动方案",
        ]
    else:
        description = f"Focused research teammate for: {short_goal}."[:400]
        constraint_line = f"\nHonor these constraints: {constraints}" if constraints else ""
        instructions = (
            f"Primary goal: {goal}{constraint_line}\n"
            "Operating rules: verify assumptions against existing project records, lead with concrete findings, "
            "cite exact evidence limits, and never dispatch external work without explicit researcher approval."
        )[:8000]
        starters = [
            f"Summarize the key assumptions and gaps for: {short_goal[:60]}",
            "Propose the first verifiable step grounded in current workspace records",
        ]

    return {
        "name": default_name[:80],
        "description": description,
        "avatar": avatar,
        "instructions": instructions,
        "starters": [s[:240] for s in starters],
        "suggested_skills": suggested_skills,
    }


class AgentProfiles:
    """Store one workspace's configuration in this device's private settings."""

    def __init__(self, workspace, *, settings_file=None):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self._workspace_id = str(identifier) if identifier is not None else None
        self._file = Path(settings_file) if settings_file is not None else None

    @contextmanager
    def _database(self, *, write=False):
        if self._workspace_id is None:
            raise AgentProfileError("team_agents.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=write) as database:
                if write:
                    if database is None:
                        raise AgentProfileError("team_agents.unavailable")
                    database.execute(_SCHEMA)
                    database.execute(_HISTORY_SCHEMA)
                yield database
        except (OSError, sqlite3.Error, json.JSONDecodeError, LibraryError):
            raise AgentProfileError("team_agents.unavailable") from None

    def list(self):
        with self._database() as database:
            if database is None or not has_table(database, "team_agents"):
                return []
            rows = database.execute("SELECT id, revision, profile FROM team_agents WHERE workspace_id = ?",
                                    (self._workspace_id,))
            profiles = [{**json.loads(profile), "id": identifier, "revision": revision}
                        for identifier, revision, profile in rows]
        return sorted(profiles, key=lambda profile: (profile["name"].casefold(), profile["id"]))

    def get(self, agent_id):
        try:
            target = _id(agent_id)
        except ValueError:
            raise AgentProfileError("team_agents.invalid") from None
        with self._database() as database:
            if database is None or not has_table(database, "team_agents"):
                return None
            row = database.execute(
                "SELECT id, revision, profile FROM team_agents WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, target),
            ).fetchone()
            if row is None:
                return None
            identifier, revision, profile = row
            return {**json.loads(profile), "id": identifier, "revision": revision}

    def instruction_history(self, agent_id):
        try:
            target = _id(agent_id)
        except ValueError:
            raise AgentProfileError("team_agents.invalid") from None
        with self._database() as database:
            if database is None or not has_table(database, "team_agents"):
                raise AgentProfileError("team_agents.not_found")
            current = database.execute(
                "SELECT revision, profile FROM team_agents WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, target),
            ).fetchone()
            if current is None:
                raise AgentProfileError("team_agents.not_found")
            versions = []
            if has_table(database, "team_agent_instruction_history"):
                rows = database.execute(
                    """
                    SELECT revision, instructions, saved_at
                    FROM team_agent_instruction_history
                    WHERE workspace_id = ? AND agent_id = ?
                    ORDER BY revision DESC
                    LIMIT 50
                    """,
                    (self._workspace_id, target),
                ).fetchall()
                versions = [
                    {"revision": rev, "instructions": text, "saved_at": saved_at}
                    for rev, text, saved_at in rows
                ]
            if not versions:
                cur_profile = json.loads(current[1])
                versions = [
                    {
                        "revision": current[0],
                        "instructions": cur_profile.get("instructions", ""),
                        "saved_at": "",
                    }
                ]
        return {"agent_id": target, "versions": versions}

    def conversation_bindings(self, user_id, thread_id=None):
        with self._database() as database:
            if database is None or not has_table(database, "team_conversation_bindings"):
                return {}
            target = str(thread_id) if thread_id is not None else None
            return dict(database.execute("""
                SELECT thread_id, agent_id FROM team_conversation_bindings
                WHERE workspace_id = ? AND user_id = ? AND agent_id != '' AND (? IS NULL OR thread_id = ?)
            """, (self._workspace_id, user_id, target, target)))

    def conversation_recipient(self, user_id, thread_id):
        with self._database() as database:
            if database is None or not has_table(database, "team_conversation_bindings"):
                return None
            row = database.execute("""
                SELECT binding.agent_id, agent.revision, agent.profile
                FROM team_conversation_bindings AS binding
                LEFT JOIN team_agents AS agent
                    ON agent.workspace_id = binding.workspace_id AND agent.id = binding.agent_id
                WHERE binding.workspace_id = ? AND binding.user_id = ?
                    AND binding.thread_id = ? AND binding.agent_id != ''
            """, (self._workspace_id, user_id, str(thread_id))).fetchone()
            if row is None:
                return None
            agent_id, revision, profile = row
            if profile is None:
                raise AgentProfileError("team_agents.unavailable")
            return {"id": agent_id, "revision": revision, "connection_id": json.loads(profile)["connection_id"]}

    def bind_conversation(self, user_id, request_id, agent_id, request_fingerprint, create_thread):
        """Commit the binding before the caller can publish the new conversation."""
        with self._database(write=True) as database:
            if database is None:
                raise AgentProfileError("team_agents.unavailable")
            database.execute(_CONVERSATION_SCHEMA)
            key = self._workspace_id, user_id, request_id
            existing = database.execute("""
                SELECT thread_id, request_fingerprint FROM team_conversation_bindings
                WHERE workspace_id = ? AND user_id = ? AND request_id = ?
            """, key).fetchone()
            if existing is not None:
                thread_id, original_fingerprint = existing
                if original_fingerprint != request_fingerprint:
                    raise AgentProfileError("team_agents.conflict")
                return thread_id
            if agent_id is not None and database.execute(
                "SELECT 1 FROM team_agents WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, agent_id),
            ).fetchone() is None:
                raise AgentProfileError("team_agents.unavailable")
            thread_id = str(create_thread())
            database.execute("""
                INSERT INTO team_conversation_bindings
                    (workspace_id, user_id, request_id, thread_id, agent_id, request_fingerprint)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (*key, thread_id, agent_id or "", request_fingerprint))
            return thread_id

    def save(self, document, registry):
        identifier, revision, profile = _validated(document)
        serialized = json.dumps(profile, ensure_ascii=False, sort_keys=True)
        key = self._workspace_id, identifier
        with self._database(write=True) as database:
            if database is None:
                raise AgentProfileError("team_agents.unavailable")
            current = database.execute("SELECT revision, profile FROM team_agents WHERE workspace_id = ? AND id = ?",
                                       key).fetchone()
            if current is not None and current[1] == serialized and revision in {current[0], current[0] - 1}:
                return {**profile, "id": identifier, "revision": current[0]}
            if revision == _MAX_REVISION or revision != (current[0] if current else 0):
                raise AgentProfileError("team_agents.conflict")
            if not _available(registry, profile["connection_id"]):
                raise AgentProfileError("team_agents.connection_unavailable")
            if current is None:
                count, = database.execute("SELECT count(*) FROM team_agents WHERE workspace_id = ?",
                                          (self._workspace_id,)).fetchone()
                if count >= _MAX_PROFILES:
                    raise AgentProfileError("team_agents.limit")
            next_revision = revision + 1
            previous_instructions = json.loads(current[1]).get("instructions") if current is not None else None
            database.execute("""
                INSERT INTO team_agents (workspace_id, id, revision, profile) VALUES (?, ?, ?, ?)
                ON CONFLICT (workspace_id, id) DO UPDATE SET revision = excluded.revision, profile = excluded.profile
            """, (*key, next_revision, serialized))
            if current is None or previous_instructions != profile["instructions"]:
                saved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                database.execute(
                    """
                    INSERT OR REPLACE INTO team_agent_instruction_history
                        (workspace_id, agent_id, revision, instructions, saved_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (*key, next_revision, profile["instructions"], saved_at),
                )
        return {**profile, "id": identifier, "revision": next_revision}

    def draft_preview(self, document, registry):
        allowed = {"goal", "constraints", "connection_id", "locale"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise AgentProfileError("team_agents.invalid")
        try:
            goal = _text(document.get("goal"), 800, required=True, multiline=True)
            constraints = (
                _text(document["constraints"], 800, multiline=True)
                if document.get("constraints") is not None
                else ""
            )
            connection_id = _id(document.get("connection_id"))
            locale = document.get("locale", "en")
            if locale not in {"en", "zh-CN"}:
                raise ValueError
        except ValueError:
            raise AgentProfileError("team_agents.invalid") from None

        conn = _dispatchable_connection(registry, connection_id)
        external = _connection_external(conn)
        provider = str(conn.get("provider") or "model")
        model = str(conn.get("model") or conn.get("name") or provider)
        payload_preview, payload_sha256 = _draft_payload(goal, constraints, locale)
        return {
            "preview": {
                "connection_id": connection_id,
                "recipient": f"{provider} · {model}",
                "external": external,
                "requires_approval": external,
                "payload_sha256": payload_sha256,
                "payload_preview": payload_preview,
            }
        }

    def draft_profile(self, document, registry, *, skills_library=None):
        allowed = {"goal", "constraints", "connection_id", "locale", "payload_sha256", "approved"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise AgentProfileError("team_agents.invalid")
        try:
            goal = _text(document.get("goal"), 800, required=True, multiline=True)
            constraints = (
                _text(document["constraints"], 800, multiline=True)
                if document.get("constraints") is not None
                else ""
            )
            connection_id = _id(document.get("connection_id"))
            locale = document.get("locale", "en")
            if locale not in {"en", "zh-CN"}:
                raise ValueError
            payload_sha256 = _text(document.get("payload_sha256"), 64, required=True)
            approved = document.get("approved", False)
            if not isinstance(approved, bool):
                raise ValueError
        except ValueError:
            raise AgentProfileError("team_agents.invalid") from None

        conn = _dispatchable_connection(registry, connection_id)
        external = _connection_external(conn)
        _preview, expected_sha = _draft_payload(goal, constraints, locale)
        if payload_sha256 != expected_sha:
            raise AgentProfileError("team_agents.conflict")
        if external and not approved:
            raise AgentProfileError("team_agents.approval_required")

        installed = []
        if skills_library is not None:
            try:
                installed = skills_library.list().get("skills", [])
            except Exception:
                installed = []

        fields = _draft_fields_from_goal(goal, constraints, locale, installed)
        return {
            "draft": {
                **fields,
                "connection_id": connection_id,
                "external": external,
                "payload_sha256": expected_sha,
            }
        }
