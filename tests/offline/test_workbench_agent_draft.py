"""Offline tests for AI-assisted Agent drafting, outgoing approval, and skills integration (#300)."""

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_agents, workbench_skills


class _FakeRegistry:
    def __init__(self, connections):
        self._connections = connections

    def list(self):
        return list(self._connections)


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    ws = tmp_path / "ws-draft"
    paths.initialize_workspace(ws)
    return workbench_agents.AgentProfiles(ws), workbench_skills.SkillsLibrary(ws)


def test_ai_draft_requires_explicit_approval_for_external_connection_and_integrates_skills(tmp_path, monkeypatch):
    agents, skills = _setup(tmp_path, monkeypatch)
    ext_conn = "11111111-1111-4111-8111-111111111111"
    registry = _FakeRegistry(
        [
            {
                "id": ext_conn,
                "provider": "openai",
                "model": "gpt-6",
                "locality": "cloud",
                "status": "connected",
                "fingerprint": "fp-1",
            }
        ]
    )

    # Install a skill in #250 workspace library so draft marks it as installed
    skills.save(
        {
            "name": "Lean Search",
            "slug": "lean-search",
            "description": "Search Mathlib and local lemmas.",
            "body": "# Lean Search\nSearch lemmas before writing proofs.",
            "source_type": "manual",
            "source_ref": "manual",
        }
    )

    preview = agents.draft_preview(
        {
            "goal": "Prove convergence lemmas in Lean and verify subgoals.",
            "constraints": "Never use sorry; cite exact lemma names.",
            "connection_id": ext_conn,
            "locale": "en",
        },
        registry,
    )["preview"]

    assert preview["external"] is True
    assert preview["requires_approval"] is True
    assert len(preview["payload_sha256"]) == 64

    # Without explicit approval -> rejected
    with pytest.raises(workbench_agents.AgentProfileError, match="team_agents.approval_required"):
        agents.draft_profile(
            {
                "goal": "Prove convergence lemmas in Lean and verify subgoals.",
                "constraints": "Never use sorry; cite exact lemma names.",
                "connection_id": ext_conn,
                "locale": "en",
                "payload_sha256": preview["payload_sha256"],
                "approved": False,
            },
            registry,
            skills_library=skills,
        )

    # Tampered digest -> conflict
    with pytest.raises(workbench_agents.AgentProfileError, match="team_agents.conflict"):
        agents.draft_profile(
            {
                "goal": "Prove convergence lemmas in Lean and verify subgoals.",
                "constraints": "Never use sorry; cite exact lemma names.",
                "connection_id": ext_conn,
                "locale": "en",
                "payload_sha256": "0" * 64,
                "approved": True,
            },
            registry,
            skills_library=skills,
        )

    # Approved -> returns editable draft with installed skill recognized and ZERO agents saved
    draft = agents.draft_profile(
        {
            "goal": "Prove convergence lemmas in Lean and verify subgoals.",
            "constraints": "Never use sorry; cite exact lemma names.",
            "connection_id": ext_conn,
            "locale": "en",
            "payload_sha256": preview["payload_sha256"],
            "approved": True,
        },
        registry,
        skills_library=skills,
    )["draft"]

    assert draft["avatar"] == "spark"
    assert "Never use sorry" in draft["instructions"]
    assert len(draft["starters"]) == 2
    by_id = {s["id"]: s for s in draft["suggested_skills"]}
    assert by_id["lean-search"]["availability"] == "installed"
    assert agents.list() == []


def test_ai_draft_chinese_locale_and_unavailable_connection(tmp_path, monkeypatch):
    agents, skills = _setup(tmp_path, monkeypatch)
    local_conn = "22222222-2222-4222-8222-222222222222"
    offline_conn = "33333333-3333-4333-8333-333333333333"
    registry = _FakeRegistry(
        [
            {
                "id": local_conn,
                "provider": "ollama",
                "model": "qwen-local",
                "locality": "local",
                "status": "connected",
                "fingerprint": "fp-local",
            },
            {
                "id": offline_conn,
                "provider": "openai",
                "model": "gpt-6",
                "status": "error",
                "fingerprint": "",
            },
        ]
    )

    with pytest.raises(workbench_agents.AgentProfileError, match="team_agents.connection_unavailable"):
        agents.draft_preview(
            {"goal": "审阅论文假设", "connection_id": offline_conn, "locale": "zh-CN"},
            registry,
        )

    preview = agents.draft_preview(
        {
            "goal": "独立审阅数学证明并检查假设边界",
            "constraints": "结论先行",
            "connection_id": local_conn,
            "locale": "zh-CN",
        },
        registry,
    )["preview"]
    assert preview["external"] is False
    assert preview["requires_approval"] is False

    draft = agents.draft_profile(
        {
            "goal": "独立审阅数学证明并检查假设边界",
            "constraints": "结论先行",
            "connection_id": local_conn,
            "locale": "zh-CN",
            "payload_sha256": preview["payload_sha256"],
            "approved": False,
        },
        registry,
        skills_library=skills,
    )["draft"]
    assert draft["avatar"] == "compass"
    assert "结论先行" in draft["instructions"]
