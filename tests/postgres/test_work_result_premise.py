# SPDX-License-Identifier: Apache-2.0
"""Exercise a synthetic, independently reviewed delivery through the signed-in Workbench."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from uuid import uuid4

import pytest

from research_multiplier import model_adapters
from research_multiplier.storage import paths, project_archive
from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import workbench_premises as premises
from tests._native_db import disposable_database, project_logins
from tests.offline.test_work_result_premise import DOCUMENT
from tests.postgres.test_workbench_batch_reads import project
from tests.postgres.test_workbench_routes import ACTOR, REASON, _approved_statement, _request
from tests.postgres.test_workbench_squad_runs import approve, fixture_roles, fixture_workbench, preview_run, propose_run, wait_run


pytestmark = pytest.mark.postgres
_PREVIEW = "/api/work-results/scope-premise-preview?run="
_DECIDE = "/api/work-results/scope-premise-decision"


def _transport(monkeypatch, approved_goals):
    seen = []

    def reply(endpoint, payload, headers, timeout):
        task = json.loads(payload["messages"][1]["content"])
        stage = task["stage"]
        body = json.dumps(DOCUMENT) if task["work"]["question"] != "Plain prose?" else DOCUMENT["wording"]
        output = {"summary": "Synthetic delivery", "body": body}
        if stage == "review" and "An explained abstention" not in payload["messages"][0]["content"]:
            assert task["deliveries"][-1]["delivery"]["body"] == body
            output.update(body="Independently reviewed the exact delivery.", decision="accept")
        system = payload["messages"][0]["content"]
        if "Propose at most one hypothesis" in system:
            fields = {key: value for key, value in DOCUMENT.items() if key not in ("type", "version")}
            if stage == "execute":
                fields["wording"] = "The comparison uses two objects."
            else:
                assert task["deliveries"][-1]["delivery"]["decision"] == "return"
            output = {"summary": "A hypothesis for the selected goal", "premise": fields}
            if task["work"]["question"] == "Is there enough evidence?":
                output = {"summary": "Insufficient evidence", "premise": None, "reason": "No comparison was supplied."}
        if "An explained abstention" in system:
            previous = task["deliveries"][-1]["delivery"]
            assert previous["kind"] == "draft"
            if task["work"]["question"] == "Is there enough evidence?":
                assert previous["body"].endswith("No comparison was supplied.")
                verdict = "accept"
            else:
                reviewed = json.loads(previous["body"])
                assert reviewed["type"] == DOCUMENT["type"] and reviewed["version"] == 1
                verdict = "return" if stage == "review" else "accept"
                if verdict == "accept":
                    assert reviewed == DOCUMENT
            output = {"summary": "Review of the delivered hypothesis", "body": "Checked the stated scope.", "decision": verdict}
        assert "scope_target" not in task and "source_files" not in task
        if "Propose at most one hypothesis" in system or "An explained abstention" in system:
            assert set(task) == {"stage", "work", "input_pins", "role_instructions", "deliveries", "goal_statement"}
            assert task["goal_statement"] == approved_goals[task["work"]["question"]]
        else:
            assert "goal_statement" not in task
        seen.append(stage)
        return {"id": "fixture", "model": payload["model"], "choices": [
            {"message": {"content": json.dumps(output)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 8}}

    monkeypatch.setattr(model_adapters, "post_json", reply)
    return seen


def _finish(server, direction, pins=()):
    run = approve(server, inputs=pins, direction=direction)["run_id"]
    wait_run(server, run, lambda row: row["state"] == "completed")
    return run


def test_reviewed_premise_and_scope_edge_are_exact_and_replayable(tmp_path, monkeypatch):
    approved_goals = {}
    calls = _transport(monkeypatch, approved_goals)
    roles, registry = fixture_roles("http://127.0.0.1:1")
    with project(tmp_path, monkeypatch) as (workspace, logins):
        user_file = workspace / "inputs" / "unchanged-example.txt"
        user_file.write_text("Original synthetic notes.\n")
        original_bytes = user_file.read_bytes()
        pin = {"reference_id": str(uuid4()), "sha256": "a" * 64}
        observations = {"source_id": str(paths.workspace_id(workspace)), "revision": str(uuid4()),
                        "status": "available", "files": [{**pin, "status": "unchanged"}]}
        with paths.use_workspace(workspace, strict=True):
            claim, _ = _approved_statement()
            other, _ = _approved_statement(title="Unrelated layout", sensitivity="public")
        frozen = "/api/graph?claim=" + claim
        with fixture_workbench(workspace, roles, registry, observations=observations) as server:
            layout = _request(server, "POST", "/api/project-canvas", body={"action": "move", "id": other, "x": 17, "y": 54})
            graph = _request(server, "GET", frozen)
            direction = {"claim_id": claim, "question": "What is the proposed scope premise?"}
            note_draft = {"claim_id": claim, "node_id": "goal:" + claim, "expected_revision": None,
                          "text": "Which hypothesis should we consider for this goal?"}
            saved = _request(server, "POST", "/api/proof-drafts", body=note_draft)["draft"]
            note = {"claim_id": claim, "node_id": note_draft["node_id"], "draft_revision": saved["revision"]}
            mode = "scope_premise_v1"
            document, consent = preview_run(server, inputs=[pin], direction={"proof_note": note}, output=mode)
            target = consent["plan"]["scope_target"]
            assert consent["plan"]["output"] == mode and target["claim_id"] == claim
            assert target["frame_sha256"] == graph["claim"]["premise_review"]["frame_sha256"]
            assert "source_directory" not in consent["plan"] and "scope_target" not in consent["outgoing"]
            exact_goal = {"wording": "Zero is equal to itself.", "lean": "(0 : Nat) = 0"}
            assert consent["plan"]["goal_statement"] == consent["outgoing"]["goal_statement"] == exact_goal
            assert consent["outgoing"]["goal_statement"] == graph["claim"]["premise_review"]["target"]
            approved_goals[note_draft["text"]] = consent["outgoing"]["goal_statement"]
            route = "/api/squad-runs"
            real_scope = premises.work_scope
            for field in ("wording", "lean"):
                with monkeypatch.context() as changed:
                    def changed_scope(store, direction):
                        return {**real_scope(store, direction), "goal_statement": {**exact_goal, field: "Changed."}}
                    changed.setattr(premises, "work_scope", changed_scope)
                    _request(server, "POST", route + "/approve", body=document, status=409)
            assert calls == []
            ordinary = {key: value for key, value in document.items() if key != "output"}
            _request(server, "POST", route + "/approve", body=ordinary, status=409)
            assert calls == []
            approved = _request(server, "POST", route + "/approve", body=document)["run"]
            assert approved["plan"] == consent["plan"]
            run = approved["id"]
            terminal = wait_run(server, run, lambda row: row["state"] == "completed")
            assert [step["stage"] for step in terminal["steps"]] == ["execute", "review", "rework", "review-rework"]
            assert _request(server, "POST", route + "/approve", body=document)["run"]["id"] == run
            _request(server, "POST", route + "/approve", body=ordinary, status=409)
            assert calls == ["execute", "review", "rework", "review-rework"]
            alternate = {**note_draft, "claim_id": other, "node_id": "goal:" + other}
            first = _request(server, "POST", "/api/proof-drafts", body=alternate)["draft"]
            outdated, _ = preview_run(server, output=mode, direction={"proof_note": {
                "claim_id": other, "node_id": alternate["node_id"], "draft_revision": first["revision"],
            }})
            _request(server, "POST", "/api/proof-drafts", body={**alternate, "expected_revision": first["revision"],
                                                                "text": "A revised question."})
            _request(server, "POST", route + "/approve", body=outdated, status=409)
            assert _request(server, "GET", route + "?offer=" + outdated["offer_id"])["runs"] == []
            abstain, zero = preview_run(server, output=mode, direction={**direction, "question": "Is there enough evidence?"})
            assert zero["plan"]["scope_target"] == target and zero["outgoing"]["input_pins"] == []
            assert zero["outgoing"]["goal_statement"] == zero["plan"]["goal_statement"] == exact_goal
            approved_goals["Is there enough evidence?"] = zero["outgoing"]["goal_statement"]
            _request(server, "POST", route + "/approve", body=abstain)
            wait_run(server, abstain["run_id"], lambda row: row["state"] == "completed")
            assert _request(server, "GET", _PREVIEW + abstain["run_id"])["proposal_sha256"] is None
            non_goal = next(node["id"] for node in graph["nodes"] if node["kind"] == "hypothesis")
            unrelated_note = _request(server, "POST", "/api/proof-drafts", body={**note_draft, "node_id": non_goal})["draft"]
            unrelated = propose_run(server, direction={"proof_note": {
                **note, "node_id": non_goal, "draft_revision": unrelated_note["revision"],
            }})
            _request(server, "POST", route + "/preview", body={**unrelated, "output": mode}, status=409)
            unbound_request = {**propose_run(server), "output": mode}
            _request(server, "POST", route + "/preview", body=unbound_request, status=409)
            _request(server, "POST", route + "/preview", body={**unbound_request, "source_mode": "direct"}, status=400)

            other_run = _finish(server, direction, [pin])
            plain = _finish(server, {**direction, "question": "Plain prose?"})
            unbound = _finish(server, {"question": "Which scope?"})
            assert _request(server, "GET", _PREVIEW + plain)["placement"]["reason"] == "structured_scope_premise_required"
            assert _request(server, "GET", _PREVIEW + unbound)["placement"]["reason"] == "offer_claim_unbound"
            _request(server, "GET", _PREVIEW + run, headers={"X-RM-Session": ""}, status=403)
            preview = _request(server, "GET", _PREVIEW + run)
            assert preview["formal_verification"] == preview["adoption"] == "not_recorded"
            assert preview["decision"] is None and preview["placement"]["status"] == "candidate"
            assert preview["proposal"]["relation"]["source"].endswith(preview["delivery"]["delivery_sha256"])
            proposal = preview["proposal"]
            assert proposal["basis"]["proof_note"] == note
            assert proposal["basis"]["delivery"]["task_id"] == terminal["steps"][-2]["task_id"]
            assert proposal["basis"]["accepting_review"]["task_id"] == terminal["steps"][-1]["task_id"]
            assert proposal["statement"]["lean"] == DOCUMENT["lean"]
            assert proposal["basis"]["inputs"] == [{**pin, "source_id": observations["source_id"]}]
            assert proposal["basis"]["delivery"] == preview["delivery"]
            assert proposal["basis"]["accepting_review"] == preview["accepting_review"]
            assert proposal["target"]["frame_sha256"] == graph["claim"]["premise_review"]["frame_sha256"]
            assert proposal["target"]["node_id"] == "goal:" + claim
            assert _request(server, "GET", frozen) == graph
            assert _request(server, "GET", "/api/project-canvas") == layout
            body = {"run_id": run, "proposal_sha256": preview["proposal_sha256"], "decision": "revise", "reason": REASON}
            _request(server, "POST", _DECIDE, body={**body, "run_id": other_run}, status=409)
            observations["files"][0]["sha256"] = "b" * 64
            assert _request(server, "GET", _PREVIEW + run)["proposal_sha256"] is None
            _request(server, "POST", _DECIDE, body=body, status=409)
            observations["files"][0]["sha256"] = pin["sha256"]
            # The live source may already differ while its background observation still matches.
            with monkeypatch.context() as changed:
                changed.setattr(server.source_observer, "verified_inputs", lambda _: {
                    **observations, "files": [{**observations["files"][0], "sha256": "b" * 64}],
                })
                _request(server, "POST", _DECIDE, body=body, status=409)
            with ThreadPoolExecutor(max_workers=2) as pool:
                a, b = pool.map(lambda _: _request(server, "POST", _DECIDE, body=body)["decision"], range(2))
            assert a == b and a["basis"] == proposal and a["proposal_sha256"] == body["proposal_sha256"]
            assert a["revised_claim_id"] != claim
            edge = {"kind": "scope", "source": "item:" + a["version_id"], "target": "goal:" + a["revised_claim_id"]}
            revised = _request(server, "GET", "/api/graph?claim=" + a["revised_claim_id"])
            assert a["relation"] == edge and revised["edges"].count(edge) == 1
            assert _request(server, "GET", frozen)["edges"] == graph["edges"]
            assert _request(server, "GET", "/api/project-canvas") == layout
            _request(server, "POST", _DECIDE, body={**body, "decision": "reject"}, status=409)
            second = _request(server, "GET", _PREVIEW + other_run)
            dismiss = {**body, "run_id": other_run, "proposal_sha256": second["proposal_sha256"], "decision": "reject"}
            rejected = _request(server, "POST", _DECIDE, body=dismiss)["decision"]
            assert rejected["decision"] == "reject" and "relation" not in rejected
            assert _request(server, "POST", _DECIDE, body=dismiss)["decision"] == rejected

        with fixture_workbench(workspace, observations=observations) as reopened:
            assert _request(reopened, "GET", _PREVIEW + run)["decision"] == a
            observations["files"][0]["sha256"] = "b" * 64
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", claim, ACTOR, REASON)
            history = _request(reopened, "GET", _PREVIEW + run)
            assert history["decision"] == a and history["proposal_sha256"] is None
            assert _request(reopened, "POST", _DECIDE, body=body)["decision"] == a
            assert _request(reopened, "GET", "/api/project-canvas") == layout
        from psycopg.conninfo import conninfo_to_dict
        from sqlalchemy.engine import make_url

        archive, restored = tmp_path / "archive", tmp_path / "restored"
        database = conninfo_to_dict(logins["RM_HUMAN_DSN"])["dbname"]
        dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)
        with monkeypatch.context() as env, paths.use_workspace(workspace, strict=True):
            env.setenv("RM_MIGRATION_DSN", dsn)
            project_archive.backup(archive)
        with disposable_database() as destination, monkeypatch.context() as env:
            env.setenv("RM_MIGRATION_DSN", destination)
            project_archive.restore(archive, restored)
            assert paths.workspace_id(restored) != paths.workspace_id(workspace)
            with project_logins(destination) as restored_logins:
                for key, value in restored_logins.items():
                    env.setenv(key, value)
                with fixture_workbench(restored) as server:
                    historical = _request(server, "GET", _PREVIEW + run)
                    assert historical["placement"] == {"status": "historical", "reason": "archived_run"}
                    assert historical["decision"] == a and historical["proposal_sha256"] is None
                    assert _request(server, "GET", _PREVIEW + other_run)["decision"] == rejected
                    _request(server, "POST", _DECIDE, body=body, status=409)
        assert calls == ["execute", "review", "rework", "review-rework"] + ["execute", "review"] * 4
        assert user_file.read_bytes() == original_bytes
    with project(tmp_path / "other", monkeypatch) as (outside, _), fixture_workbench(outside) as server:
        _request(server, "GET", _PREVIEW + run, status=404)
        _request(server, "POST", _DECIDE, body=body, status=404)


def test_older_workspace_without_squad_storage(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch, revision="0085") as (workspace, _), fixture_workbench(workspace) as server:
        run = str(uuid4())
        preview = _request(server, "GET", _PREVIEW + run)
        assert preview["available"] is False and preview["decision"] is None and preview["proposal_sha256"] is None
        assert _request(server, "POST", _DECIDE, status=409, body={
            "run_id": run, "proposal_sha256": "a" * 64, "decision": "reject", "reason": REASON,
        })["error"] == "agentWork.upgrade"
