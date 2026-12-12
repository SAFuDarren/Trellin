"""Protocol-v1 bounds and receipt validation outside the live provider or project."""

from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.policy import project_budget
from research_multiplier.workflows import workbench_squad_runs as runs


pytestmark = pytest.mark.offline


def test_model_scope_requires_a_transport_enforced_cap():
    config = SimpleNamespace(provider="anthropic", timeout_seconds=19, max_output_tokens=350, adapter_factory=None)
    assert runs._limits(config) == {"wall_seconds": 19, "max_output_tokens": 350, "output_token_limit_enforced": True}
    for field, value in (("provider", "codex-cli"), ("adapter_factory", "fixture.adapter")):
        blocked = SimpleNamespace(**{**vars(config), field: value})
        with pytest.raises(runs.work.AgentWorkError, match="hardLimitUnavailable"):
            runs._limits(blocked)


def test_review_needs_an_explicit_versioned_verdict():
    proposed = {"summary": "Checked the synthetic derivation", "body": "One condition is missing."}
    for invalid in (proposed, {**proposed, "decision": "approved"}, {**proposed, "decision": "accept", "apply": True}):
        with pytest.raises(ValueError):
            runs._delivery("review", invalid)
    delivery, verdict = runs._delivery("review", {**proposed, "decision": "return"})
    assert verdict == delivery["decision"] == "return"
    assert delivery["kind"] == "review" and delivery["checks"] == []


def test_rework_reads_exact_receipts_and_honors_human_return(monkeypatch):
    workspace, researcher = str(uuid4()), str(uuid4())
    steps = [{"stage": stage, "task_id": str(uuid4()), "generation": 1, "result_sha256": digest * 64}
             for stage, digest in (("execute", "a"), ("review", "b"))]
    run = {"workspace_id": workspace, "user_id": researcher, "steps": steps}
    tasks = {step["task_id"]: {"id": step["task_id"], "workspace_id": workspace, "user_id": researcher,
                               "state": "delivered", "generation": 1, "attempt": {"result_sha256": step["result_sha256"]}}
             for step in steps}
    monkeypatch.setattr(runs.work, "_get", lambda store, identifier: tasks[identifier])
    monkeypatch.setattr(runs.work, "_delivery", lambda task: {"summary": task["id"]})
    deliveries = runs._earlier_deliveries(None, run)
    assert [d["receipt_sha256"] for d in deliveries] == [s["result_sha256"] for s in steps]
    assert [d["delivery"]["summary"] for d in deliveries] == [s["task_id"] for s in steps]
    old = tasks[steps[0]["task_id"]]
    for field, changed in (("workspace_id", str(uuid4())), ("generation", 2), ("state", "returned")):
        with monkeypatch.context() as patch:
            patch.setitem(old, field, changed)
            with pytest.raises(runs.work.AgentWorkError, match="predecessorUnavailable"):
                runs._earlier_deliveries(None, run)


def test_source_pins_and_proof_note_are_verified_at_dispatch(monkeypatch):
    workspace, ref, identifier = uuid4(), str(uuid4()), uuid4()
    pin = {"source_id": str(workspace), "reference_id": ref, "sha256": "3" * 64}
    offer = {"inputs": [pin], "direction": {"proof_note": {"revision": 1}, "question": "A synthetic question"}}
    monkeypatch.setattr(runs.issues, "read_offer_status", lambda *args: {**offer, "input_status": "source_unavailable"})
    store = SimpleNamespace(workspace_id=workspace)
    seen = []
    def verify(identifiers):
        seen.append(identifiers)
        return {"source_id": str(workspace), "revision": 1, "status": "available",
                "files": [{"reference_id": ref, "status": "unchanged", "sha256": "3" * 64, "text": "private file"}]}
    monkeypatch.setattr(runs.issues, "_from_note", lambda *args: "A synthetic question")
    assert runs.issues.verified_offer(store, identifier, verify) == offer
    assert seen == [[ref]]
    monkeypatch.setattr(runs.issues, "_from_note", lambda *args: "A different question")
    with pytest.raises(runs.issues.ResearchIssuePreviewError, match="stale"):
        runs.issues.verified_offer(store, identifier, verify)
    with pytest.raises(runs.issues.ResearchIssuePreviewError, match="input_unavailable"):
        runs.issues.verified_offer(store, identifier, lambda refs: None)


@pytest.mark.parametrize("capabilities", [["work.read", "file.read"], ["input-content.read"]])
def test_unavailable_capability_cannot_be_dispatched(monkeypatch, capabilities):
    offer = {"direction": {"required_capabilities": capabilities}, "inputs": []}
    monkeypatch.setattr(runs.issues, "read_offer_direction", lambda *args: offer)
    squads = SimpleNamespace(resolve_offer=lambda *args: {"plan": {}})
    engine = runs.SquadRuns(squads, SimpleNamespace(agents=None, registry=None), None)
    with pytest.raises(runs.work.AgentWorkError, match="capabilityUnavailable"):
        engine._resolve(None, {"offer_id": str(uuid4()), "squad_id": str(uuid4())})


def test_unknown_usage_and_unbound_submission_fail_closed(monkeypatch):
    assert runs._usage({}) == dict(input_tokens=None, output_tokens=None, reservation_id=None, request_id=None)
    monkeypatch.setattr(project_budget.paths, "database_id", lambda workspace: None)
    with project_budget.before_submission(lambda *args: pytest.fail("unbound submission")):
        with pytest.raises(runs.ModelFailure, match="Bind a workspace"):
            project_budget.reserve(None, "agent_work", {})
    assert project_budget.reserve(None, "agent_work", {}) is None


@pytest.mark.parametrize(("cap", "reserved", "charge", "blocked"), [
    (10, 6, 5, True), (10, 5, 5, False), (0, 0, 0, False), (0, 0, 1, True),
    (5, 6, 0, True), (None, 12, 3, False), (0, 0, None, False),
])
def test_first_dispatch_budget_boundaries(cap, reserved, charge, blocked):
    def query(role, statement, digest):
        assert role == "human" and digest == "e" * 64
        return [{"cap": cap, "reserved": reserved, "charge": charge}]

    scopes = {name: {"billing_route_sha256": letter * 64} for name, letter in (("reviewer", "a"), ("executor", "e"))}
    store = SimpleNamespace(query=query)
    if blocked:
        with pytest.raises(runs.work.AgentWorkError, match="agentWork.project_budget_exhausted"):
            runs._check_first_dispatch_budget(store, scopes)
    else:
        runs._check_first_dispatch_budget(store, scopes)


def test_restored_history_can_never_authorize_a_run(monkeypatch):
    workspace, run_id, squad_id, offer_id = (str(uuid4()) for _ in range(4))
    monkeypatch.setattr(runs, "_available", lambda store: None)
    monkeypatch.setattr(runs.work, "_query", lambda *args: {"workspace_id": workspace})
    engine = runs.SquadRuns(None, None, None)
    with pytest.raises(runs.work.AgentWorkError, match="stale"):
        engine.approve(SimpleNamespace(workspace_id=uuid4()), {"run_id": run_id, "squad_id": squad_id,
                       "offer_id": offer_id, "token": "archived", "confirm_external": False})


def test_blocked_run_projects_the_normal_inbox_contract(monkeypatch):
    store = object()
    monkeypatch.setattr(runs, "installed", lambda _: True)
    def decide(bound, role, statement):
        assert bound is store and role == "human" and "rm.squad_run_decisions" in statement
        return [{"id": "run", "offer_id": "offer", "updated_at": "2026-11-01T01:00:00+00:00",
                 "outcome": "submission_unknown", "title": "Synthetic issue", "claim_id": None}]
    monkeypatch.setattr(runs.work, "_query", decide)
    row, = runs.decision_items(store)
    assert (row["kind"], row["item_id"], row["detail"]["offer_id"]) == ("review_squad_run", "run", "offer")
    assert row["question"] == "Synthetic issue"
    assert row["detail"]["action"] == "reconcile_submission"
    monkeypatch.setattr(runs, "installed", lambda _: False)
    assert runs.decision_items(store) == []


def test_progress_and_report_are_derived_from_the_same_immutable_deliveries(monkeypatch):
    monkeypatch.delenv("RM_SCHEDULER_DSN", raising=False)
    scopes = {"executor": {"agent_id": "writer"}, "reviewer": {"agent_id": "reader"}}
    step = {"stage": "execute", "task_id": "first", "generation": 1, "result_sha256": "a" * 64, "verdict": None}
    run = {"id": "one", "offer_id": "work", "state": "ready", "stage": "review", "outcome": None,
           "scopes": scopes, "steps": [step]}
    active = runs._present(run)
    assert active["report"] is None
    assert active["progress"]["responsible_agent_id"] == "reader"
    assert active["progress"]["blocker"] == "agentWork.runtimeUnavailable"
    assert active["progress"]["latest_receipt"]["receipt_sha256"] == "a" * 64
    archived = runs._present({**run, "archived_workspace_id": "former"})
    assert archived["progress"]["archived"] and archived["progress"]["blocker"] is None
    run.update(state="completed", stage="report", outcome="passed")
    run["steps"].append({**step, "stage": "review", "task_id": "second", "verdict": "accept", "result_sha256": "b" * 64})
    done = runs._present(run)
    assert done["progress"]["blocker"] is None
    assert done["report"] == runs._present(run)["report"]
    assert [r["agent_id"] for r in done["report"]["receipts"]] == ["writer", "reader"]
    assert done["report"]["receipts"][-1]["decision"] == "accept"


def test_idle_workbench_rechecks_remote_approvals_and_respects_earlier_lease(monkeypatch):
    from research_multiplier.workbench import server

    closing = Event()
    due = iter([None, 40, 2.5, 0])
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 4:
            closing.set()

    host = SimpleNamespace(closing=closing, workspace="fixture", _squad_wakeup=SimpleNamespace(
        clear=lambda: None, wait=wait), squad_runs=SimpleNamespace(poll=lambda *args: next(due)),
        auto_claims=SimpleNamespace(poll=lambda _store: None))
    monkeypatch.setattr(server.paths, "use_workspace", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(server, "Store", nullcontext)
    server.WorkbenchServer._resume_squads(host)
    assert waits == [15, 15, 2.5, 0]
