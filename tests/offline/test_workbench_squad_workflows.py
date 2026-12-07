"""Squad collaboration roles, methodology presets, guidance composition, and proposer drafting."""

from contextlib import contextmanager
import os
import sqlite3
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_agents, workbench_squad_runs, workbench_squads

pytestmark = pytest.mark.offline


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = tmp_path / "settings"
    monkeypatch.setattr(workbench_squads, "settings_directory", lambda: settings)
    monkeypatch.setattr(workbench_agents, "settings_directory", lambda: settings)
    workspace = paths.initialize_workspace(tmp_path / "project")
    squads = workbench_squads.TeamSquads(workspace)
    profiles = workbench_agents.AgentProfiles(workspace)
    connection = {"id": str(uuid4()), "status": "connected", "fingerprint": "b" * 64}
    registry = SimpleNamespace(list=lambda: [connection])
    agents = [
        profiles.save(
            {
                "id": str(uuid4()),
                "revision": 0,
                "name": name,
                "description": "",
                "instructions": f"Base instructions for {name}",
                "starters": [],
                "avatar": "compass",
                "connection_id": connection["id"],
            },
            registry,
        )
        for name in ("Proposer", "Executor", "Reviewer")
    ]
    return SimpleNamespace(
        workspace=workspace,
        settings=settings,
        squads=squads,
        profiles=profiles,
        registry=registry,
        connection=connection,
        proposer=agents[0],
        executor=agents[1],
        reviewer=agents[2],
    )


def test_legacy_sqlite_table_migrates_and_preserves_basic_squad_shape(env):
    db_path = env.settings / "team-squads.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    legacy_id = str(uuid4())
    with sqlite3.connect(db_path) as db:
        db.execute("""
            CREATE TABLE team_squads (
                workspace_id TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
                name TEXT NOT NULL, template_id TEXT NOT NULL, template_version INTEGER NOT NULL,
                executor_id TEXT NOT NULL, reviewer_id TEXT NOT NULL,
                PRIMARY KEY (workspace_id, id), CHECK (executor_id <> reviewer_id)
            )
        """)
        db.execute(
            "INSERT INTO team_squads VALUES (?, ?, 1, 'Legacy team', 'execute-and-review', 1, ?, ?)",
            (env.squads.workspace_id, legacy_id, env.executor["id"], env.reviewer["id"]),
        )
    os.chmod(db_path, 0o600)
    snap = env.squads.snapshot()
    assert snap["squads"] == [{
        "id": legacy_id,
        "revision": 1,
        "name": "Legacy team",
        "template_id": "execute-and-review",
        "template_version": 1,
        "executor_id": env.executor["id"],
        "reviewer_id": env.reviewer["id"],
    }]
    assert len(snap["presets"]) == 4
    assert all(item["builtin"] for item in snap["presets"])


def test_custom_presets_and_workflow_squad_plan_and_composition(env):
    preset_id = str(uuid4())
    saved_preset = env.squads.save_preset({
        "id": preset_id,
        "revision": 0,
        "name": "Explicit boundary checks",
        "summary": "Always list boundary conditions.",
        "proposer_rules": "Include edge-case tests in acceptance criteria.",
        "executor_rules": "Derive explicit penalty terms for violated assumptions.",
        "reviewer_rules": "Reject unverified boundary assumptions.",
    })
    assert saved_preset["revision"] == 1
    assert saved_preset["builtin"] is False

    squad_id = str(uuid4())
    saved_squad = env.squads.save(
        {
            "id": squad_id,
            "revision": 0,
            "name": "Full research workflow",
            "template_id": "execute-and-review",
            "template_version": 1,
            "executor_id": env.executor["id"],
            "reviewer_id": env.reviewer["id"],
            "proposer_id": env.proposer["id"],
            "methodology_preset_id": preset_id,
            "role_guidance": {
                "proposer": "private proposer rule",
                "executor": "private executor rule",
                "reviewer": "private reviewer rule",
            },
            "advancement_policy": "human_gate",
            "promotion_policy": "promote_to_library",
        },
        env.profiles,
    )
    assert saved_squad["revision"] == 1
    assert saved_squad["proposer_id"] == env.proposer["id"]
    assert saved_squad["promotion_policy"] == "promote_to_library"

    offer = {
        "id": str(uuid4()),
        "direction": {"title": "Check bound", "required_capabilities": ["research.draft"]},
        "inputs": [],
    }
    resolved = workbench_squads._resolve(
        env.squads.workspace_id,
        saved_squad,
        offer,
        env.profiles.list(),
        env.registry.list(),
        env.squads.list_presets(),
    )
    plan = resolved["plan"]
    # Raw private guidance text must never enter the stored plan.
    assert "private proposer rule" not in str(plan)
    assert "private executor rule" not in str(plan)
    assert "private reviewer rule" not in str(plan)
    assert plan["workflow"]["proposer"]["agent_id"] == env.proposer["id"]
    assert plan["workflow"]["methodology_preset"]["id"] == preset_id
    assert plan["workflow"]["advancement_policy"] == "human_gate"
    assert plan["workflow"]["promotion_policy"] == "promote_to_library"
    assert len(plan["workflow"]["role_guidance_sha256"]) == 64

    store = SimpleNamespace(workspace_id=UUID(env.squads.workspace_id))
    composed_exec = env.squads.role_instructions(store, UUID(squad_id), "executor", "Base instructions for Executor")
    assert "Base instructions for Executor" in composed_exec
    assert "Explicit boundary checks" in composed_exec
    assert "Derive explicit penalty terms" in composed_exec
    assert "private executor rule" in composed_exec

    # Deleting a custom preset clears references on Squads cleanly.
    env.squads.delete_preset({"id": preset_id})
    reloaded = env.squads.snapshot()
    assert not any(item["id"] == preset_id for item in reloaded["presets"])
    assert "methodology_preset_id" not in reloaded["squads"][0]


def test_propose_issue_uses_proposer_role_and_methodology_preset(env, monkeypatch):
    squad = env.squads.save(
        {
            "id": str(uuid4()),
            "revision": 0,
            "name": "Proposer Squad",
            "template_id": "execute-and-review",
            "template_version": 1,
            "executor_id": env.executor["id"],
            "reviewer_id": env.reviewer["id"],
            "proposer_id": env.proposer["id"],
            "methodology_preset_id": "counterexample-first",
            "role_guidance": {"proposer": "Keep scope testable in under 20 lines."},
        },
        env.profiles,
    )

    fake_config = SimpleNamespace(
        provider="openai",
        private=False,
        adapter_factory=None,
        timeout_seconds=60,
        max_output_tokens=2048,
        model="gpt-test",
        base_url=None,
    )

    class FakeRegistry:
        def resolve(self, connection_id):
            assert connection_id == env.connection["id"]
            return fake_config, {"id": connection_id, "provider": "openai", "model": "gpt-test", "fingerprint": "b" * 64}

        @contextmanager
        def use(self, connection_id):
            yield self.resolve(connection_id)

    captured = {}

    def fake_complete(config, kind, system, outgoing, max_tokens, timeout):
        captured["system"] = system
        captured["outgoing"] = outgoing
        return SimpleNamespace(
            output={
                "title": "Test degenerate mixing regime",
                "question": "Does the bound fail when transition rank drops to 1?",
                "deliverable": "Construct a minimal counterexample or prove stability.",
                "acceptance_criteria": "Explicit 2-state test case verified with exact arithmetic.",
                "rationale": "Checks the boundary case first per preset.",
            }
        )

    monkeypatch.setattr(workbench_squad_runs, "complete_structured", fake_complete)
    fake_agents = SimpleNamespace(
        agents=env.profiles,
        registry=FakeRegistry(),
        _agent=lambda aid: next(a for a in env.profiles.list() if a["id"] == aid),
    )
    runs = workbench_squad_runs.SquadRuns(env.squads, fake_agents, lambda *_: None)
    store = SimpleNamespace(
        workspace_id=UUID(env.squads.workspace_id),
        query=lambda role, sql, *args: [{"id": str(args[1]), "title": "Base theorem", "statement_md": "For all x..."}],
    )
    claim_id = str(uuid4())
    result = runs.propose_issue(
        store,
        {"squad_id": squad["id"], "prompt": "Check if the mixing bound breaks at rank 1", "claim_id": claim_id},
    )
    proposal = result["proposal"]
    assert proposal["title"] == "Test degenerate mixing regime"
    assert proposal["proposer_name"] == "Proposer"
    assert proposal["methodology_preset_id"] == "counterexample-first"
    assert "Counterexample-first verification" in captured["outgoing"]["role_instructions"]
    assert "Keep scope testable in under 20 lines." in captured["outgoing"]["role_instructions"]
    assert captured["outgoing"]["anchor_claim"]["title"] == "Base theorem"
