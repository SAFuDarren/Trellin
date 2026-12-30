"""Offline tests for scheduled reminders and event-driven research notifications (#114)."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows.workbench_notifications import NotificationError, ResearchNotifications

pytestmark = pytest.mark.offline


def _make_workspace(tmp_path: Path, name: str) -> tuple[Path, str]:
    workspace = paths.initialize_workspace(tmp_path / name)
    return workspace, str(paths.workspace_id(workspace))


def test_scheduled_reminder_timezones_snooze_cancel_and_persistence(tmp_path: Path) -> None:
    ws, _ = _make_workspace(tmp_path, "proj-reminders")
    db_file = tmp_path / "notifications.sqlite3"
    svc = ResearchNotifications(ws, settings_file=db_file)
    thread_id = str(uuid4())

    # Create reminder using non-UTC offset (+08:00) -> normalized cleanly to UTC 09:30Z.
    saved = svc.save_reminder(
        {
            "title": "Follow up on spectral bound proof",
            "note": "Check boundary lemma before seminar",
            "due_at": "2026-09-01T17:30:00+08:00",
            "timezone": "Asia/Shanghai",
            "target_kind": "chat",
            "target_id": thread_id,
            "target_label": "Spectral bound chat",
        },
        now="2026-09-01T08:00:00Z",
    )["reminder"]
    assert saved["due_at"] == "2026-09-01T09:30:00Z"
    assert saved["target_href"] == f"#chat/{thread_id}"
    assert saved["status"] == "scheduled"

    # Before due time, reminder has not fired.
    early = svc.snapshot(now="2026-09-01T09:00:00Z")
    assert early["unread_count"] == 0
    assert len(early["notifications"]) == 0

    # At due time (verified with a fresh reopened instance to simulate app restart), fires exactly once.
    reopened = ResearchNotifications(ws, settings_file=db_file)
    fired_1 = reopened.snapshot(now="2026-09-01T09:30:00Z")
    fired_2 = reopened.snapshot(now="2026-09-01T09:35:00Z")
    assert len(fired_1["notifications"]) == 1
    assert len(fired_2["notifications"]) == 1  # No duplicates on repeated polls/reconnects.
    notif = fired_1["notifications"][0]
    assert notif["kind"] == "reminder_due"
    assert notif["target_href"] == f"#chat/{thread_id}"

    # Snooze for 60 minutes -> rescheduled to 10:30Z and fires at 10:30Z with new dedupe key.
    snoozed = reopened.snooze_reminder({"id": saved["id"], "minutes": 60}, now="2026-09-01T09:30:00Z")["reminder"]
    assert snoozed["status"] == "snoozed"
    assert snoozed["snoozed_until"] == "2026-09-01T10:30:00Z"
    later = reopened.snapshot(now="2026-09-01T10:31:00Z")
    assert len(later["notifications"]) == 2

    # Cancel a second reminder and verify it never fires.
    second = reopened.save_reminder(
        {"title": "Cancelled reminder", "due_at": "2026-09-01T10:00:00Z"},
        now="2026-09-01T08:00:00Z",
    )["reminder"]
    cancelled = reopened.cancel_reminder({"id": second["id"]}, now="2026-09-01T09:00:00Z")["reminder"]
    assert cancelled["status"] == "cancelled"
    assert len(reopened.snapshot(now="2026-09-01T12:00:00Z")["notifications"]) == 2

    # Stale revision edit fails cleanly.
    with pytest.raises(NotificationError, match="notifications.conflict"):
        reopened.save_reminder({"id": saved["id"], "revision": 1, "title": "Stale", "due_at": "2026-09-02T00:00:00Z"})


def test_event_driven_notifications_deduplication_preferences_and_states(tmp_path: Path) -> None:
    ws_a, ws_a_id = _make_workspace(tmp_path, "proj-events-a")
    ws_b, ws_b_id = _make_workspace(tmp_path, "proj-events-b")
    db_file = tmp_path / "notifications.sqlite3"
    svc_a = ResearchNotifications(ws_a, settings_file=db_file)
    svc_b = ResearchNotifications(ws_b, settings_file=db_file)

    claim_id = str(uuid4())
    envelopes = [
        {
            "id": "401",
            "type": "work_result.recorded",
            "workspace_id": ws_a_id,
            "occurred_at": "2026-09-02T12:00:00Z",
            "subject": {"kind": "claim", "id": claim_id},
            "data": {"title": "Monotonicity proof verified", "detail": "Lean 4.19 receipt stored."},
        },
        {
            "id": "402",
            "type": "review.requested",
            "workspace_id": ws_a_id,
            "occurred_at": "2026-09-02T12:05:00Z",
            "subject": {"kind": "review", "id": str(uuid4())},
            "data": {"title": "Approve boundary assumption"},
        },
        {
            "id": "403",
            "type": "work_result.recorded",
            "workspace_id": ws_b_id,
            "occurred_at": "2026-09-02T12:06:00Z",
            "subject": {"kind": "claim", "id": str(uuid4())},
            "data": {"title": "Other project result"},
        },
    ]

    first = svc_a.ingest_event_envelopes(envelopes, now=datetime(2026, 9, 2, 12, 10, tzinfo=timezone.utc))
    retry = svc_a.ingest_event_envelopes(envelopes, now=datetime(2026, 9, 2, 12, 11, tzinfo=timezone.utc))
    assert first["inserted"] == 2
    assert retry["inserted"] == 0  # Retries/reconnects never create duplicate notifications.

    snap_a = svc_a.snapshot(now="2026-09-02T12:12:00Z")
    assert snap_a["unread_count"] == 2
    assert {item["kind"] for item in snap_a["notifications"]} == {"review_ready", "decision_needed"}
    assert snap_a["notifications"][1]["target_href"] == f"#workbench/{claim_id}"

    # Unrelated workspace B does not see workspace A's notifications.
    assert svc_b.snapshot(now="2026-09-02T12:12:00Z")["notifications"] == []

    # Mark read and dismiss states persist cleanly.
    n0 = snap_a["notifications"][0]["id"]
    n1 = snap_a["notifications"][1]["id"]
    svc_a.update_notification({"id": n0, "action": "read"}, now="2026-09-02T12:15:00Z")
    svc_a.update_notification({"id": n1, "action": "dismiss"}, now="2026-09-02T12:16:00Z")
    after = ResearchNotifications(ws_a, settings_file=db_file).snapshot(now="2026-09-02T12:17:00Z")
    assert after["unread_count"] == 0
    by_id = {item["id"]: item for item in after["notifications"]}
    assert by_id[n0]["read_at"] is not None
    assert by_id[n1]["dismissed_at"] is not None

    # Disabling digest_completed prevents new digest events from entering the inbox.
    prefs = svc_a.save_preferences(
        {"enabled_events": ["reminder_due", "review_ready"], "channels": ["inbox", "desktop"]}
    )["preferences"]
    assert prefs["enabled_events"] == ["reminder_due", "review_ready"]
    assert prefs["channels"] == ["inbox", "desktop"]
    skipped = svc_a.ingest_event_envelopes(
        [
            {
                "id": "404",
                "type": "digest.completed",
                "workspace_id": ws_a_id,
                "occurred_at": "2026-09-02T12:20:00Z",
                "subject": {"kind": "workspace", "id": ws_a_id},
                "data": {"title": "Daily digest"},
            }
        ]
    )
    assert skipped["inserted"] == 0
