# SPDX-License-Identifier: Apache-2.0
"""Verify Agent eligibility preview against disposable PostgreSQL offers, budgets, and recorded outcomes (#374)."""

from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.policy import project_budget
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import workbench_research_issues as issues
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_agent_work import CLAIM, FINISH, REVIEW, SUBMIT, spec, value
from tests.postgres.test_workbench_routes import _request


pytestmark = pytest.mark.postgres


def _config(*, model="gpt-5-mini", private=False):
    return SimpleNamespace(
        provider="openai",
        model=model,
        family="openai",
        private=private,
        base_url="https://api.openai.com/v1",
        adapter_factory=None,
        binary=None,
        timeout_seconds=60,
        max_output_tokens=2000,
    )


def test_workbench_eligibility_preview_with_postgres_budget_and_outcomes(tmp_path, monkeypatch):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace = paths.initialize_workspace(tmp_path / "elig-project")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<!doctype html><title>Trellin</title>", encoding="utf-8")
    monkeypatch.setenv("RM_WORKBENCH_APP_DIR", str(app_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins, paths.use_workspace(workspace, strict=True):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            bind_workspace(workspace)

            offer_id = str(uuid4())
            with Store() as store:
                store.transaction("human", lambda: issues.offer(store, {
                    "offer_id": offer_id,
                    "direction": {
                        "title": "Verify lemma scope",
                        "question": "Does the bound hold for all finite n?",
                        "deliverable": "Checked derivation",
                        "acceptance_criteria": "All assumptions explicit",
                        "required_capabilities": ["verification.lean", "work.read"],
                    },
                }, lambda _: None))

            conn_ok, conn_capped = str(uuid4()), str(uuid4())
            cfg_ok = _config(model="prover-ok")
            cfg_capped = _config(model="prover-capped")
            fp_ok, fp_capped = "a" * 64, "b" * 64

            registry = SimpleNamespace(
                list=lambda: [
                    {"id": conn_ok, "status": "connected", "fingerprint": fp_ok},
                    {"id": conn_capped, "status": "connected", "fingerprint": fp_capped},
                ],
                resolve=lambda cid: {
                    conn_ok: (cfg_ok, {"id": conn_ok, "fingerprint": fp_ok}),
                    conn_capped: (cfg_capped, {"id": conn_capped, "fingerprint": fp_capped}),
                }[cid],
            )

            agent_experienced = str(uuid4())
            agent_new = str(uuid4())
            agent_over_budget = str(uuid4())

            # Record one accepted Agent work delivery for agent_experienced so it ranks first.
            with (
                psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
                psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
            ):
                task_id, worker_id = uuid4(), uuid4()
                task_spec = Jsonb({**spec().obj, "agent_id": agent_experienced})
                value(human, SUBMIT, task_id, task_spec)
                value(scheduler, CLAIM, worker_id, 30)
                value(scheduler, FINISH, task_id, 1, worker_id, "e" * 64, None)
                value(human, REVIEW, task_id, uuid4(), "e" * 64, "accept", "Verified")

                # Set a monthly budget cap ($0.01) and tariff ($0.05) on cfg_capped so it fails budget.exhausted.
                route_identity = project_budget.route(cfg_capped)
                route_capped = fingerprint(route_identity)
                human.execute("SELECT rm.set_project_model_limit(%s,%s,%s)", (10_000, "researcher", "cap"))
                human.execute(
                    "SELECT rm.set_project_model_tariff(%s,%s,%s,%s,%s,%s,%s)",
                    (route_capped, Jsonb(route_identity), 50_000, 65536, 4200, "researcher", "expensive"),
                )

            server = WorkbenchServer(workspace)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                server.connections = registry
                for aid, cid, name in (
                    (agent_new, conn_ok, "Prover A"),
                    (agent_experienced, conn_ok, "Prover B"),
                    (agent_over_budget, conn_capped, "Prover C"),
                ):
                    server.team_agents.save({
                        "id": aid, "revision": 0, "connection_id": cid,
                        "name": name, "description": "", "avatar": "spark",
                        "instructions": "Prove carefully.", "starters": [],
                        "capabilities": ["verification.lean", "work.read"],
                    }, registry)

                body = _request(
                    server,
                    "POST",
                    "/api/research-issues/eligibility",
                    body={"offer_id": offer_id},
                )
                assert body["execution_authorized"] is False
                assert body["open_reason_code"] is None
                assert [row["agent_id"] for row in body["eligible"]] == [agent_experienced, agent_new]
                assert body["eligible"][0]["preference"]["recorded_accepted_outcomes"] == 1
                assert "preference.recorded_outcomes" in body["eligible"][0]["reason_codes"]
                assert [row["agent_id"] for row in body["ineligible"]] == [agent_over_budget]
                assert body["ineligible"][0]["reason_codes"] == ["budget.exhausted"]
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
