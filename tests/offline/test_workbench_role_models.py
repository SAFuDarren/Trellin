# SPDX-License-Identifier: Apache-2.0
"""Verify per-role model selection, D4 cloud authorization, defaults, and two-model workflow attempts (#359)."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_role_models as role_models


pytestmark = pytest.mark.offline


def _config(*, provider="openai", model="gpt-5-mini", private=False):
    return SimpleNamespace(
        provider=provider,
        model=model,
        family=provider,
        private=private,
        base_url="http://127.0.0.1:11434" if private else "https://api.openai.com/v1",
        adapter_factory=None,
        binary=None,
    )


def _registry(entries, *, grants=None):
    grant_map = grants or {}
    return SimpleNamespace(
        list=lambda: [
            {"id": cid, "status": status, "fingerprint": fp}
            for cid, (_, status, fp) in entries.items()
        ],
        resolve=lambda cid: (entries[cid][0], {"id": cid, "fingerprint": entries[cid][2]}),
        intake_grants=lambda _ws: dict(grant_map),
    )


def test_defaults_leave_existing_tasks_unchanged(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "default-ws")
    settings_file = tmp_path / "role-models.sqlite3"
    fallback = _config(provider="ollama-native", model="default-local:local", private=True)
    registry = _registry({})

    store = role_models.RoleModels(workspace, settings_file=settings_file)
    assert store.read(registry) == {
        "roles": {"planning": None, "proving": None, "checking": None},
        "revision": 0,
        "authorized_connections": [],
    }
    for role in role_models.ROLES:
        resolved = role_models.resolve_role_config(
            workspace, role, fallback_config=fallback, registry=registry, settings_file=settings_file,
        )
        assert resolved is fallback


def test_two_model_connections_planning_and_proving_record_distinct_models(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "two-models-ws")
    settings_file = tmp_path / "role-models.sqlite3"
    conn_plan, conn_prove = str(uuid4()), str(uuid4())
    cfg_plan = _config(provider="anthropic", model="claude-planner", private=False)
    cfg_prove = _config(provider="ollama-native", model="qwen-prover:local", private=True)
    fallback = _config(provider="ollama-native", model="fallback:local", private=True)
    registry = _registry(
        {
            conn_plan: (cfg_plan, "connected", "1" * 64),
            conn_prove: (cfg_prove, "connected", "2" * 64),
        },
        grants={conn_plan: "grant-sha"},
    )

    store = role_models.RoleModels(workspace, settings_file=settings_file)
    saved = store.save(
        {
            "revision": 0,
            "roles": {"planning": conn_plan, "proving": conn_prove, "checking": None},
        },
        registry,
    )
    assert saved["revision"] == 1
    assert saved["roles"] == {"planning": conn_plan, "proving": conn_prove, "checking": None}

    recorded_attempts = []

    def invoke(config):
        if config.model == "claude-planner":
            return SimpleNamespace(
                model_id="claude-planner-2026",
                input_tokens=400,
                output_tokens=150,
                cost_usd="0.0125",
                output={"plan": ["step-1"]},
            )
        return SimpleNamespace(
            model_id="qwen-prover:local",
            input_tokens=220,
            output_tokens=90,
            cost_usd=None,  # Local provider reports calls only (no USD cost).
            output={"action": "proof"},
        )

    plan_attempt = role_models.run_role_step(
        workspace, "planning", fallback_config=fallback, registry=registry, invoke=invoke, settings_file=settings_file,
    )
    prove_attempt = role_models.run_role_step(
        workspace, "proving", fallback_config=fallback, registry=registry, invoke=invoke, settings_file=settings_file,
    )
    check_attempt = role_models.run_role_step(
        workspace, "checking", fallback_config=fallback, registry=registry, invoke=invoke, settings_file=settings_file,
    )
    recorded_attempts.extend([plan_attempt, prove_attempt, check_attempt])

    assert plan_attempt["role"] == "planning"
    assert plan_attempt["model_provider"] == "anthropic"
    assert plan_attempt["model_id"] == "claude-planner-2026"
    assert plan_attempt["cost_usd"] == "0.0125"

    assert prove_attempt["role"] == "proving"
    assert prove_attempt["model_provider"] == "ollama-native"
    assert prove_attempt["model_id"] == "qwen-prover:local"
    assert prove_attempt["cost_usd"] is None

    # Unset checking role falls back to task's current fallback_config unchanged.
    assert check_attempt["role"] == "checking"
    assert check_attempt["model_provider"] == fallback.provider
    assert len(recorded_attempts) == 3


def test_cloud_authorization_and_optimistic_conflict(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "cloud-auth-ws")
    settings_file = tmp_path / "role-models.sqlite3"
    conn_cloud = str(uuid4())
    cfg_cloud = _config(provider="openai", model="gpt-5", private=False)
    fallback = _config(provider="ollama-native", model="local:local", private=True)
    registry = _registry({conn_cloud: (cfg_cloud, "connected", "3" * 64)})

    store = role_models.RoleModels(workspace, settings_file=settings_file)
    # Without project grant or confirm_external=True, saving a cloud model is refused (D4).
    with pytest.raises(role_models.RoleModelError, match="role_models.cloud_authorization_required"):
        store.save({"revision": 0, "roles": {"planning": conn_cloud, "proving": None, "checking": None}}, registry)

    saved = store.save(
        {
            "revision": 0,
            "roles": {"planning": conn_cloud, "proving": None, "checking": None},
            "confirm_external": True,
        },
        registry,
    )
    assert saved["revision"] == 1

    # Stale revision fails with role_models.conflict.
    with pytest.raises(role_models.RoleModelError, match="role_models.conflict"):
        store.save({"revision": 0, "roles": {"planning": None, "proving": None, "checking": None}}, registry)

    # Restricted execution (allow_external=False) still blocks external cloud model even when saved.
    with pytest.raises(role_models.RoleModelError, match="role_models.cloud_authorization_required"):
        role_models.resolve_role_config(
            workspace,
            "planning",
            fallback_config=fallback,
            registry=registry,
            allow_external=False,
            settings_file=settings_file,
        )
