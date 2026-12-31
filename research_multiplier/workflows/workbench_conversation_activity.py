"""Workspace-local live runtime events and sub-agent child activity for direct conversations (#106)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import settings_directory

from .workbench_conversations import ConversationError

MAX_REQUEST_BYTES = 16_384
MAX_EVENTS_PER_THREAD = 30
MAX_CHILD_EVENTS = 20

TURN_STAGES = ("starting", "waiting", "running", "completed", "failed")
CHILD_STATUSES = ("starting", "queued", "running", "waiting", "blocked", "completed", "failed")
ACTIVE_CHILD_STATUSES = frozenset({"starting", "running", "waiting"})

_STORAGE_FILE = "conversation-activity.sqlite3"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _uuid_str(value: Any, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str):
        raise ConversationError("invalid")
    try:
        return str(UUID(value))
    except ValueError:
        raise ConversationError("invalid") from None


def _text(value: Any, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value) > limit:
        raise ConversationError("invalid")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ConversationError("invalid")
    return cleaned


def derive_activity_state(
    child_activities: list[dict[str, Any]],
) -> str | None:
    """Summarize sub-agent child states for a thread when child activity exists."""
    if not child_activities:
        return None
    statuses = {item.get("status") for item in child_activities}
    if statuses & ACTIVE_CHILD_STATUSES:
        return "running"
    if "queued" in statuses:
        return "queued"
    if "blocked" in statuses:
        return "blocked"
    if "failed" in statuses:
        return "failed"
    return "idle"


class ConversationActivity:
    """Durable workspace-local store for live turn runtime events and child sub-agent work."""

    def __init__(self, workspace: str | Path, *, settings_file: str | Path | None = None) -> None:
        self.workspace = Path(workspace)
        try:
            wid = paths.workspace_id(self.workspace)
            self._workspace_id = str(wid) if wid is not None else self.workspace.name
        except (OSError, ValueError):
            self._workspace_id = self.workspace.name
        self.db_path = Path(settings_file) if settings_file is not None else settings_directory() / _STORAGE_FILE

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.db_path.exists()
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        if fresh:
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS turn_events (
                workspace_id TEXT NOT NULL,
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                message TEXT NOT NULL,
                at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_turn_events_thread
                ON turn_events(workspace_id, thread_id, at);

            CREATE TABLE IF NOT EXISTS child_activities (
                workspace_id TEXT NOT NULL,
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                agent_id TEXT,
                agent_name TEXT NOT NULL,
                assigned_work TEXT NOT NULL,
                status TEXT NOT NULL,
                latest_event TEXT NOT NULL,
                events_json TEXT NOT NULL,
                started_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_child_activities_thread
                ON child_activities(workspace_id, thread_id, started_at);
            """
        )
        return conn

    def record_turn_event(
        self,
        thread_id: str | UUID,
        request_id: str | UUID,
        stage: str,
        message: str = "",
    ) -> dict[str, Any]:
        tid = _uuid_str(str(thread_id))
        rid = _uuid_str(str(request_id))
        if tid is None or rid is None or stage not in TURN_STAGES:
            raise ConversationError("invalid")
        msg = _text(message, 400, allow_empty=True)
        event = {
            "id": str(uuid4()),
            "thread_id": tid,
            "request_id": rid,
            "stage": stage,
            "message": msg,
            "at": _now_iso(),
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO turn_events (workspace_id, id, thread_id, request_id, stage, message, at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (self._workspace_id, event["id"], tid, rid, stage, msg, event["at"]),
            )
            conn.execute(
                """
                DELETE FROM turn_events
                WHERE workspace_id = ? AND thread_id = ? AND id NOT IN (
                    SELECT id FROM turn_events
                    WHERE workspace_id = ? AND thread_id = ?
                    ORDER BY rowid DESC LIMIT ?
                )
                """,
                (self._workspace_id, tid, self._workspace_id, tid, MAX_EVENTS_PER_THREAD),
            )
        return event

    def record_child_activity(
        self,
        document: Any,
        *,
        agents: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ConversationError("invalid")
        allowed = {"id", "thread_id", "agent_id", "agent_name", "assigned_work", "status", "event_message"}
        if not {"thread_id", "assigned_work", "status"} <= document.keys() <= allowed:
            raise ConversationError("invalid")

        tid = _uuid_str(document["thread_id"])
        if tid is None:
            raise ConversationError("invalid")
        worker_id = _uuid_str(document.get("id"), allow_none=True) or str(uuid4())
        agent_id = _uuid_str(document.get("agent_id"), allow_none=True)
        assigned_work = _text(document["assigned_work"], 200)
        status = document["status"]
        if not isinstance(status, str) or status not in CHILD_STATUSES:
            raise ConversationError("invalid")
        event_message = _text(document.get("event_message", ""), 400, allow_empty=True)

        resolved_name = ""
        if "agent_name" in document and document["agent_name"] is not None:
            resolved_name = _text(document["agent_name"], 120)
        elif agent_id and agents:
            match = next((item for item in agents if str(item.get("id")) == agent_id), None)
            if match and isinstance(match.get("name"), str):
                resolved_name = match["name"].strip()[:120]
        if not resolved_name:
            resolved_name = "Sub-agent"

        now = _now_iso()
        new_event = {"stage": status, "message": event_message, "at": now}

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM child_activities WHERE workspace_id = ? AND id = ? AND thread_id = ?",
                (self._workspace_id, worker_id, tid),
            ).fetchone()
            if existing is not None:
                try:
                    history = json.loads(existing["events_json"])
                    if not isinstance(history, list):
                        history = []
                except json.JSONDecodeError:
                    history = []
                history.append(new_event)
                history = history[-MAX_CHILD_EVENTS:]
                started_at = str(existing["started_at"])
                conn.execute(
                    """
                    UPDATE child_activities
                    SET agent_id = ?, agent_name = ?, assigned_work = ?, status = ?,
                        latest_event = ?, events_json = ?, updated_at = ?
                    WHERE workspace_id = ? AND id = ? AND thread_id = ?
                    """,
                    (
                        agent_id if agent_id is not None else existing["agent_id"],
                        resolved_name,
                        assigned_work,
                        status,
                        event_message,
                        json.dumps(history, ensure_ascii=False),
                        now,
                        self._workspace_id,
                        worker_id,
                        tid,
                    ),
                )
            else:
                history = [new_event]
                started_at = now
                conn.execute(
                    """
                    INSERT INTO child_activities (
                        workspace_id, id, thread_id, agent_id, agent_name, assigned_work,
                        status, latest_event, events_json, started_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._workspace_id,
                        worker_id,
                        tid,
                        agent_id,
                        resolved_name,
                        assigned_work,
                        status,
                        event_message,
                        json.dumps(history, ensure_ascii=False),
                        started_at,
                        now,
                    ),
                )

        detail = self.for_thread(tid)
        updated = next((item for item in detail["child_activities"] if item["id"] == worker_id), None)
        return {
            "activity": updated,
            "child_activities": detail["child_activities"],
            "activity_state": detail["activity_state"],
        }

    def for_thread(self, thread_id: str | UUID) -> dict[str, Any]:
        tid = str(thread_id)
        return self.for_threads([tid]).get(
            tid,
            {"live_events": [], "child_activities": [], "activity_state": None},
        )

    def for_threads(self, thread_ids: list[str | UUID]) -> dict[str, dict[str, Any]]:
        tids = [str(tid) for tid in thread_ids]
        if not tids or not self.db_path.exists():
            return {}
        placeholders = ",".join("?" for _ in tids)
        events_by_thread: dict[str, list[dict[str, Any]]] = {tid: [] for tid in tids}
        children_by_thread: dict[str, list[dict[str, Any]]] = {tid: [] for tid in tids}

        with self._connect() as conn:
            for row in conn.execute(
                f"""
                SELECT id, thread_id, request_id, stage, message, at
                FROM turn_events
                WHERE workspace_id = ? AND thread_id IN ({placeholders})
                ORDER BY rowid ASC
                """,
                [self._workspace_id, *tids],
            ):
                events_by_thread[str(row["thread_id"])].append(
                    {
                        "id": str(row["id"]),
                        "request_id": str(row["request_id"]),
                        "stage": str(row["stage"]),
                        "message": str(row["message"]),
                        "at": str(row["at"]),
                    }
                )
            for row in conn.execute(
                f"""
                SELECT id, thread_id, agent_id, agent_name, assigned_work,
                       status, latest_event, events_json, started_at, updated_at
                FROM child_activities
                WHERE workspace_id = ? AND thread_id IN ({placeholders})
                ORDER BY started_at ASC, rowid ASC
                """,
                [self._workspace_id, *tids],
            ):
                try:
                    events = json.loads(row["events_json"])
                    if not isinstance(events, list):
                        events = []
                except json.JSONDecodeError:
                    events = []
                children_by_thread[str(row["thread_id"])].append(
                    {
                        "id": str(row["id"]),
                        "thread_id": str(row["thread_id"]),
                        "agent_id": row["agent_id"],
                        "agent_name": str(row["agent_name"]),
                        "assigned_work": str(row["assigned_work"]),
                        "status": str(row["status"]),
                        "latest_event": str(row["latest_event"]),
                        "events": events,
                        "started_at": str(row["started_at"]),
                        "updated_at": str(row["updated_at"]),
                    }
                )

        result: dict[str, dict[str, Any]] = {}
        for tid in tids:
            live = events_by_thread[tid]
            children = children_by_thread[tid]
            if live or children:
                result[tid] = {
                    "live_events": live,
                    "child_activities": children,
                    "activity_state": derive_activity_state(children),
                }
        return result
