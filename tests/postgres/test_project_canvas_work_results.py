# SPDX-License-Identifier: Apache-2.0
"""Read contextual Work placements on the project canvas under the launcher's session."""

import os
from uuid import uuid4

import pytest

from research_multiplier.storage import paths, project_archive
from research_multiplier.storage.postgres import Store
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_workbench_batch_reads import project
from tests.postgres.test_workbench_routes import ACTOR, REASON, _approved_statement, _request
from tests.postgres.test_workbench_squad_runs import approve, fixture_roles, fixture_workbench, recorded_provider, wait_run


pytestmark = pytest.mark.postgres
_MAP = "/api/project-canvas/work-results"
_PREVIEW = "/api/work-results/delivery-placement-preview?run="
_DECIDE = "/api/work-results/delivery-placement-decision"


def test_canvas_reconciles_distinct_placements_recheck_reopen_and_archive(tmp_path, monkeypatch):
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import make_url

    with (project(tmp_path, monkeypatch) as (workspace, logins),
          recorded_provider(return_first=False) as (endpoint, _, _)):
        roles, registry = fixture_roles(endpoint)
        origin = str(paths.workspace_id(workspace))
        pin = {"reference_id": str(uuid4()), "sha256": "a" * 64}
        observations = {"source_id": origin, "revision": str(uuid4()), "status": "available",
                        "files": [{**pin, "status": "unchanged"}]}
        with paths.use_workspace(workspace, strict=True):
            claim, _ = _approved_statement(title="Shared target for reviewed outputs")
        signed = {}
        with fixture_workbench(workspace, roles, registry, observations=observations) as server:
            layout = _request(server, "POST", "/api/project-canvas",
                              body={"action": "move", "id": claim, "x": 25, "y": 34})
            for index, disposition in enumerate(("attach", "attach", "dismiss", None)):
                run = approve(server, inputs=[pin], direction={"claim_id": claim, "question": f"Context {index}"})
                wait_run(server, run["run_id"], lambda item: item["state"] == "completed")
                if disposition is not None:
                    preview = _request(server, "GET", _PREVIEW + run["run_id"])
                    body = {"run_id": run["run_id"], "action_id": str(uuid4()), "decision": disposition,
                            "proposal_sha256": preview["proposal_sha256"]}
                    decision = _request(server, "POST", _DECIDE, body=body)["decision"]
                    assert _request(server, "POST", _DECIDE, body=body)["decision"] == decision
                    signed[run["run_id"]] = decision

            result = _request(server, "GET", _MAP)
            assert result["counts"] == {"attached": 2, "dismissed": 1, "supporting": 4, "unplaced": 1}
            assert result["counts"] == _request(server, "GET", "/api/work-results")["counts"]
            attached = [item for item in result["items"] if item["placement"]["status"] == "attached"]
            assert len({item["task_id"] for item in attached}) == 2
            assert len({item["delivery_sha256"] for item in attached}) == 2
            outputs = [_request(server, "GET", "/api/agent-work?task=" + item["task_id"])["task"]["delivery"]
                       for item in attached]
            assert outputs[0] == outputs[1]
            for item in result["items"]:
                assert item["formal_verification"] == item["adoption"] == "not_recorded"
                if "placement_decision" in item:
                    decision = item["placement_decision"]
                    receipt = signed[decision["run_id"]]
                    assert receipt["basis"]["proposal"]["delivery"] == {
                        key: item[key] for key in ("task_id", "generation", "delivery_sha256")
                    }
                    assert receipt["basis"]["proposal"]["basis"]["offer_id"] == item["squad"]["offer_id"]
                    assert decision["target"] == receipt["basis"]["proposal"]["target"]
                    assert decision["target"]["node_id"] == "goal:" + claim
                    assert decision["accepting_review"] == receipt["basis"]["accepting_review"]
                    assert decision["action_id"] == receipt["action_id"] and decision["recorded_at"] == receipt["recorded_at"]
                    assert decision["inputs"] == [{**pin, "source_id": origin}] and item["source_fidelity"] == "ready"
                else:
                    assert item["source_fidelity"] == "not_recorded"
            assert layout == _request(server, "GET", "/api/project-canvas")
            first = _request(server, "GET", _MAP + "?limit=3")
            cursor = first["page"]["next_cursor"]
            page = _request(server, "GET", _MAP + "?limit=3&cursor=" + cursor)
            assert first["items"] + page["items"] == result["items"][:6]
            assert page["counts"] == result["counts"]

        with fixture_workbench(workspace, observations=observations) as reopened:
            assert _request(reopened, "GET", _MAP) == result
            observations["files"][0]["sha256"] = "b" * 64
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", claim, ACTOR, REASON)
            changed = _request(reopened, "GET", _MAP)
            assert changed["counts"] == result["counts"]
            for item in changed["items"]:
                if decision := item.get("placement_decision"):
                    assert item["source_fidelity"] == "needs_recheck" and decision["target_claim_status"] == "archived"
                    assert decision["action_id"] == signed[decision["run_id"]]["action_id"]

        with project(tmp_path / "other", monkeypatch) as (other_workspace, _), fixture_workbench(other_workspace) as other:
            assert _request(other, "GET", _MAP)["items"] == []
            assert _request(other, "GET", _MAP + "?cursor=" + cursor, status=400)["error"] == "results.invalid_cursor"

        archive, restored = tmp_path / "archive", tmp_path / "restored"
        database = conninfo_to_dict(logins["RM_HUMAN_DSN"])["dbname"]
        dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)
        with monkeypatch.context() as env, paths.use_workspace(workspace, strict=True):
            env.setenv("RM_MIGRATION_DSN", dsn)
            project_archive.backup(archive)
        with disposable_database() as destination, monkeypatch.context() as env:
            env.setenv("RM_MIGRATION_DSN", destination)
            project_archive.restore(archive, restored)
            with project_logins(destination) as restored_logins:
                for key, value in restored_logins.items():
                    env.setenv(key, value)
                with fixture_workbench(restored) as server:
                    history = _request(server, "GET", _MAP)
                    assert history["counts"] == {"historical": 8, "unplaced": 0, "supporting": 0}
                    decisions = [item for item in history["items"] if "placement_decision" in item]
                    assert len(decisions) == len(signed)
                    for item in decisions:
                        decision = item["placement_decision"]
                        assert decision["action_id"] == signed[decision["run_id"]]["action_id"]
                        assert item["placement"]["status"] == item["source_fidelity"] == "historical"
                        assert item["archived_workspace_id"] == origin
