# SPDX-License-Identifier: Apache-2.0
"""Verify deterministic Agent eligibility, reason codes, preference ordering, and privacy boundaries (#374)."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.models import local_ollama
from research_multiplier.models.connections import ConnectionError
from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_agent_eligibility as eligibility
from research_multiplier.workflows.workbench_agents import AgentProfileError, AgentProfiles


pytestmark = pytest.mark.offline


def _config(*, provider="openai", model="gpt-5-mini", private=False, base_url="https://api.openai.com/v1",
            adapter_factory=None, binary=None):
    return SimpleNamespace(
        provider=provider,
        model=model,
        family=provider,
        private=private,
        base_url=base_url,
        adapter_factory=adapter_factory,
        binary=binary,
        timeout_seconds=60,
        max_output_tokens=2000,
    )


def _local_config(model="qwen3:local"):
    return _config(provider="ollama-native", model=model, private=True, base_url=local_ollama.URL)


def _offer(capabilities, *, inputs=(), secret_marker="SECRET_PRIVATE_DIRECTION_TEXT"):
    return {
        "id": str(uuid4()),
        "direction": {
            "title": f"Private Title {secret_marker}",
            "question": f"Private Question {secret_marker}",
            "deliverable": f"Private Deliverable {secret_marker}",
            "acceptance_criteria": f"Private Criteria {secret_marker}",
            "required_capabilities": list(capabilities),
            "claim_id": None,
            "proof_note": None,
        },
        "inputs": list(inputs),
    }


def _profile(agent_id, connection_id, *, name="Researcher Agent", revision=1, capabilities=None, tools=None,
             workspace_id=None):
    record = {
        "id": agent_id,
        "revision": revision,
        "connection_id": connection_id,
        "name": name,
        "description": "",
        "avatar": "compass",
        "instructions": "Work carefully.",
        "starters": [],
    }
    if capabilities is not None:
        record["capabilities"] = list(capabilities)
    if tools is not None:
        record["tools"] = list(tools)
    if workspace_id is not None:
        record["workspace_id"] = workspace_id
    return record


def _conn(conn_id, *, status="connected", fp="a" * 64):
    return {"id": conn_id, "status": status, "fingerprint": fp}


def test_two_directions_and_agents_match_deterministically_with_reason_codes():
    workspace_id = str(uuid4())
    conn_lean, conn_lit = str(uuid4()), str(uuid4())
    lean_agent, lit_agent = str(uuid4()), str(uuid4())

    connections = [_conn(conn_lean, fp="1" * 64), _conn(conn_lit, fp="2" * 64)]
    configs = {
        conn_lean: (_config(model="prover-1"), {"id": conn_lean, "fingerprint": "1" * 64}),
        conn_lit: (_config(model="reader-1"), {"id": conn_lit, "fingerprint": "2" * 64}),
    }
    profiles = [
        _profile(lean_agent, conn_lean, name="Lean Prover", capabilities=["verification.lean", "work.read"]),
        _profile(lit_agent, conn_lit, name="Literature Scout", capabilities=["literature.search", "work.read"]),
    ]

    lean_offer = _offer(["verification.lean", "work.read"])
    lit_offer = _offer(["literature.search", "work.read"])

    lean_result = eligibility.resolve_offer_eligibility(
        workspace_id, lean_offer, profiles, connections=connections, resolve_config=configs.__getitem__,
    )
    assert lean_result["execution_authorized"] is False
    assert lean_result["open_reason_code"] is None
    assert [row["agent_id"] for row in lean_result["eligible"]] == [lean_agent]
    assert "capability.matched" in lean_result["eligible"][0]["reason_codes"]
    assert "preference.explicit_capabilities" in lean_result["eligible"][0]["reason_codes"]
    assert [row["agent_id"] for row in lean_result["ineligible"]] == [lit_agent]
    assert lean_result["ineligible"][0]["reason_codes"] == ["capability.unsupported"]
    assert lean_result["ineligible"][0]["missing_capabilities"] == ["verification.lean"]

    lit_result = eligibility.resolve_offer_eligibility(
        workspace_id, lit_offer, profiles, connections=connections, resolve_config=configs.__getitem__,
    )
    assert lit_result["execution_authorized"] is False
    assert [row["agent_id"] for row in lit_result["eligible"]] == [lit_agent]
    assert [row["agent_id"] for row in lit_result["ineligible"]] == [lean_agent]
    assert lit_result["ineligible"][0]["missing_capabilities"] == ["literature.search"]


def test_shared_model_and_shared_name_resolve_by_stable_identity_and_preferences():
    workspace_id = str(uuid4())
    shared_conn = str(uuid4())
    id_a, id_b, id_c = sorted([str(uuid4()), str(uuid4()), str(uuid4())])

    connections = [_conn(shared_conn, fp="3" * 64)]
    configs = {shared_conn: (_config(model="shared-model"), {"id": shared_conn, "fingerprint": "3" * 64})}
    # All three share the exact same connection/model AND exact same display name.
    profiles = [
        _profile(id_c, shared_conn, name="Same Name", revision=3),  # default capabilities
        _profile(id_b, shared_conn, name="Same Name", revision=2, capabilities=["research.draft", "work.read"]),
        _profile(id_a, shared_conn, name="Same Name", revision=5, capabilities=["research.draft", "work.read"]),
    ]
    offer = _offer(["research.draft"])

    result = eligibility.resolve_offer_eligibility(
        workspace_id,
        offer,
        profiles,
        connections=connections,
        resolve_config=configs.__getitem__,
        outcome_counts={id_b: 4, id_a: 1, id_c: 10},
    )
    # Explicit capability match beats default-only profile even with more historical outcomes;
    # among explicit matches, higher recorded accepted outcomes ranks id_b ahead of id_a.
    assert [row["agent_id"] for row in result["eligible"]] == [id_b, id_a, id_c]
    assert [row["agent_revision"] for row in result["eligible"]] == [2, 5, 3]
    assert "preference.recorded_outcomes" in result["eligible"][0]["reason_codes"]

    # Tie-breaker when preference signals are identical uses stable agent_id.
    tied = eligibility.resolve_offer_eligibility(
        workspace_id, offer, profiles, connections=connections, resolve_config=configs.__getitem__,
    )
    assert [row["agent_id"] for row in tied["eligible"]] == [id_a, id_b, id_c]


def test_hard_checks_unavailable_runtime_denied_scope_and_exhausted_budget():
    workspace_id = str(uuid4())
    conn_failed = str(uuid4())
    conn_cli = str(uuid4())
    conn_cloud = str(uuid4())
    conn_local = str(uuid4())

    connections = [
        _conn(conn_failed, status="failed", fp="4" * 64),
        _conn(conn_cli, status="connected", fp="5" * 64),
        _conn(conn_cloud, status="connected", fp="6" * 64),
        _conn(conn_local, status="connected", fp="7" * 64),
    ]
    configs = {
        conn_cli: (_config(provider="codex-cli", model="gpt-5-codex"), {"id": conn_cli, "fingerprint": "5" * 64}),
        conn_cloud: (_config(provider="openai", model="gpt-5"), {"id": conn_cloud, "fingerprint": "6" * 64}),
        conn_local: (_local_config(), {"id": conn_local, "fingerprint": "7" * 64}),
    }

    a_failed, a_cli, a_cloud, a_local = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
    profiles = [
        _profile(a_failed, conn_failed, name="Failed Conn"),
        _profile(a_cli, conn_cli, name="CLI Agent"),
        _profile(a_cloud, conn_cloud, name="Cloud Agent", capabilities=["work.read", "input-content.read"]),
        _profile(a_local, conn_local, name="Local Agent"),
    ]

    # 1. Local source content requested with pinned input: only local Ollama agent passes;
    # cloud profile declaring input-content.read STILL fails context.local_only_required.
    pin = {"source_id": workspace_id, "reference_id": str(uuid4()), "sha256": "a" * 64}
    local_offer = _offer(["work.read", "input-content.read"], inputs=[pin])
    res_local = eligibility.resolve_offer_eligibility(
        workspace_id, local_offer, profiles, connections=connections, resolve_config=configs.__getitem__,
    )
    by_id = {row["agent_id"]: row for row in res_local["eligible"] + res_local["ineligible"]}
    assert by_id[a_local]["eligible"] is True
    assert by_id[a_failed]["reason_codes"] == ["runtime.connection_unavailable"]
    assert "runtime.hard_limit_unavailable" in by_id[a_cli]["reason_codes"]
    assert by_id[a_cloud]["eligible"] is False
    assert "context.local_only_required" in by_id[a_cloud]["reason_codes"]

    # 2. Denied external scope blocks cloud agent while keeping local agent eligible.
    plain_offer = _offer(["work.read"])
    res_no_ext = eligibility.resolve_offer_eligibility(
        workspace_id, plain_offer, [profiles[2], profiles[3]],
        connections=connections, resolve_config=configs.__getitem__, allow_external=False,
    )
    assert [row["agent_id"] for row in res_no_ext["eligible"]] == [a_local]
    assert res_no_ext["ineligible"][0]["agent_id"] == a_cloud
    assert "context.external_denied" in res_no_ext["ineligible"][0]["reason_codes"]

    # 3. Exhausted budget blocks the route and sets open_reason_code when no agent remains.
    res_budget = eligibility.resolve_offer_eligibility(
        workspace_id, plain_offer, [profiles[3]],
        connections=connections, resolve_config=configs.__getitem__,
        budget_exceeded=lambda _route_sha: True,
        outcome_counts={a_local: 99},  # Preference never overrides hard budget failure.
    )
    assert res_budget["eligible"] == []
    assert res_budget["open_reason_code"] == "budget.exhausted"
    assert res_budget["ineligible"][0]["reason_codes"] == ["budget.exhausted"]


def test_claim_revalidation_privacy_boundary_and_stale_revision():
    workspace_id = str(uuid4())
    other_workspace = str(uuid4())
    conn_id = str(uuid4())
    agent_id = str(uuid4())
    secret = "TOP_SECRET_CONJECTURE_98765"

    connections = [_conn(conn_id, fp="8" * 64)]
    configs = {conn_id: (_config(), {"id": conn_id, "fingerprint": "8" * 64})}
    profiles = [_profile(agent_id, conn_id, name="Verifier", revision=4, capabilities=["work.read"])]
    offer = _offer(["verification.lean"], secret_marker=secret)

    # Ineligible agent check must never expose private issue content.
    denied = eligibility.check_agent_eligibility(
        workspace_id, offer, agent_id, profiles,
        connections=connections, resolve_config=configs.__getitem__,
        expected_revision=4, scheduler_available=True,
    )
    assert denied["eligible"] is False
    assert denied["execution_authorized"] is False
    assert denied["reason_codes"] == ["capability.unsupported"]
    assert secret not in repr(denied)

    # Cross-workspace caller is rejected with identity.workspace_denied.
    cross_ws = eligibility.check_agent_eligibility(
        workspace_id, offer, agent_id, profiles,
        connections=connections, resolve_config=configs.__getitem__,
        caller_workspace_id=other_workspace, scheduler_available=True,
    )
    assert cross_ws["eligible"] is False
    assert cross_ws["reason_codes"] == ["identity.workspace_denied"]
    assert secret not in repr(cross_ws)

    # Stale profile revision and unavailable scheduler fail hard checks.
    stale = eligibility.check_agent_eligibility(
        workspace_id, _offer(["work.read"]), agent_id, profiles,
        connections=connections, resolve_config=configs.__getitem__,
        expected_revision=3, require_scheduler=True, scheduler_available=False,
    )
    assert stale["eligible"] is False
    assert "profile.stale_revision" in stale["reason_codes"]
    assert "runtime.scheduler_unavailable" in stale["reason_codes"]


def test_preview_does_not_invoke_provider_and_handles_connection_errors(monkeypatch):
    def _forbid(*_args, **_kwargs):
        raise AssertionError("Eligibility resolution must never invoke a model provider.")

    monkeypatch.setattr("research_multiplier.model_adapters.complete_structured", _forbid)

    workspace_id = str(uuid4())
    conn_id = str(uuid4())
    agent_id = str(uuid4())

    def _broken_resolve(_cid):
        raise ConnectionError("unavailable")

    result = eligibility.resolve_offer_eligibility(
        workspace_id,
        _offer(["work.read"]),
        [_profile(agent_id, conn_id, name="Broken")],
        connections=[_conn(conn_id, fp="9" * 64)],
        resolve_config=_broken_resolve,
    )
    assert result["eligible"] == []
    assert result["open_reason_code"] == "runtime.connection_unavailable"
    assert result["execution_authorized"] is False


def test_agent_profiles_optional_capabilities_and_tools_backward_compatible(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "ws")
    store = AgentProfiles(workspace, settings_file=tmp_path / "agents.sqlite3")
    conn_id = str(uuid4())
    registry = SimpleNamespace(list=lambda: [_conn(conn_id, fp="f" * 64)])

    # Legacy payload without capabilities/tools keeps exact legacy shape.
    plain_id = str(uuid4())
    saved_plain = store.save({
        "id": plain_id, "revision": 0, "connection_id": conn_id,
        "name": "Plain Agent", "description": "Baseline", "avatar": "book",
        "instructions": "Follow rules.", "starters": [],
    }, registry)
    assert "capabilities" not in saved_plain
    assert "tools" not in saved_plain
    assert store.get(plain_id) == saved_plain

    # Structured capabilities and tools are validated, sorted, and persisted.
    spec_id = str(uuid4())
    saved_spec = store.save({
        "id": spec_id, "revision": 0, "connection_id": conn_id,
        "name": "Lean Specialist", "description": "Proves lemmas", "avatar": "spark",
        "instructions": "Prove carefully.", "starters": [],
        "capabilities": ["work.read", "verification.lean"],
        "tools": ["read_work", "lean_check"],
    }, registry)
    assert saved_spec["capabilities"] == ["verification.lean", "work.read"]
    assert saved_spec["tools"] == ["lean_check", "read_work"]
    assert store.get(spec_id) == saved_spec

    # Invalid capability/tool IDs are rejected.
    with pytest.raises(AgentProfileError, match="team_agents.invalid"):
        store.save({
            "id": str(uuid4()), "revision": 0, "connection_id": conn_id,
            "name": "Bad Cap", "description": "", "avatar": "book",
            "instructions": "", "starters": [],
            "capabilities": ["Invalid Capability!"],
        }, registry)
