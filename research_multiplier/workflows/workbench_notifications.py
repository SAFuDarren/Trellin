"""Scheduled research reminders and idempotent event-driven notifications (#114)."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError

MAX_REQUEST_BYTES = 64_000
_MAX_REMINDERS = 200
_MAX_NOTIFICATIONS = 500
_MAX_REVISION = 2**53 - 1
_TARGET_KINDS = {"chat", "claim", "review", "task", "workspace"}
_REMINDER_STATUSES = {"scheduled", "snoozed", "fired", "cancelled"}
_EVENT_KINDS = ("reminder_due", "review_ready", "decision_needed", "digest_completed")
_CHANNELS = ("inbox", "desktop")
_ACTIONS = {"read", "unread", "dismiss", "restore"}

_EVENT_TYPE_MAP = {
    "work_result.recorded": ("review_ready", "Result ready for review", "#agent-work/results"),
    "delivery.ready": ("review_ready", "Delivery ready for review", "#agent-work/results"),
    "review.requested": ("decision_needed", "Decision waiting for review", "#review"),
    "goal.review_requested": ("decision_needed", "Goal decision needed", "#review"),
    "premise.proposed": ("decision_needed", "Premise waiting for decision", "#review"),
    "digest.completed": ("digest_completed", "Research digest completed", "#library"),
    "squad_run.completed": ("review_ready", "Squad run result ready", "#agent-work/results"),
}

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS research_reminders (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        title TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        due_at TEXT NOT NULL,
        timezone TEXT NOT NULL DEFAULT 'UTC',
        target_kind TEXT NOT NULL CHECK (target_kind IN ('chat', 'claim', 'review', 'task', 'workspace')),
        target_id TEXT,
        target_label TEXT,
        target_href TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('scheduled', 'snoozed', 'fired', 'cancelled')),
        snoozed_until TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS research_reminders_ws_idx
        ON research_reminders (workspace_id, due_at ASC);

    CREATE TABLE IF NOT EXISTS research_notifications (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        dedupe_key TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('reminder_due', 'review_ready', 'decision_needed', 'digest_completed')),
        title TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT '',
        target_kind TEXT NOT NULL,
        target_id TEXT,
        target_label TEXT,
        target_href TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        read_at TEXT,
        dismissed_at TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (workspace_id, dedupe_key)
    );
    CREATE INDEX IF NOT EXISTS research_notifications_ws_idx
        ON research_notifications (workspace_id, occurred_at DESC);

    CREATE TABLE IF NOT EXISTS notification_preferences (
        workspace_id TEXT PRIMARY KEY,
        enabled_events TEXT NOT NULL,
        channels TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
"""


class NotificationError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "research-notifications.sqlite3"


def _now_dt(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return _parse_utc(now)


def _format_utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError
    return parsed.astimezone(timezone.utc)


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


def _default_href(target_kind, target_id):
    if target_kind == "chat":
        return f"#chat/{target_id}" if target_id else "#chat"
    if target_kind == "claim":
        return f"#workbench/{target_id}" if target_id else "#claims"
    if target_kind == "review":
        return "#review"
    if target_kind == "task":
        return "#agent-work"
    return "#workbench"


def _validate_href(value):
    href = _text(value, 300, required=True)
    if not href.startswith("#") or any(ch.isspace() for ch in href):
        raise ValueError
    return href


def _reminder_dict(row):
    return {
        "id": row[0],
        "workspace_id": row[1],
        "revision": row[2],
        "title": row[3],
        "note": row[4],
        "due_at": row[5],
        "timezone": row[6],
        "target_kind": row[7],
        "target_id": row[8],
        "target_label": row[9],
        "target_href": row[10],
        "status": row[11],
        "snoozed_until": row[12],
        "created_at": row[13],
        "updated_at": row[14],
    }


def _notification_dict(row):
    return {
        "id": row[0],
        "workspace_id": row[1],
        "dedupe_key": row[2],
        "kind": row[3],
        "title": row[4],
        "body": row[5],
        "target_kind": row[6],
        "target_id": row[7],
        "target_label": row[8],
        "target_href": row[9],
        "occurred_at": row[10],
        "read_at": row[11],
        "dismissed_at": row[12],
        "created_at": row[13],
    }


class ResearchNotifications:
    """Private workspace-scoped reminders and idempotent event-driven notifications."""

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
            raise NotificationError("notifications.unavailable") from None

    @contextmanager
    def _write_database(self):
        file = _settings_file() if self._settings_file is None else self._settings_file
        try:
            with private_database(file, write=True) as database:
                if database is None:
                    raise NotificationError("notifications.unavailable")
                database.executescript(_SCHEMA)
                yield database
        except (LibraryError, OSError, PermissionError, sqlite3.Error):
            raise NotificationError("notifications.unavailable") from None

    def _read_preferences(self, database, workspace_id):
        if database is None or not has_table(database, "notification_preferences"):
            return {
                "enabled_events": list(_EVENT_KINDS),
                "channels": ["inbox"],
                "updated_at": None,
            }
        row = database.execute(
            "SELECT enabled_events, channels, updated_at FROM notification_preferences WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()
        if row is None:
            return {
                "enabled_events": list(_EVENT_KINDS),
                "channels": ["inbox"],
                "updated_at": None,
            }
        return {
            "enabled_events": json.loads(row[0]),
            "channels": json.loads(row[1]),
            "updated_at": row[2],
        }

    def _insert_notification_idempotent(
        self,
        database,
        *,
        workspace_id,
        dedupe_key,
        kind,
        title,
        body,
        target_kind,
        target_id,
        target_label,
        target_href,
        occurred_at,
        created_at,
    ):
        cursor = database.execute(
            """
            INSERT OR IGNORE INTO research_notifications (
                id, workspace_id, dedupe_key, kind, title, body, target_kind,
                target_id, target_label, target_href, occurred_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid4()),
                workspace_id,
                dedupe_key,
                kind,
                title,
                body,
                target_kind,
                target_id,
                target_label,
                target_href,
                occurred_at,
                created_at,
            ),
        )
        return cursor.rowcount > 0

    def _promote_due_reminders(self, database, workspace_id, now_dt, enabled_events):
        now_iso = _format_utc(now_dt)
        rows = database.execute(
            """
            SELECT id, title, note, due_at, snoozed_until, target_kind, target_id, target_label, target_href
            FROM research_reminders
            WHERE workspace_id = ? AND status IN ('scheduled', 'snoozed')
            """,
            (workspace_id,),
        ).fetchall()
        fired = 0
        for row in rows:
            rem_id, title, note, due_at, snoozed_until, t_kind, t_id, t_label, t_href = row
            effective_iso = snoozed_until or due_at
            if _parse_utc(effective_iso) <= now_dt:
                database.execute(
                    "UPDATE research_reminders SET status = 'fired', updated_at = ? WHERE id = ?",
                    (now_iso, rem_id),
                )
                if "reminder_due" in enabled_events:
                    self._insert_notification_idempotent(
                        database,
                        workspace_id=workspace_id,
                        dedupe_key=f"reminder:{rem_id}:{effective_iso}",
                        kind="reminder_due",
                        title=title,
                        body=note,
                        target_kind=t_kind,
                        target_id=t_id,
                        target_label=t_label,
                        target_href=t_href,
                        occurred_at=effective_iso,
                        created_at=now_iso,
                    )
                fired += 1
        return fired

    def ingest_event_envelopes(self, envelopes, *, now=None):
        """Derive idempotent notifications from workspace event envelopes (architecture decision B5)."""
        workspace_id = self._workspace_id()
        now_iso = _format_utc(_now_dt(now))
        inserted = 0
        with self._write_database() as database:
            prefs = self._read_preferences(database, workspace_id)
            enabled = set(prefs["enabled_events"])
            for envelope in envelopes:
                if not isinstance(envelope, dict):
                    continue
                if envelope.get("workspace_id") and str(envelope["workspace_id"]) != workspace_id:
                    continue
                event_id = str(envelope.get("id") or "").strip()
                event_type = str(envelope.get("type") or "").strip()
                mapped = _EVENT_TYPE_MAP.get(event_type)
                if not event_id or mapped is None:
                    continue
                kind, default_title, default_href = mapped
                if kind not in enabled:
                    continue
                raw_subject = envelope.get("subject")
                subject = raw_subject if isinstance(raw_subject, dict) else {}
                raw_data = envelope.get("data")
                data = raw_data if isinstance(raw_data, dict) else {}
                subject_kind = str(subject.get("kind") or "workspace")
                target_kind = subject_kind if subject_kind in _TARGET_KINDS else "workspace"
                target_id = str(subject.get("id")) if subject.get("id") else None
                target_label = str(data.get("title") or data.get("label") or "").strip() or None
                title = str(data.get("summary") or data.get("title") or default_title).strip()[:160]
                body = str(data.get("detail") or data.get("reason") or "").strip()[:500]
                raw_href = data.get("href")
                if isinstance(raw_href, str) and raw_href.startswith("#") and not any(c.isspace() for c in raw_href):
                    target_href = raw_href
                elif target_kind != "workspace":
                    target_href = _default_href(target_kind, target_id)
                else:
                    target_href = default_href
                occurred_raw = envelope.get("occurred_at")
                try:
                    occurred_at = _format_utc(_parse_utc(occurred_raw)) if occurred_raw else now_iso
                except ValueError:
                    occurred_at = now_iso
                if self._insert_notification_idempotent(
                    database,
                    workspace_id=workspace_id,
                    dedupe_key=f"event:{event_id}",
                    kind=kind,
                    title=title or default_title,
                    body=body,
                    target_kind=target_kind,
                    target_id=target_id,
                    target_label=target_label,
                    target_href=target_href,
                    occurred_at=occurred_at,
                    created_at=now_iso,
                ):
                    inserted += 1
        return {"inserted": inserted}

    def _sync_store_events(self, store, now_dt):
        if store is None or store.workspace_id is None:
            return
        try:
            installed = store.query(
                "human",
                "SELECT to_regprocedure('rm.read_workspace_events(uuid,bigint,integer)') IS NOT NULL AS installed",
            )[0]["installed"]
            if not installed:
                return
            rows = store.query(
                "human",
                "SELECT * FROM rm.read_workspace_events(%s, %s, %s)",
                store.workspace_id,
                0,
                100,
            )
        except Exception:
            return
        envelopes = [
            {
                "id": str(row["id"]),
                "type": row["type"],
                "workspace_id": str(row["workspace_id"]),
                "occurred_at": _format_utc(row["occurred_at"])
                if isinstance(row["occurred_at"], datetime)
                else str(row["occurred_at"]),
                "subject": {"kind": row["subject_kind"], "id": str(row["subject_id"])},
                "data": row.get("data") or {},
            }
            for row in rows
        ]
        if envelopes:
            self.ingest_event_envelopes(envelopes, now=now_dt)

    def snapshot(self, store=None, *, now=None):
        workspace_id = self._workspace_id()
        now_dt = _now_dt(now)
        self._sync_store_events(store, now_dt)
        with self._write_database() as database:
            prefs = self._read_preferences(database, workspace_id)
            self._promote_due_reminders(database, workspace_id, now_dt, set(prefs["enabled_events"]))
            rem_rows = database.execute(
                """
                SELECT id, workspace_id, revision, title, note, due_at, timezone,
                       target_kind, target_id, target_label, target_href, status,
                       snoozed_until, created_at, updated_at
                FROM research_reminders
                WHERE workspace_id = ?
                ORDER BY
                    CASE status WHEN 'scheduled' THEN 0 WHEN 'snoozed' THEN 1 WHEN 'fired' THEN 2 ELSE 3 END,
                    due_at ASC,
                    id ASC
                """,
                (workspace_id,),
            ).fetchall()
            notif_rows = database.execute(
                """
                SELECT id, workspace_id, dedupe_key, kind, title, body, target_kind,
                       target_id, target_label, target_href, occurred_at, read_at,
                       dismissed_at, created_at
                FROM research_notifications
                WHERE workspace_id = ?
                ORDER BY occurred_at DESC, id ASC
                LIMIT ?
                """,
                (workspace_id, _MAX_NOTIFICATIONS),
            ).fetchall()
        notifications = [_notification_dict(row) for row in notif_rows]
        unread_count = sum(1 for item in notifications if item["read_at"] is None and item["dismissed_at"] is None)
        return {
            "workspace_id": workspace_id,
            "unread_count": unread_count,
            "reminders": [_reminder_dict(row) for row in rem_rows],
            "notifications": notifications,
            "preferences": prefs,
        }

    def save_reminder(self, document, *, now=None):
        workspace_id = self._workspace_id()
        allowed = {
            "id",
            "revision",
            "title",
            "note",
            "due_at",
            "timezone",
            "target_kind",
            "target_id",
            "target_label",
            "target_href",
        }
        if not isinstance(document, dict) or not {"title", "due_at"} <= document.keys() <= allowed:
            raise NotificationError("notifications.invalid")
        try:
            rem_id = _uuid_str(document["id"]) if document.get("id") is not None else str(uuid4())
            revision = document.get("revision", 0)
            if type(revision) is not int or not 0 <= revision <= _MAX_REVISION:
                raise ValueError
            title = _text(document["title"], 160, required=True)
            note = _text(document.get("note", ""), 1000, multiline=True)
            due_dt = _parse_utc(document["due_at"])
            due_iso = _format_utc(due_dt)
            tz_name = _text(document.get("timezone", "UTC"), 64, required=True)
            target_kind = document.get("target_kind", "workspace")
            if target_kind not in _TARGET_KINDS:
                raise ValueError
            target_id = _text(document["target_id"], 120) if document.get("target_id") is not None else None
            target_label = _text(document["target_label"], 160) if document.get("target_label") is not None else None
            raw_href = document.get("target_href")
            target_href = _validate_href(raw_href) if raw_href is not None else _default_href(target_kind, target_id)
        except ValueError:
            raise NotificationError("notifications.invalid") from None

        now_iso = _format_utc(_now_dt(now))
        with self._write_database() as database:
            existing = database.execute(
                "SELECT workspace_id, revision FROM research_reminders WHERE id = ?",
                (rem_id,),
            ).fetchone()
            if existing is None:
                if revision != 0:
                    raise NotificationError("notifications.conflict")
                count = database.execute(
                    "SELECT COUNT(*) FROM research_reminders WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchone()[0]
                if count >= _MAX_REMINDERS:
                    raise NotificationError("notifications.limit")
                database.execute(
                    """
                    INSERT INTO research_reminders (
                        id, workspace_id, revision, title, note, due_at, timezone,
                        target_kind, target_id, target_label, target_href, status,
                        snoozed_until, created_at, updated_at
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, 'scheduled', NULL, ?, ?)
                    """,
                    (
                        rem_id,
                        workspace_id,
                        title,
                        note,
                        due_iso,
                        tz_name,
                        target_kind,
                        target_id,
                        target_label,
                        target_href,
                        now_iso,
                        now_iso,
                    ),
                )
            else:
                if existing[0] != workspace_id:
                    raise NotificationError("notifications.not_found")
                if revision != existing[1]:
                    raise NotificationError("notifications.conflict")
                database.execute(
                    """
                    UPDATE research_reminders
                    SET revision = ?, title = ?, note = ?, due_at = ?, timezone = ?,
                        target_kind = ?, target_id = ?, target_label = ?, target_href = ?,
                        status = 'scheduled', snoozed_until = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        existing[1] + 1,
                        title,
                        note,
                        due_iso,
                        tz_name,
                        target_kind,
                        target_id,
                        target_label,
                        target_href,
                        now_iso,
                        rem_id,
                    ),
                )
            saved = database.execute(
                """
                SELECT id, workspace_id, revision, title, note, due_at, timezone,
                       target_kind, target_id, target_label, target_href, status,
                       snoozed_until, created_at, updated_at
                FROM research_reminders WHERE id = ?
                """,
                (rem_id,),
            ).fetchone()
        return {"reminder": _reminder_dict(saved)}

    def snooze_reminder(self, document, *, now=None):
        workspace_id = self._workspace_id()
        if not isinstance(document, dict) or not {"id"} <= document.keys() <= {"id", "until", "minutes"}:
            raise NotificationError("notifications.invalid")
        if ("until" in document) == ("minutes" in document):
            raise NotificationError("notifications.invalid")
        try:
            rem_id = _uuid_str(document["id"])
            now_dt = _now_dt(now)
            if "until" in document:
                until_dt = _parse_utc(document["until"])
            else:
                minutes = document["minutes"]
                if type(minutes) is not int or not 1 <= minutes <= 43_200:
                    raise ValueError
                until_dt = now_dt + timedelta(minutes=minutes)
            until_iso = _format_utc(until_dt)
        except ValueError:
            raise NotificationError("notifications.invalid") from None

        now_iso = _format_utc(_now_dt(now))
        with self._write_database() as database:
            row = database.execute(
                "SELECT workspace_id, revision, status FROM research_reminders WHERE id = ?",
                (rem_id,),
            ).fetchone()
            if row is None or row[0] != workspace_id:
                raise NotificationError("notifications.not_found")
            if row[2] == "cancelled":
                raise NotificationError("notifications.conflict")
            database.execute(
                """
                UPDATE research_reminders
                SET revision = ?, status = 'snoozed', snoozed_until = ?, due_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (row[1] + 1, until_iso, until_iso, now_iso, rem_id),
            )
            saved = database.execute(
                """
                SELECT id, workspace_id, revision, title, note, due_at, timezone,
                       target_kind, target_id, target_label, target_href, status,
                       snoozed_until, created_at, updated_at
                FROM research_reminders WHERE id = ?
                """,
                (rem_id,),
            ).fetchone()
        return {"reminder": _reminder_dict(saved)}

    def cancel_reminder(self, document, *, now=None):
        workspace_id = self._workspace_id()
        if not isinstance(document, dict) or set(document) != {"id"}:
            raise NotificationError("notifications.invalid")
        try:
            rem_id = _uuid_str(document["id"])
        except ValueError:
            raise NotificationError("notifications.invalid") from None
        now_iso = _format_utc(_now_dt(now))
        with self._write_database() as database:
            row = database.execute(
                "SELECT workspace_id, revision FROM research_reminders WHERE id = ?",
                (rem_id,),
            ).fetchone()
            if row is None or row[0] != workspace_id:
                raise NotificationError("notifications.not_found")
            database.execute(
                "UPDATE research_reminders SET revision = ?, status = 'cancelled', updated_at = ? WHERE id = ?",
                (row[1] + 1, now_iso, rem_id),
            )
            saved = database.execute(
                """
                SELECT id, workspace_id, revision, title, note, due_at, timezone,
                       target_kind, target_id, target_label, target_href, status,
                       snoozed_until, created_at, updated_at
                FROM research_reminders WHERE id = ?
                """,
                (rem_id,),
            ).fetchone()
        return {"reminder": _reminder_dict(saved)}

    def update_notification(self, document, *, now=None):
        workspace_id = self._workspace_id()
        if not isinstance(document, dict) or set(document) != {"id", "action"}:
            raise NotificationError("notifications.invalid")
        action = document["action"]
        if action not in _ACTIONS:
            raise NotificationError("notifications.invalid")
        try:
            notif_id = _uuid_str(document["id"])
        except ValueError:
            raise NotificationError("notifications.invalid") from None
        now_iso = _format_utc(_now_dt(now))
        with self._write_database() as database:
            row = database.execute(
                "SELECT workspace_id FROM research_notifications WHERE id = ?",
                (notif_id,),
            ).fetchone()
            if row is None or row[0] != workspace_id:
                raise NotificationError("notifications.not_found")
            if action == "read":
                database.execute(
                    "UPDATE research_notifications SET read_at = COALESCE(read_at, ?) WHERE id = ?",
                    (now_iso, notif_id),
                )
            elif action == "unread":
                database.execute("UPDATE research_notifications SET read_at = NULL WHERE id = ?", (notif_id,))
            elif action == "dismiss":
                database.execute(
                    "UPDATE research_notifications SET dismissed_at = COALESCE(dismissed_at, ?) WHERE id = ?",
                    (now_iso, notif_id),
                )
            elif action == "restore":
                database.execute("UPDATE research_notifications SET dismissed_at = NULL WHERE id = ?", (notif_id,))
            saved = database.execute(
                """
                SELECT id, workspace_id, dedupe_key, kind, title, body, target_kind,
                       target_id, target_label, target_href, occurred_at, read_at,
                       dismissed_at, created_at
                FROM research_notifications WHERE id = ?
                """,
                (notif_id,),
            ).fetchone()
        return {"notification": _notification_dict(saved)}

    def save_preferences(self, document, *, now=None):
        workspace_id = self._workspace_id()
        if not isinstance(document, dict) or set(document) != {"enabled_events", "channels"}:
            raise NotificationError("notifications.invalid")
        events = document["enabled_events"]
        channels = document["channels"]
        if (
            not isinstance(events, list)
            or not isinstance(channels, list)
            or any(item not in _EVENT_KINDS for item in events)
            or any(item not in _CHANNELS for item in channels)
        ):
            raise NotificationError("notifications.invalid")
        clean_events = [item for item in _EVENT_KINDS if item in set(events)]
        clean_channels = [item for item in _CHANNELS if item in set(channels)]
        now_iso = _format_utc(_now_dt(now))
        with self._write_database() as database:
            database.execute(
                """
                INSERT INTO notification_preferences (workspace_id, enabled_events, channels, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id) DO UPDATE SET
                    enabled_events = excluded.enabled_events,
                    channels = excluded.channels,
                    updated_at = excluded.updated_at
                """,
                (workspace_id, json.dumps(clean_events), json.dumps(clean_channels), now_iso),
            )
        return {
            "preferences": {
                "enabled_events": clean_events,
                "channels": clean_channels,
                "updated_at": now_iso,
            }
        }
