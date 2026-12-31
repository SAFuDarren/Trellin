"""Offline unit tests for conversation runtime events and sub-agent child activity (#106)."""

from __future__ import annotations

from uuid import uuid4

import pytest

from research_multiplier.workflows.workbench_conversation_activity import (
    MAX_EVENTS_PER_THREAD,
    ConversationActivity,
    derive_activity_state,
)
from research_multiplier.workflows.workbench_conversations import ConversationError


def test_turn_events_record_ordered_lifecycle_and_cap(tmp_path):
    db = tmp_path / "activity.sqlite3"
    store = ConversationActivity(tmp_path, settings_file=db)
    tid = str(uuid4())
    rid = str(uuid4())

    store.record_turn_event(tid, rid, "starting", "Accepted by workbench")
    store.record_turn_event(tid, rid, "waiting", "Waiting for codex-cli")
    store.record_turn_event(tid, rid, "completed", "Reply received")

    detail = store.for_thread(tid)
    assert [e["stage"] for e in detail["live_events"]] == ["starting", "waiting", "completed"]
    assert detail["child_activities"] == []
    assert detail["activity_state"] is None

    for idx in range(MAX_EVENTS_PER_THREAD + 5):
        store.record_turn_event(tid, rid, "running", f"step {idx}")
    reopened = ConversationActivity(tmp_path, settings_file=db)
    assert len(reopened.for_thread(tid)["live_events"]) == MAX_EVENTS_PER_THREAD


def test_multiple_sub_agents_sharing_profile_keep_distinct_assigned_work_and_persist(tmp_path):
    db = tmp_path / "activity.sqlite3"
    store = ConversationActivity(tmp_path, settings_file=db)
    tid = str(uuid4())
    shared_agent = str(uuid4())
    agents = [{"id": shared_agent, "name": "Proof Scout"}]

    first = store.record_child_activity(
        {
            "thread_id": tid,
            "agent_id": shared_agent,
            "assigned_work": "Check boundary lemma case A",
            "status": "running",
            "event_message": "Testing base case",
        },
        agents=agents,
    )
    second = store.record_child_activity(
        {
            "thread_id": tid,
            "agent_id": shared_agent,
            "assigned_work": "Search counterexample for case B",
            "status": "blocked",
            "event_message": "Waiting for premise confirmation",
        },
        agents=agents,
    )

    assert first["activity"]["agent_name"] == "Proof Scout"
    assert second["activity_state"] == "running"
    assert len(second["child_activities"]) == 2
    assert {c["assigned_work"] for c in second["child_activities"]} == {
        "Check boundary lemma case A",
        "Search counterexample for case B",
    }

    # Transition first sub-agent from running -> completed so thread summary becomes blocked.
    transitioned = store.record_child_activity(
        {
            "id": first["activity"]["id"],
            "thread_id": tid,
            "agent_id": shared_agent,
            "assigned_work": "Check boundary lemma case A",
            "status": "completed",
            "event_message": "Base case proved",
        },
        agents=agents,
    )
    assert transitioned["activity_state"] == "blocked"
    assert len(transitioned["activity"]["events"]) == 2

    # Reload from fresh store instance and verify persistence.
    reloaded = ConversationActivity(tmp_path, settings_file=db).for_thread(tid)
    assert reloaded["activity_state"] == "blocked"
    assert [c["status"] for c in reloaded["child_activities"]] == ["completed", "blocked"]


def test_derive_activity_state_precedence_and_validation(tmp_path):
    assert derive_activity_state([]) is None
    assert derive_activity_state([{"status": "completed"}]) == "idle"
    assert derive_activity_state([{"status": "failed"}, {"status": "completed"}]) == "failed"
    assert derive_activity_state([{"status": "blocked"}, {"status": "failed"}]) == "blocked"
    assert derive_activity_state([{"status": "queued"}, {"status": "blocked"}]) == "queued"
    assert derive_activity_state([{"status": "waiting"}, {"status": "queued"}]) == "running"

    store = ConversationActivity(tmp_path, settings_file=tmp_path / "activity.sqlite3")
    with pytest.raises(ConversationError, match="conversation.invalid"):
        store.record_child_activity({"thread_id": "not-a-uuid", "assigned_work": "Work", "status": "running"})
    with pytest.raises(ConversationError, match="conversation.invalid"):
        store.record_child_activity({"thread_id": str(uuid4()), "assigned_work": "Work", "status": "bogus"})
    with pytest.raises(ConversationError, match="conversation.invalid"):
        store.record_child_activity({"thread_id": str(uuid4()), "assigned_work": "   ", "status": "running"})
