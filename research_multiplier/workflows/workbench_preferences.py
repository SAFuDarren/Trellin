"""Per-researcher working preferences remembered across conversations (#115)."""

from contextlib import contextmanager
from datetime import datetime, timezone
import re
import sqlite3
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError

MAX_REQUEST_BYTES = 64_000
_MAX_PREFERENCES = 200
_MAX_REVISION = 2**53 - 1
_SCOPES = {"global", "project"}
_KINDS = {"explicit", "inferred"}
_CATEGORIES = {"questioning", "evidence", "workflow", "communication", "general"}
_SOURCE_TYPES = {"manual", "conversation"}
_PRECEDENCE_RULE = (
    "A new instruction for the current task takes precedence over remembered working preferences. "
    "Project-scoped preferences take precedence over global preferences. "
    "When asked why a preference was applied, cite its title, kind (explicit or inferred), scope, and source."
)

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS working_preferences (
        id TEXT PRIMARY KEY,
        revision INTEGER NOT NULL CHECK (revision > 0),
        scope TEXT NOT NULL CHECK (scope IN ('global', 'project')),
        workspace_id TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('explicit', 'inferred')),
        category TEXT NOT NULL CHECK (category IN ('questioning', 'evidence', 'workflow', 'communication', 'general')),
        title TEXT NOT NULL,
        instruction TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
        source_type TEXT NOT NULL CHECK (source_type IN ('manual', 'conversation')),
        source_thread_id TEXT,
        source_thread_title TEXT,
        source_excerpt TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK ((scope = 'global' AND workspace_id IS NULL) OR (scope = 'project' AND workspace_id IS NOT NULL))
    );
    CREATE INDEX IF NOT EXISTS working_preferences_scope_idx
        ON working_preferences (scope, workspace_id, updated_at DESC);
    CREATE TABLE IF NOT EXISTS preference_learning_settings (
        workspace_id TEXT PRIMARY KEY,
        learning_enabled INTEGER NOT NULL DEFAULT 1 CHECK (learning_enabled IN (0, 1)),
        updated_at TEXT NOT NULL
    );
"""

_PREF_CUES = (
    re.compile(r"\b(?:please\s+)?always\s+([^.!?\n]{8,220})", re.IGNORECASE),
    re.compile(r"\b(?:i\s+)?prefer\s+(?:that\s+you\s+|to\s+)?([^.!?\n]{8,220})", re.IGNORECASE),
    re.compile(r"\b(?:please\s+)?never\s+([^.!?\n]{8,220})", re.IGNORECASE),
    re.compile(r"(?:请总是|以后都|默认|优先)([^。！？\n]{4,140})"),
)


class PreferenceError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "working-preferences.sqlite3"


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuid_str(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError
    return value


def _text(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    value.encode("utf-8")
    allowed = "\t\r\n" if multiline else ""
    if any((ord(ch) < 32 or 127 <= ord(ch) < 160) and ch not in allowed for ch in value):
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _normalize_key(text):
    return re.sub(r"\s+", " ", text.strip().lower())


def _infer_category(text):
    lowered = text.lower()
    if any(
        word in lowered
        for word in ("evidence", "citation", "proof", "verify", "receipt", "source", "证据", "引文", "证明")
    ):
        return "evidence"
    if any(
        word in lowered for word in ("question", "assumption", "counterexample", "hypothesis", "假设", "反例", "问题")
    ):
        return "questioning"
    if any(word in lowered for word in ("step", "checklist", "workflow", "plan", "batch", "步骤", "流程", "计划")):
        return "workflow"
    if any(
        word in lowered
        for word in (
            "concise",
            "brief",
            "bullet",
            "table",
            "tone",
            "chinese",
            "english",
            "简洁",
            "结论",
            "中文",
            "英文",
        )
    ):
        return "communication"
    return "general"


def _row_to_dict(row):
    return {
        "id": row[0],
        "revision": row[1],
        "scope": row[2],
        "workspace_id": row[3],
        "kind": row[4],
        "category": row[5],
        "title": row[6],
        "instruction": row[7],
        "enabled": bool(row[8]),
        "source_type": row[9],
        "source_thread_id": row[10],
        "source_thread_title": row[11],
        "source_excerpt": row[12],
        "created_at": row[13],
        "updated_at": row[14],
    }


def _context_summary(pref):
    return {
        "id": pref["id"],
        "title": pref["title"],
        "instruction": pref["instruction"],
        "kind": pref["kind"],
        "scope": pref["scope"],
        "category": pref["category"],
        "source_type": pref["source_type"],
        "source_thread_id": pref["source_thread_id"],
        "source_thread_title": pref["source_thread_title"],
        "source_excerpt": pref["source_excerpt"],
        "updated_at": pref["updated_at"],
    }


def precedence_rule():
    return _PRECEDENCE_RULE


class WorkingPreferences:
    """Private per-researcher store for global and project-scoped working preferences."""

    def __init__(self, workspace, *, settings_file=None):
        self._workspace = workspace
        self._settings_file = settings_file

    def _workspace_id(self):
        try:
            identifier = paths.workspace_id(self._workspace)
            if identifier is None:
                raise ValueError
            return _uuid_str(str(identifier))
        except (LibraryError, OSError, TypeError, ValueError):
            raise PreferenceError("working_preferences.unavailable") from None

    @contextmanager
    def _database(self):
        file = _settings_file() if self._settings_file is None else self._settings_file
        try:
            with private_database(file, write=False) as database:
                yield database
        except (LibraryError, OSError, PermissionError, sqlite3.Error):
            raise PreferenceError("working_preferences.unavailable") from None

    @contextmanager
    def _write_database(self):
        file = _settings_file() if self._settings_file is None else self._settings_file
        try:
            with private_database(file, write=True) as database:
                if database is None:
                    raise PreferenceError("working_preferences.unavailable")
                database.executescript(_SCHEMA)
                yield database
        except (LibraryError, OSError, PermissionError, sqlite3.Error):
            raise PreferenceError("working_preferences.unavailable") from None

    def _read_learning_enabled(self, database, workspace_id):
        if database is None or not has_table(database, "preference_learning_settings"):
            return True
        row = database.execute(
            "SELECT learning_enabled FROM preference_learning_settings WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        return True if row is None else bool(row[0])

    def learning_enabled(self):
        workspace_id = self._workspace_id()
        with self._database() as database:
            return self._read_learning_enabled(database, workspace_id)

    def set_learning_enabled(self, document):
        if not isinstance(document, dict) or set(document) != {"learning_enabled"}:
            raise PreferenceError("working_preferences.invalid")
        flag = document["learning_enabled"]
        if type(flag) is not bool:
            raise PreferenceError("working_preferences.invalid")
        workspace_id = self._workspace_id()
        now = _now_iso()
        with self._write_database() as database:
            database.execute(
                """
                INSERT INTO preference_learning_settings (workspace_id, learning_enabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(workspace_id) DO UPDATE SET
                    learning_enabled = excluded.learning_enabled,
                    updated_at = excluded.updated_at
                """,
                (workspace_id, int(flag), now),
            )
        return {"workspace_id": workspace_id, "learning_enabled": flag, "updated_at": now}

    def list(self, *, include_disabled=True):
        workspace_id = self._workspace_id()
        with self._database() as database:
            learning = self._read_learning_enabled(database, workspace_id)
            if database is None or not has_table(database, "working_preferences"):
                return {"workspace_id": workspace_id, "learning_enabled": learning, "preferences": []}
            where = "WHERE (scope = 'global' OR (scope = 'project' AND workspace_id = ?))"
            params = [workspace_id]
            if not include_disabled:
                where += " AND enabled = 1"
            rows = database.execute(
                f"""
                SELECT id, revision, scope, workspace_id, kind, category, title, instruction,
                       enabled, source_type, source_thread_id, source_thread_title,
                       source_excerpt, created_at, updated_at
                FROM working_preferences
                {where}
                ORDER BY
                    CASE WHEN scope = 'project' THEN 0 ELSE 1 END,
                    CASE WHEN kind = 'explicit' THEN 0 ELSE 1 END,
                    updated_at DESC,
                    id ASC
                """,
                params,
            ).fetchall()
        return {
            "workspace_id": workspace_id,
            "learning_enabled": learning,
            "preferences": [_row_to_dict(row) for row in rows],
        }

    def for_context(self, selected_ids=None):
        """Return enabled preferences applicable to this workspace, honoring explicit selection."""
        active = self.list(include_disabled=False)["preferences"]
        if selected_ids is not None:
            if not isinstance(selected_ids, list) or len(selected_ids) > 50:
                raise PreferenceError("working_preferences.invalid")
            wanted = []
            seen = set()
            for raw in selected_ids:
                try:
                    uid = _uuid_str(raw)
                except ValueError:
                    raise PreferenceError("working_preferences.invalid") from None
                if uid not in seen:
                    seen.add(uid)
                    wanted.append(uid)
            by_id = {item["id"]: item for item in active}
            # Strictly only return preferences visible to THIS workspace (never foreign projects).
            return [_context_summary(by_id[uid]) for uid in wanted if uid in by_id]
        return [_context_summary(item) for item in active[:20]]

    def save(self, document):
        workspace_id = self._workspace_id()
        allowed = {
            "id",
            "revision",
            "scope",
            "kind",
            "category",
            "title",
            "instruction",
            "enabled",
            "source_type",
            "source_thread_id",
            "source_thread_title",
            "source_excerpt",
            "promote",
        }
        if not isinstance(document, dict) or not {"title", "instruction", "scope"} <= document.keys() <= allowed:
            raise PreferenceError("working_preferences.invalid")
        try:
            pref_id = _uuid_str(document["id"]) if document.get("id") is not None else str(uuid4())
            revision = document.get("revision", 0)
            if type(revision) is not int or not 0 <= revision <= _MAX_REVISION:
                raise ValueError
            scope = document["scope"]
            if scope not in _SCOPES:
                raise ValueError
            title = _text(document["title"], 120, required=True)
            instruction = _text(document["instruction"], 1000, required=True, multiline=True)
            category = document.get("category") or _infer_category(f"{title} {instruction}")
            if category not in _CATEGORIES:
                raise ValueError
            enabled = document.get("enabled", True)
            if type(enabled) is not bool:
                raise ValueError
            promote = document.get("promote", False)
            if type(promote) is not bool:
                raise ValueError
            kind = document.get("kind", "explicit")
            if kind not in _KINDS:
                raise ValueError
            source_type = document.get("source_type", "manual")
            if source_type not in _SOURCE_TYPES:
                raise ValueError
            source_thread_id = (
                _uuid_str(document["source_thread_id"]) if document.get("source_thread_id") is not None else None
            )
            source_thread_title = (
                _text(document["source_thread_title"], 200) if document.get("source_thread_title") is not None else None
            )
            source_excerpt = (
                _text(document["source_excerpt"], 500, multiline=True)
                if document.get("source_excerpt") is not None
                else None
            )
        except ValueError:
            raise PreferenceError("working_preferences.invalid") from None

        bound_workspace = workspace_id if scope == "project" else None
        now = _now_iso()
        with self._write_database() as database:
            existing = database.execute(
                """
                SELECT id, revision, scope, workspace_id, kind, category, title, instruction,
                       enabled, source_type, source_thread_id, source_thread_title,
                       source_excerpt, created_at, updated_at
                FROM working_preferences WHERE id = ?
                """,
                (pref_id,),
            ).fetchone()
            if existing is None:
                if revision != 0:
                    raise PreferenceError("working_preferences.conflict")
                count = database.execute("SELECT COUNT(*) FROM working_preferences").fetchone()[0]
                if count >= _MAX_PREFERENCES:
                    raise PreferenceError("working_preferences.limit")
                new_revision = 1
                created_at = now
                database.execute(
                    """
                    INSERT INTO working_preferences (
                        id, revision, scope, workspace_id, kind, category, title, instruction,
                        enabled, source_type, source_thread_id, source_thread_title,
                        source_excerpt, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pref_id,
                        new_revision,
                        scope,
                        bound_workspace,
                        kind,
                        category,
                        title,
                        instruction,
                        int(enabled),
                        source_type,
                        source_thread_id,
                        source_thread_title,
                        source_excerpt,
                        created_at,
                        now,
                    ),
                )
            else:
                # Reject editing a preference that belongs to a different project.
                if existing[2] == "project" and existing[3] != workspace_id:
                    raise PreferenceError("working_preferences.not_found")
                if revision != existing[1]:
                    raise PreferenceError("working_preferences.conflict")
                new_revision = existing[1] + 1
                if new_revision > _MAX_REVISION:
                    raise PreferenceError("working_preferences.conflict")
                resolved_kind = "explicit" if promote else (document["kind"] if "kind" in document else existing[4])
                resolved_source_type = existing[9] if "source_type" not in document else source_type
                resolved_thread_id = existing[10] if "source_thread_id" not in document else source_thread_id
                resolved_thread_title = existing[11] if "source_thread_title" not in document else source_thread_title
                resolved_excerpt = existing[12] if "source_excerpt" not in document else source_excerpt
                database.execute(
                    """
                    UPDATE working_preferences
                    SET revision = ?, scope = ?, workspace_id = ?, kind = ?, category = ?,
                        title = ?, instruction = ?, enabled = ?, source_type = ?,
                        source_thread_id = ?, source_thread_title = ?, source_excerpt = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_revision,
                        scope,
                        bound_workspace,
                        resolved_kind,
                        category,
                        title,
                        instruction,
                        int(enabled),
                        resolved_source_type,
                        resolved_thread_id,
                        resolved_thread_title,
                        resolved_excerpt,
                        now,
                        pref_id,
                    ),
                )
            saved = database.execute(
                """
                SELECT id, revision, scope, workspace_id, kind, category, title, instruction,
                       enabled, source_type, source_thread_id, source_thread_title,
                       source_excerpt, created_at, updated_at
                FROM working_preferences WHERE id = ?
                """,
                (pref_id,),
            ).fetchone()
        return {"preference": _row_to_dict(saved)}

    def set_enabled(self, document):
        if not isinstance(document, dict) or set(document) != {"id", "enabled"}:
            raise PreferenceError("working_preferences.invalid")
        if type(document["enabled"]) is not bool:
            raise PreferenceError("working_preferences.invalid")
        try:
            pref_id = _uuid_str(document["id"])
        except ValueError:
            raise PreferenceError("working_preferences.invalid") from None
        workspace_id = self._workspace_id()
        now = _now_iso()
        with self._write_database() as database:
            row = database.execute(
                "SELECT revision, scope, workspace_id FROM working_preferences WHERE id = ?",
                (pref_id,),
            ).fetchone()
            if row is None or (row[1] == "project" and row[2] != workspace_id):
                raise PreferenceError("working_preferences.not_found")
            new_revision = row[0] + 1
            database.execute(
                "UPDATE working_preferences SET enabled = ?, revision = ?, updated_at = ? WHERE id = ?",
                (int(document["enabled"]), new_revision, now, pref_id),
            )
            saved = database.execute(
                """
                SELECT id, revision, scope, workspace_id, kind, category, title, instruction,
                       enabled, source_type, source_thread_id, source_thread_title,
                       source_excerpt, created_at, updated_at
                FROM working_preferences WHERE id = ?
                """,
                (pref_id,),
            ).fetchone()
        return {"preference": _row_to_dict(saved)}

    def delete(self, document):
        if not isinstance(document, dict) or set(document) != {"id"}:
            raise PreferenceError("working_preferences.invalid")
        try:
            pref_id = _uuid_str(document["id"])
        except ValueError:
            raise PreferenceError("working_preferences.invalid") from None
        workspace_id = self._workspace_id()
        with self._write_database() as database:
            row = database.execute(
                "SELECT scope, workspace_id FROM working_preferences WHERE id = ?",
                (pref_id,),
            ).fetchone()
            if row is None or (row[0] == "project" and row[1] != workspace_id):
                raise PreferenceError("working_preferences.not_found")
            database.execute("DELETE FROM working_preferences WHERE id = ?", (pref_id,))
        return {"deleted": True, "id": pref_id}

    def learn_from_turns(self, turns, *, thread_id, thread_title=None):
        """Extract recurring or cue-marked working patterns from allowed conversations."""
        workspace_id = self._workspace_id()
        if not self.learning_enabled():
            return []
        try:
            tid = _uuid_str(str(thread_id))
        except ValueError:
            return []
        clean_title = _text(thread_title or "", 200) if thread_title else None

        candidates = []
        seen_keys = set()
        for raw_turn in turns:
            text = raw_turn.get("text") if isinstance(raw_turn, dict) else raw_turn
            if not isinstance(text, str) or not text.strip():
                continue
            for pattern in _PREF_CUES:
                for match in pattern.finditer(text):
                    snippet = match.group(0).strip()
                    body = match.group(1).strip(" ,;:.。；，")
                    if len(body) < 6:
                        continue
                    key = _normalize_key(body)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    title = body[:80].rstrip()
                    candidates.append((title, snippet[:300], _infer_category(snippet), snippet[:240]))

        if not candidates:
            return []

        created = []
        now = _now_iso()
        with self._write_database() as database:
            existing_rows = database.execute(
                """
                SELECT title, instruction FROM working_preferences
                WHERE scope = 'global' OR (scope = 'project' AND workspace_id = ?)
                """,
                (workspace_id,),
            ).fetchall()
            existing_keys = {_normalize_key(value) for row in existing_rows for value in row if isinstance(value, str)}
            count = database.execute("SELECT COUNT(*) FROM working_preferences").fetchone()[0]
            for title, instruction, category, excerpt in candidates:
                if count >= _MAX_PREFERENCES:
                    break
                if _normalize_key(title) in existing_keys or _normalize_key(instruction) in existing_keys:
                    continue
                pref_id = str(uuid4())
                database.execute(
                    """
                    INSERT INTO working_preferences (
                        id, revision, scope, workspace_id, kind, category, title, instruction,
                        enabled, source_type, source_thread_id, source_thread_title,
                        source_excerpt, created_at, updated_at
                    ) VALUES (?, 1, 'project', ?, 'inferred', ?, ?, ?, 1, 'conversation', ?, ?, ?, ?, ?)
                    """,
                    (
                        pref_id,
                        workspace_id,
                        category,
                        title,
                        instruction,
                        tid,
                        clean_title,
                        excerpt,
                        now,
                        now,
                    ),
                )
                existing_keys.add(_normalize_key(title))
                existing_keys.add(_normalize_key(instruction))
                count += 1
                row = database.execute(
                    """
                    SELECT id, revision, scope, workspace_id, kind, category, title, instruction,
                           enabled, source_type, source_thread_id, source_thread_title,
                           source_excerpt, created_at, updated_at
                    FROM working_preferences WHERE id = ?
                    """,
                    (pref_id,),
                ).fetchone()
                created.append(_row_to_dict(row))
        return created

    def extract_from_store(self, store):
        """Scan recent visible conversations in the current workspace for recurring patterns."""
        if not self.learning_enabled():
            return {"learned": [], "learning_enabled": False}
        (installed,) = store.query(
            "human",
            """
            SELECT to_regclass('rm.visible_conversation_threads') IS NOT NULL AS installed
        """,
        )
        if not installed["installed"]:
            return {"learned": [], "learning_enabled": True}
        rows = store.query(
            "human",
            """
            SELECT t.id AS thread_id, t.title AS thread_title, turn.text
            FROM rm.visible_conversation_turns turn
            JOIN rm.visible_conversation_threads t ON t.id = turn.thread_id
            ORDER BY turn.accepted_at DESC
            LIMIT 100
        """,
        )
        grouped = {}
        for row in rows:
            tid = str(row["thread_id"])
            grouped.setdefault(tid, {"title": row["thread_title"], "turns": []})["turns"].append(row["text"])
        learned = []
        for tid, data in grouped.items():
            learned.extend(self.learn_from_turns(data["turns"], thread_id=tid, thread_title=data["title"]))
        return {"learned": learned, "learning_enabled": True}
