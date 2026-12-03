"""Exercise the workbench's signed proof policy boundary without network calls."""

from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from research_multiplier.models import connections
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import workbench_proof_tasks as tasks


pytestmark = pytest.mark.offline
CLAIM, PACKET, STATEMENT, ITEM, POLICY = (UUID(int=value) for value in range(1, 6))
DIGEST = "a" * 64
PUBLIC_MODEL = {"id": str(UUID(int=6)), "fingerprint": "b" * 64, "provider": "claude-code", "model": "claude-opus-test"}


class ProofStore:
    def __init__(self):
        self.basis_digest = DIGEST
        self.policy = None
        self.receipt = None
        self.roles = None
        self.external_schema = True
        self.usage_rows = [{}]
        self.usage_reads = []

    def query(self, role, sql, *values):
        assert role == "human"
        if "pg_advisory_xact_lock" in sql:
            assert values == (f"workbench-proof:{CLAIM}",)
            return []
        if "get_packet_basis" in sql:
            return [{"item_version_id": ITEM, "version_sha256": self.basis_digest, "packet_label": "H1",
                     "logical_key": "starting-basis", "statement": "Given True.", "formal": {"lean": "True"}}]
        if "research_progress_status" in sql:
            assert values == (CLAIM, str(PACKET), str(STATEMENT), DIGEST)
            return [self.policy] if self.policy else []
        if "evidence_foundation_status" in sql:
            return [self.receipt] if self.receipt else []
        if "GROUPING SETS" in sql:
            self.usage_reads.append(values)
            return self.usage_rows
        if "to_regprocedure" in sql:
            return [{"available": self.external_schema}]
        raise AssertionError(sql)

    def verify_runtime_roles(self, *, roles):
        self.roles = roles


@pytest.fixture
def proof_context(monkeypatch):
    store = ProofStore()
    record = {
        "title": "An exact local proof", "status": "open", "scope": {"proof_ready": True, "lean_proposition": "True"},
        "details": {"domain": "lean-core", "sensitivity": "public", "contract_sha256": DIGEST,
                    "lean": {"id": str(STATEMENT), "check_ready": True, "statement_sha256": DIGEST},
                    "packet": {"id": str(PACKET), "packet_sha256": DIGEST}, "progress_policy_id": None},
        "next": {"action": "continue_proof_work"}, "conclusion": None,
        "decisions": {"items": []}, "reductions": {"items": []},
    }
    monkeypatch.setattr(tasks.research_resume, "snapshot", lambda *_args, **_options: record)
    document = {"claim_id": str(CLAIM), "token": tasks.snapshot(store, CLAIM)["scope"]["token"],
                "model_rounds": 0, "reason": "Use the confirmed basis."}
    return store, record, document


def _policy(rounds=0):
    return {"id": POLICY, "policy": {}, "policy_sha256": DIGEST, "state": "awaiting_evidence",
            "stopped_at": None, "model_rounds": rounds, "route_parallelism": 1, "route_stall_limit": 3, "private_model": None, "phase": None}


def test_snapshot_reads_exact_recorded_usage_and_keeps_the_signed_policy_summary(proof_context):
    store, record, _ = proof_context
    store.usage_reads.clear()
    contract = "c" * 64
    record["details"]["contract_sha256"] = contract
    record["search_budget"] = {"call_limit": 8, "reserved_calls": 3, "remaining_calls": 5}
    ranked_usage = [{"input_tokens": 9}]
    store.policy = {**_policy(), "model_usage": ranked_usage}
    store.usage_rows = [
        {"recorded_attempts": 2, "input_tokens": Decimal(9), "input_tokens_count": 2,
         "output_tokens": Decimal(0), "output_tokens_count": 1, "cost_usd": "0.012345678901",
         "cost_usd_count": 1, "reported": 1, "unknown": 1},
        {"role": "prove", "proving": True, "recorded_attempts": 1, "input_tokens": Decimal(9), "input_tokens_count": 1,
         "output_tokens": Decimal(0), "output_tokens_count": 1, "cost_usd": "0.012345678901",
         "cost_usd_count": 1, "reported": 1},
        {"role": "prove", "proving": False, "recorded_attempts": 1, "input_tokens": Decimal(0),
         "input_tokens_count": 1, "unknown": 1},
    ]

    task = tasks.snapshot(store, CLAIM)
    assert store.usage_reads == [(CLAIM, contract)]
    assert task["search_budget"] == record["search_budget"]
    assert task["policy"]["model_usage"] == ranked_usage

    usage = task["recorded_model_usage"]
    assert usage["contract_sha256"] == contract
    assert usage["total"] == {
        "recorded_attempts": 2,
        "input_tokens": {"reported_total": 9, "reported_attempts": 2, "unknown_attempts": 0},
        "output_tokens": {"reported_total": 0, "reported_attempts": 1, "unknown_attempts": 1},
        "cost_usd": {"reported_total": "0.012345678901", "reported_attempts": 1, "unknown_attempts": 1},
        "model_identity": {"reported": 1, "requested_fallback": 0, "unknown": 1},
    }
    assert usage["proving"]["recorded_attempts"] == 1
    other, = usage["other_roles"].values()
    assert other["recorded_attempts"] == 1
    assert other["input_tokens"]["reported_total"] == 0
    assert other["cost_usd"] == {"reported_total": None, "reported_attempts": 0, "unknown_attempts": 1}


def test_empty_and_unfrozen_usage_are_distinct(proof_context):
    store, record, _ = proof_context
    empty = tasks.snapshot(store, CLAIM)
    assert empty["search_budget"] is None
    usage = empty["recorded_model_usage"]
    assert usage["total"] == usage["proving"]
    assert usage["total"]["recorded_attempts"] == 0 and usage["other_roles"] == {}
    assert usage["total"]["input_tokens"] == {"reported_total": None, "reported_attempts": 0, "unknown_attempts": 0}

    del record["details"]["contract_sha256"]
    record["scope"]["proof_ready"] = False
    store.usage_reads.clear()
    assert tasks.snapshot(store, CLAIM)["recorded_model_usage"] is None
    assert store.usage_reads == []


def test_proof_task_displays_the_durable_worker_lease(proof_context):
    store, _, _ = proof_context
    store.policy = {**_policy(), "running": True}
    task = tasks.snapshot(store, CLAIM)
    assert task["state"] == "running" and task["can_stop"] and not task["can_start"]
    store.policy["running"] = False
    assert tasks.snapshot(store, CLAIM)["state"] == "authorized"


def test_start_signs_only_the_shown_scope_and_reuses_the_recorded_approval(monkeypatch, proof_context):
    store, _, document = proof_context
    changes = []

    def propose(specification, *, store):
        changes.append(("proposal", specification, store))
        return _policy()

    def approve(identifier, signature, actor, reason, *, store):
        changes.append(("approval", identifier, signature, actor, reason, store))
        store.policy = _policy()

    monkeypatch.setattr(tasks.research_progress, "propose", propose)
    monkeypatch.setattr(tasks.research_progress, "approve", approve)
    assert tasks.start(store, document) == {"policy_id": str(POLICY)}
    assert changes == [
        ("proposal", {"packet_id": str(PACKET), "lean_statement_id": str(STATEMENT), "metric": "exact-closure",
                      "actions": ["lean"], "lean_model_rounds": 0}, store),
        ("approval", POLICY, DIGEST, "Trellin local researcher", document["reason"], store),
    ]
    assert tasks.start(store, document) == {"policy_id": str(POLICY)}
    assert [item[0] for item in changes] == ["proposal", "approval", "proposal"]
    assert store.roles == ("scheduler", "verifier")
    assert store.usage_reads == [(CLAIM, DIGEST)]


def test_invalid_or_changed_scope_and_public_model_are_rejected(proof_context):
    store, record, document = proof_context
    with pytest.raises(tasks.ProofTaskError, match="proof_task.invalid"):
        tasks.start(store, {**document, "model_rounds": True})
    with pytest.raises(tasks.ProofTaskError, match="proof_task.invalid"):
        tasks.start(store, {**document, "actor": "Caller-supplied name"})
    with pytest.raises(tasks.ProofTaskError, match="proof_task.local_unavailable"):
        tasks.start(store, {**document, "model_rounds": 1})
    store.policy = _policy(rounds=1)
    with pytest.raises(tasks.ProofTaskError, match="proof_task.policy_conflict"):
        tasks.start(store, document)
    store.basis_digest = "b" * 64
    with pytest.raises(tasks.ProofTaskError, match="proof_task.stale"):
        tasks.start(store, document)
    record["details"]["lean"]["check_ready"] = False
    assert tasks.snapshot(store, CLAIM)["blocker"] == "proof_task.lean_unconfirmed"
    assert store.roles is None


def test_local_model_rounds_require_and_retain_the_exact_profile(monkeypatch, proof_context):
    store, record, document = proof_context
    private = {"config_sha256": "c" * 64, "model": "checked-local-profile"}
    record["details"]["sensitivity"] = "restricted"
    monkeypatch.setattr(tasks, "configured_local_model", lambda sensitivity: private if sensitivity == "restricted" else None)
    proposed = []

    def propose(specification, *, store):
        assert specification["lean_model_scope"] == "local" and specification["lean_model_rounds"] == 2
        proposed.append(specification)
        return _policy(rounds=2)

    monkeypatch.setattr(tasks.research_progress, "propose", propose)
    monkeypatch.setattr(tasks.research_progress, "approve", lambda *_args, **_kwargs: None)
    assert tasks.start(store, {**document, "model_rounds": 2}) == {"policy_id": str(POLICY)}
    assert store.roles == ("scheduler", "verifier", "agent")

    store.policy = {**_policy(rounds=2), "private_model": {"config_sha256": "d" * 64, "model": "old-local-profile"}}
    with pytest.raises(tasks.ProofTaskError, match="proof_task.local_unavailable"):
        tasks.start(store, {**document, "model_rounds": 2})
    assert len(proposed) == 1


@pytest.mark.parametrize("settings", [
    {"route_parallelism": 2}, {"route_stall_limit": 1},
    {"route_parallelism": True, "route_stall_limit": 2}, {"route_parallelism": 3, "route_stall_limit": 1},
    {"route_parallelism": 2, "route_stall_limit": 0}, {"route_parallelism": 2, "route_stall_limit": True},
    {"route_parallelism": 2, "route_stall_limit": 1, "confirm_external": True, "public_model": PUBLIC_MODEL},
])
def test_local_routes_reject_unbound_or_over_budget_changes(proof_context, settings):
    store, _, document = proof_context
    with pytest.raises(tasks.ProofTaskError, match="proof_task.invalid"):
        tasks.start(store, {**document, "model_rounds": 2, **settings})
    assert store.roles is None


def test_parallel_resume_rejects_a_different_stall_limit(monkeypatch, proof_context):
    store, record, document = proof_context
    identity = {"config_sha256": "b" * 64}
    record["details"]["sensitivity"] = "restricted"
    monkeypatch.setattr(tasks, "configured_local_model", lambda sensitivity: identity)
    store.policy = {**_policy(2), "private_model": identity, "route_parallelism": 2, "route_stall_limit": 1}
    with pytest.raises(tasks.ProofTaskError, match="proof_task.policy_conflict"):
        tasks.start(store, {**document, "model_rounds": 2, "route_parallelism": 2, "route_stall_limit": 3})
    assert store.roles is None


def test_stop_checks_claim_policy_and_never_confuses_verified_with_adopted(monkeypatch, proof_context):
    store, record, _ = proof_context
    store.policy = _policy()
    command = {"claim_id": str(CLAIM), "policy_id": str(POLICY), "reason": "Pause this proof."}
    stops = []
    monkeypatch.setattr(tasks.research_progress, "stop", lambda *args, **kwargs: stops.append((args, kwargs)))
    with pytest.raises(tasks.ProofTaskError, match="proof_task.stale"):
        tasks.stop(store, {**command, "policy_id": str(PACKET)})
    assert tasks.stop(store, command) == {"policy_id": str(POLICY)}
    assert stops == [((POLICY, command["reason"]), {"store": store})]
    assert store.usage_reads == [(CLAIM, DIGEST)]

    store.receipt = {"id": ITEM, "review_status": "pending", "kind": "lean"}
    assert tasks.snapshot(store, CLAIM)["state"] == "verified"
    assert tasks.snapshot(store, CLAIM)["adopted"] is False
    with pytest.raises(tasks.ProofTaskError, match="proof_task.stale"):
        tasks.stop(store, command)
    record["conclusion"] = {"reference": {"evidence_id": str(ITEM)}}
    store.receipt["review_status"] = "approved"
    assert tasks.snapshot(store, CLAIM)["adopted"] is True


def _public_command(document):
    return {**document, "model_rounds": 2, "confirm_external": True,
            "public_model": {"id": PUBLIC_MODEL["id"], "fingerprint": PUBLIC_MODEL["fingerprint"]}}


def test_public_model_policy_signs_the_exact_chosen_connection(monkeypatch, proof_context):
    store, _, document = proof_context
    monkeypatch.setattr(tasks, "_public_model_identity", lambda identity: PUBLIC_MODEL if identity == PUBLIC_MODEL["id"] else None)
    changes = []

    def propose(specification, *, store, public_model):
        assert public_model == PUBLIC_MODEL
        assert specification["lean_model_rounds"] == 2 and "lean_model_scope" not in specification
        changes.append("propose")
        return _policy(rounds=2)

    def approve(identifier, signature, actor, reason, *, store):
        changes.append("approve")
        store.policy = {**_policy(rounds=2), "public_model": PUBLIC_MODEL}

    monkeypatch.setattr(tasks.research_progress, "propose", propose)
    monkeypatch.setattr(tasks.research_progress, "approve", approve)
    command = _public_command(document)
    assert tasks.start(store, command) == {"policy_id": str(POLICY)}
    assert store.roles == ("scheduler", "verifier", "agent")
    assert tasks.snapshot(store, CLAIM)["policy"]["public_model"] == PUBLIC_MODEL
    assert tasks.start(store, command) == {"policy_id": str(POLICY)}
    assert changes == ["propose", "approve", "propose"]
    monkeypatch.setattr(tasks, "_public_model_identity", lambda _identity: None)
    assert tasks.snapshot(store, CLAIM)["blocker"] == "proof_task.external_unavailable"
    with pytest.raises(tasks.ProofTaskError, match="proof_task.external_unavailable"):
        tasks.start(store, command)


@pytest.mark.parametrize("change", ["old_schema", "private", "unconfirmed", "stale_connection", "restricted_basis"])
def test_public_dispatch_denial_writes_no_approval(monkeypatch, proof_context, change):
    store, record, document = proof_context
    command = _public_command(document)
    monkeypatch.setattr(tasks, "_public_model_identity", lambda _identity: PUBLIC_MODEL)
    monkeypatch.setattr(tasks.research_progress, "approve", lambda *args, **kwargs: pytest.fail("Unexpected approval"))

    def propose(*args, **kwargs):
        if change == "restricted_basis":
            raise DatabaseOperationError("human", "23514", "A premise is not public.", retryable=False)
        pytest.fail("Unexpected proposal")

    monkeypatch.setattr(tasks.research_progress, "propose", propose)
    expected = "external_unavailable"
    if change == "old_schema":
        store.external_schema = False
    elif change == "private":
        record["details"]["sensitivity"] = "restricted"
        monkeypatch.setattr(tasks, "configured_local_model", lambda _: None)
    elif change == "unconfirmed":
        command["confirm_external"] = False
        expected = "invalid"
    elif change == "stale_connection":
        command["public_model"]["fingerprint"] = "f" * 64
    else:
        expected = "public_release_required"
    with pytest.raises(tasks.ProofTaskError, match=f"proof_task.{expected}"):
        tasks.start(store, command)


def test_connected_worker_never_falls_back_when_connection_or_policy_changes(monkeypatch):
    selected = SimpleNamespace(private=False, provider=PUBLIC_MODEL["provider"], model=PUBLIC_MODEL["model"])

    class Registry:
        live = PUBLIC_MODEL

        def identity(self, identifier):
            assert identifier == PUBLIC_MODEL["id"]
            return self.live

        def resolve(self, identifier):
            return selected, self.identity(identifier)

        @contextmanager
        def use(self, identifier):
            yield self.resolve(identifier)

    registry = Registry()
    claimed = SimpleNamespace(active=True)
    claimed.is_active = lambda: claimed.active
    monkeypatch.setattr(connections, "Registry", lambda: registry)
    config, continue_work, use = tasks.research_progress._public_model_author(PUBLIC_MODEL, claimed)
    assert config() is selected
    assert continue_work()
    with use() as dispatch:
        assert dispatch is selected
    claimed.active = False
    assert not continue_work()
    with pytest.raises(ValueError, match="no longer active"), use():
        pytest.fail("Stopped policy sent a request")
    claimed.active = True
    registry.live = {**PUBLIC_MODEL, "fingerprint": "f" * 64}
    assert not continue_work()
    with pytest.raises(ValueError, match="connection is unavailable"), use():
        pytest.fail("Changed connection sent a request")
