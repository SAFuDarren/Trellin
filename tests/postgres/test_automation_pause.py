# SPDX-License-Identifier: Apache-2.0
"""Check reversible research policy pauses at the database and worker boundaries (#94)."""

import os
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.lean_progress import hold_lean_pass, pending_lean_passes
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import DatabaseOperationError, Store, bind_workspace
from research_multiplier.workflows import formalization, research_progress
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_workbench_automation import workspace  # noqa: F401
from tests.postgres.test_workbench_routes import ACTOR, REASON, _approved_statement, _pending_evidence


pytestmark = pytest.mark.postgres
CHANGE = "SELECT rm.set_research_progress_paused(%s,%s,%s,%s,%s) AS revision"
HISTORY = """
    SELECT revision, paused, reason, user_id FROM rm.research_progress_pauses WHERE policy_id=%s ORDER BY revision
"""
PREPARE = "SELECT rm.prepare_research_progress_plan(%s) AS plan_id"


def change(store, policy, revision, paused, reason=REASON):
    [saved] = store.query("human", CHANGE, policy["id"], policy["policy_sha256"], revision, paused, reason)
    assert saved["revision"] == revision + 1


def status(store, policy):
    [row] = store.query("human", "SELECT * FROM rm.research_progress_status WHERE id=%s", policy["id"])
    return row


def rejected(store, role, code, statement, *args):
    with pytest.raises(DatabaseOperationError) as error:
        store.query(role, statement, *args)
    assert error.value.state == code


def test_upgrade_preserves_ready_plan_and_pause_fences_both_lease_paths(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0092")
        with project_logins(dsn) as logins:
            for name in tuple(os.environ):
                if name.startswith("RM_") and name != "RM_TEST_DSN":
                    monkeypatch.delenv(name)
            for name, value in logins.items():
                monkeypatch.setenv(name, value)
            monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
            project = paths.initialize_workspace(tmp_path / "project")
            with paths.use_workspace(project, strict=True):
                bind_workspace(project)
                packet = formalization.draft(
                    {"vertices": ["a", "b"], "edges": [["a", "b"]], "colors": 2},
                    "Synthetic plan before upgrade", domain="graph-coloring",
                )
                formalization.confirm(packet["id"], packet["version"], packet["packet_sha256"], [], ACTOR, REASON)
                policy = research_progress.propose({"packet_id": str(packet["id"]), "metric": "exact-closure",
                                                    "actions": ["prove", "await-review", "snapshot"]})
                key = policy["id"]
                research_progress.approve(key, policy["policy_sha256"], ACTOR, REASON)
                with Store() as store:
                    plan = store.query("scheduler", PREPARE, key)[0]["plan_id"]
                    before = status(store, policy)
                    assert plan is not None and before["state"] == "ready"

                upgrade(dsn, "0093")
                # The migration owner has EXECUTE, but is not the bound human session.
                with psycopg.connect(dsn, autocommit=True) as owner:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        owner.execute(CHANGE, (key, policy["policy_sha256"], 0, True, REASON))
                with Store() as store:
                    assert status(store, policy) == {**before, "paused": False, "pause_revision": 0}
                    change(store, policy, 0, True)
                    assert status(store, policy)["state"] == "paused"
                    assert store.query("scheduler", PREPARE, key) == [{"plan_id": None}]
                    assert store.query("scheduler", "SELECT * FROM rm.lease_research_plan_group(%s,%s)",
                                       [plan], uuid4()) == []
                    assert store.query("scheduler", "SELECT * FROM rm.lease_research_plan_step(%s,%s)",
                                       plan, uuid4()) == []
                    change(store, policy, 1, False)
                    assert status(store, policy) == {**before, "paused": False, "pause_revision": 2}
                    assert store.query("scheduler", PREPARE, key) == [{"plan_id": plan}]
                    [step] = store.query("scheduler", "SELECT * FROM rm.lease_research_plan_step(%s,%s)", plan, uuid4())
                    assert (step["action"], step["generation"]) == ("prove", 1)


def test_only_exact_human_decisions_pause_or_resume_and_stop_is_final(workspace):
    evidence = _pending_evidence(workspace)
    with Store() as store:
        [claim] = store.query("human", "SELECT claim_id FROM rm.evidence_foundation_status WHERE id=%s", evidence)
        packet = formalization.read(store, "claim_id", claim["claim_id"])
        policy = research_progress.propose({"packet_id": str(packet["id"]), "metric": "exact-closure",
                                            "actions": []}, store=store)
        key, sha = policy["id"], policy["policy_sha256"]
        rejected(store, "human", "23514", CHANGE, key, sha, 0, True, REASON)
        research_progress.approve(key, sha, ACTOR, REASON, store=store)
        for role in ("agent", "scheduler", "verifier"):
            rejected(store, role, "42501", CHANGE, key, sha, 0, True, REASON)
            rejected(store, role, "42501", HISTORY, key)
        rejected(store, "human", "P0002", CHANGE, uuid4(), sha, 0, True, REASON)
        rejected(store, "human", "23514", CHANGE, key, "0" * 64, 0, True, REASON)
        rejected(store, "human", "23514", CHANGE, key, sha, 1, True, REASON)
        rejected(store, "human", "23514", CHANGE, key, sha, 0, False, REASON)
        rejected(store, "human", "22023", CHANGE, key, sha, 0, True, "   ")
        assert store.query("human", HISTORY, key) == []

        # The verifier has a real approved receipt to record. A zero count cannot be due to missing input.
        store.review(evidence, "approve", ACTOR, REASON)
        queue = "SELECT id FROM rm.progress_verification_queue(1,%s::uuid[])"
        record = "SELECT rm.record_research_progress(%s) AS count"
        assert store.query("verifier", queue, [key]) == [{"id": key}]
        user = paths.local_user_id(workspace)
        assert user is not None
        cursor = store.query("human", "SELECT rm.workspace_event_cursor(%s) AS id", store.workspace_id)[0]["id"]
        change(store, policy, 0, True, "Wait for review.")
        assert status(store, policy)["paused"] is True
        assert store.query("verifier", queue, [key]) == []
        assert store.query("verifier", record, key) == [{"count": 0}]
        rejected(store, "human", "23514", CHANGE, key, sha, 0, False, REASON)
        change(store, policy, 1, False, "Review complete.")
        events = store.query("human", """
            SELECT type, user_id, data FROM rm.read_workspace_events(%s,%s,100)
            WHERE subject_kind='proof_task' AND subject_id=%s ORDER BY id
        """, store.workspace_id, cursor, key)
        assert events == [{"type": "proof_task.updated", "user_id": user,
                           "data": {"claim_id": str(claim["claim_id"])}}] * 2
        assert store.query("verifier", queue, [key]) == [{"id": key}]
        assert store.query("verifier", record, key) == [{"count": 1}]
        assert status(store, policy)["best_evidence_id"] == UUID(evidence)

        change(store, policy, 2, True, "Hold further work.")
        research_progress.stop(key, "Retire this rule.", store=store)
        stopped = status(store, policy)
        assert (stopped["state"], stopped["paused"], stopped["pause_revision"]) == ("stopped", False, 3)
        assert stopped["best_evidence_id"] == UUID(evidence)
        rejected(store, "human", "23514", CHANGE, key, sha, 3, False, REASON)
        rejected(store, "human", "23514", CHANGE, key, sha, 3, True, REASON)
        rejected(store, "human", "42501", "DELETE FROM rm.research_progress_pauses WHERE policy_id=%s RETURNING 1", key)
        assert store.query("human", HISTORY, key) == [
            {"revision": 1, "paused": True, "reason": "Wait for review.", "user_id": user},
            {"revision": 2, "paused": False, "reason": "Review complete.", "user_id": user},
            {"revision": 3, "paused": True, "reason": "Hold further work.", "user_id": user},
        ]


def test_superseded_lean_statement_cannot_be_approved_or_resumed(workspace):
    _, statement = _approved_statement()
    propose = "SELECT * FROM rm.propose_lean_progress(%s,0,%s)"
    with Store() as store:
        [pending] = store.query("human", propose, statement, 0)
        [paused] = store.query("human", propose, statement, 1)
        research_progress.approve(paused["id"], paused["policy_sha256"], ACTOR, REASON, store=store)
        change(store, paused, 0, True)

        # Only the synthetic environment changes. The packet and both policy hashes still match.
        [original] = store.query("human", "SELECT * FROM rm.lean_statement_status WHERE id=%s", statement)
        body = original["body"]
        body["environment"]["sha256"] = "b" * 64
        [current] = store.query("human", "SELECT * FROM rm.propose_lean_core_statement(%s,%s)",
                                original["packet_id"], store.json(body))
        assert (original["version"], current["version"]) == (1, 2)
        store.query("human", "SELECT rm.confirm_lean_statement(%s,%s,%s,%s,%s)",
                    current["id"], current["version"], current["statement_sha256"], ACTOR, REASON)

        rejected(store, "human", "23514", "SELECT rm.approve_research_progress(%s,%s,%s,%s)",
                 pending["id"], pending["policy_sha256"], ACTOR, REASON)
        rejected(store, "human", "23514", CHANGE, paused["id"], paused["policy_sha256"], 1, False, REASON)
        assert status(store, pending)["approved_at"] is None
        previous = status(store, paused)
        assert (previous["state"], previous["pause_revision"]) == ("paused", 1)
        [fresh] = store.query("human", propose, current["id"], 0)
        research_progress.approve(fresh["id"], fresh["policy_sha256"], ACTOR, REASON, store=store)
        assert status(store, fresh)["approved_at"] is not None


@pytest.mark.parametrize("connected", [False, True])
def test_paused_policy_refuses_a_previously_queued_lean_pass(workspace, connected):
    _, statement = _approved_statement(sensitivity="public" if connected else "restricted")
    with Store() as store:
        if connected:
            # Only the database authorization is exercised. No model or Lean process is launched.
            identity = {"id": str(uuid4()), "provider": "codex-cli", "model": "fixture", "fingerprint": "a" * 64}
            [policy] = store.query("human", "SELECT * FROM rm.propose_public_model_lean_progress(%s,1,0,%s)",
                                   statement, store.json(identity))
        else:
            [policy] = store.query("human", "SELECT * FROM rm.propose_lean_progress(%s,0,0)", statement)
        key = policy["id"]
        research_progress.approve(key, policy["policy_sha256"], ACTOR, REASON, store=store)
        [pending] = pending_lean_passes(store, 1, [key], public_model_policies=connected)
        change(store, policy, 0, True)
        assert pending_lean_passes(store, 1, [key], public_model_policies=connected) == []
        with hold_lean_pass(store, pending) as held:
            assert held is None
        change(store, policy, 1, False)
        [resumed] = pending_lean_passes(store, 1, [key], public_model_policies=connected)
        with hold_lean_pass(store, resumed) as held:
            assert held is not None and held.is_active()
