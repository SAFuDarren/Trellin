# SPDX-License-Identifier: Apache-2.0
"""Exercise authorized Squad dispatch through the Workbench and a local HTTP model."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.model_adapters import ModelConfig
from research_multiplier.models import connections, local_ollama
from research_multiplier.policy import project_budget
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import credentials, paths, project_archive
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import desktop_library, desktop_source, proof_graph, workbench_squad_runs
from research_multiplier.workflows.agent_work_git import isolated_git_environment
from research_multiplier.workflows.desktop_source_watch import SourceObserver
from tests._native_db import disposable_database, disposable_project_logins, project_logins
from tests.offline.test_model_connections import Secrets
from tests.postgres.test_registered_workbench import _registered_session
from tests.postgres.test_workbench_batch_reads import project
from tests.postgres.test_workbench_routes import ACTOR, REASON, _approved_statement, _request


pytestmark = pytest.mark.postgres
_ROUTE = "/api/squad-runs"
_RESULTS = "/api/work-results/squad-run?run="
_PLACEMENT = "/api/work-results/delivery-placement-preview?run="
_DECISION = "/api/work-results/delivery-placement-decision"
_ATTACHMENTS = "/api/work-results/delivery-attachments?claim="
_WORK_HISTORY = "/api/work-results"
_WORK_DETAIL = _WORK_HISTORY + "/detail?task="


@contextmanager
def recorded_provider(*, disconnect=False, return_first=True, written_body="Recorded response."):
    requests = []
    next_review = Event()

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.path == "/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            task = json.loads(body["messages"][1]["content"])
            stage = task["stage"]
            requests.append((task, body["model"], body["max_tokens"]))
            if stage == "review":
                next_review.set()
            if disconnect:
                self.close_connection = True
                return
            delivery = {"summary": "A synthetic " + stage, "body": "Recorded response."}
            if stage in {"execute", "rework"}:
                delivery["body"] = written_body
            if stage in {"review", "review-rework"}:
                delivery["decision"] = "return" if return_first and stage == "review" else "accept"
            response = json.dumps({
                "id": "fixture-" + stage, "model": body["model"],
                "choices": [{"message": {"content": json.dumps(delivery)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as provider:
        thread = Thread(target=provider.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{provider.server_port}", requests, next_review
        finally:
            provider.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def fixture_roles(endpoint):
    profiles = []
    connections = {}
    for number, role in enumerate(("Executor", "Reviewer"), 1):
        connection_id = str(uuid4())
        config = ModelConfig("openai-compatible", "fixture-" + role.lower(), "fixture", endpoint,
                             max_output_tokens=192, timeout_seconds=10)
        connections[connection_id] = (config, {"id": connection_id, "provider": config.provider,
                                               "model": config.model, "fingerprint": str(number) * 64})
        profiles.append({"id": str(uuid4()), "name": role, "revision": 1,
                         "connection_id": connection_id, "instructions": "Use the synthetic evidence."})
    registry = SimpleNamespace(resolve=connections.__getitem__, use=lambda key: nullcontext(connections[key]),
                               list=lambda: [{**identity, "status": "connected"} for _, identity in connections.values()])
    return SimpleNamespace(list=lambda: profiles), registry


@contextmanager
def fixture_workbench(workspace, roles=None, registry=None, *, after_execute=None, observations=None,
                      observer=None):
    with WorkbenchServer(workspace, port=0) as server:
        if roles is not None:
            server.team_agents = server.agent_work.agents = roles
        if registry is not None:
            server.connections = server.agent_work.registry = registry
        if observations is not None:
            server.source_observer = SimpleNamespace(verified_inputs=lambda _: observations,
                                                     current_snapshot=lambda: observations)
        elif observer is not None:
            server.source_observer = observer
        if after_execute is not None:
            poll = server.squad_runs.poll

            def once(store, worker):
                if after_execute():
                    return None
                return poll(store, worker)

            server.squad_runs.poll = once
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def propose_run(server, *, inputs=(), capabilities=("work.read",), direction=None):
    workspace_id = str(paths.workspace_id(server.workspace))
    direction = {"question": "Does the fixture preserve each receipt?"} if direction is None else direction
    work = _request(server, "POST", f"/api/v1/workspaces/{workspace_id}/research-issues", status=201,
                    headers={"Idempotency-Key": str(uuid4())}, body={"direction": {
                        "title": "Synthetic research Work", "deliverable": "A small comparison.",
                        "acceptance_criteria": "Check the recorded version.", **direction,
                        "required_capabilities": list(capabilities),
                    }, "inputs": list(inputs)})["issue"]["id"]
    return {"run_id": str(uuid4()), "offer_id": work, "squad_id": save_fixture_squad(server)}


def save_fixture_squad(server):
    squad_id = str(uuid4())
    executor, reviewer = server.team_agents.list()
    _request(server, "POST", "/api/team-squads/save", body={
        "id": squad_id, "revision": 0, "name": "Fixture team", "template_id": "execute-and-review",
        "template_version": 1, "executor_id": executor["id"], "reviewer_id": reviewer["id"],
    })
    return squad_id


def preview_run(server, *, inputs=(), capabilities=("work.read",), output=None, direction=None):
    run = propose_run(server, inputs=inputs, capabilities=capabilities, direction=direction)
    if output is not None:
        run["output"] = output
    preview = _request(server, "POST", _ROUTE + "/preview", body=run)
    assert preview["max_calls"] == 4 and preview["max_rework"] == 1
    assert _request(server, "GET", _ROUTE + "?offer=" + run["offer_id"])["runs"] == []
    return {**run, "token": preview["token"], "confirm_external": preview["external"]}, preview


def approve(server, *, inputs=(), direction=None):
    document, preview = preview_run(server, inputs=inputs, direction=direction)
    assert preview["external"] is True
    response = _request(server, "POST", _ROUTE + "/approve", body=document)["run"]
    assert response["id"] == document["run_id"] and response["offer_id"] == document["offer_id"]
    return document


def wait_run(server, identifier, predicate):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _request(server, "GET", _ROUTE + "?run=" + identifier)["run"]
        if predicate(run):
            return run
        sleep(.02)
    pytest.fail("The authorized run did not reach its expected state.")


def _budget_limit(store, cap):
    store.query("human", "SELECT rm.set_project_model_limit(%s,%s,%s)", cap, ACTOR, REASON)


def _budget_tariff(store, config, charge):
    route = project_budget.route(config)
    digest = fingerprint(route)
    store.query("human", "SELECT rm.set_project_model_tariff(%s,%s,%s,%s,%s,%s,%s)",
                digest, store.json(route), charge, 16000000, 4200, ACTOR, REASON)
    return digest


def test_budget_preflight_uses_first_route_and_rechecks_before_approval(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _), recorded_provider() as (endpoint, requests, _):
        roles, registry = fixture_roles(endpoint)
        executor, reviewer = [registry.resolve(role["connection_id"])[0] for role in roles.list()]
        with fixture_workbench(workspace, roles, registry) as server, paths.use_workspace(workspace), Store() as store:
            run = propose_run(server)
            _budget_limit(store, 10)
            _budget_tariff(store, reviewer, 100)
            # No tariff for this executor yet. The reservation enforces the rate envelope at runtime.
            assert _request(server, "POST", _ROUTE + "/preview", body=run)["token"]
            digest = _budget_tariff(store, executor, 5)
            reserve = "SELECT rm.reserve_project_model(%s,'fixture',1,1,true)"
            store.query("human", reserve, digest)

            def evidence():
                row, = store.query("human", """
                    SELECT rm.list_squad_runs(%s) AS runs, rm.list_agent_work() AS tasks,
                           (SELECT count(*) FROM rm.read_workspace_events(%s,0,200)
                            WHERE type = 'squad.changed') AS squad_events,
                           (SELECT count(*) FROM rm.project_model_dispatches) AS dispatches,
                           (SELECT sum(reserved_microusd) FROM rm.project_model_months) AS reserved
                """, run["offer_id"], store.workspace_id)
                return row

            initial = evidence()
            assert initial["dispatches"] == 1 and initial["reserved"] == 5
            assert initial["runs"] == initial["tasks"] == []
            _budget_limit(store, 9)
            exhausted = {"error": "agentWork.project_budget_exhausted"}
            assert _request(server, "POST", _ROUTE + "/preview", body=run, status=409) == exhausted
            _budget_limit(store, 10)
            preview = _request(server, "POST", _ROUTE + "/preview", body=run)
            assert evidence() == initial
            # Another reservation consumes the room that was available at preview time.
            store.query("human", reserve, digest)
            document = {**run, "token": preview["token"], "confirm_external": preview["external"]}
            assert _request(server, "POST", _ROUTE + "/approve", body=document, status=409) == exhausted
            _budget_tariff(store, executor, 0)
            assert _request(server, "POST", _ROUTE + "/preview", body=run)["token"]
            _budget_tariff(store, executor, 5)
            _budget_limit(store, None)
            assert _request(server, "POST", _ROUTE + "/preview", body=run)["token"]
            assert evidence() == {**initial, "dispatches": 2, "reserved": 10}
        assert requests == []


def test_concurrent_approval_replays_after_budget_changes(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _), recorded_provider() as (endpoint, requests, _):
        roles, registry = fixture_roles(endpoint)
        config, _ = registry.resolve(roles.list()[0]["connection_id"])
        with fixture_workbench(workspace, roles, registry, after_execute=lambda: True) as server:
            server.write(_budget_tariff, config, 5)
            server.write(_budget_limit, 5)
            document, _ = preview_run(server)
            with ThreadPoolExecutor(max_workers=1) as pool:
                def hold_approval(store):
                    approved = server.squad_runs.approve(store, document)
                    server.write(_budget_limit, 0)
                    duplicate = pool.submit(_request, server, "POST", _ROUTE + "/approve", body=document)
                    # Keep the first approval uncommitted until the HTTP request actually waits for it.
                    deadline = monotonic() + 5
                    while monotonic() < deadline and not duplicate.done():
                        waiting, = store.query("human", """
                            SELECT EXISTS (SELECT FROM pg_locks held JOIN pg_locks waiter
                                USING (locktype, database, classid, objid, objsubid)
                                WHERE held.locktype = 'advisory' AND held.pid = pg_backend_pid()
                                AND held.granted AND NOT waiter.granted) AS waiting
                        """)
                        if waiting["waiting"]:
                            return approved, duplicate
                        sleep(.02)
                    pytest.fail("Concurrent approval did not wait for the pending run")

                approved, duplicate = server.write(hold_approval)
                assert duplicate.result(timeout=10) == approved
            assert _request(server, "POST", _ROUTE + "/approve", body=document) == approved
            assert _request(server, "GET", _ROUTE + "?offer=" + document["offer_id"])["runs"] == [approved["run"]]
        assert requests == []


def test_squad_dispatches_exact_review_once_and_resumes_on_workbench_reopen(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _), recorded_provider() as (endpoint, requests, review_started):
        roles, registry = fixture_roles(endpoint)
        source = tmp_path / "original.txt"
        original = b"Fixture source contents stay in the selected folder.\n"
        source.write_bytes(original)
        reference, digest = str(uuid4()), sha256(original).hexdigest()
        pin = {"reference_id": reference, "sha256": digest}
        observations = {"source_id": str(paths.workspace_id(workspace)), "revision": str(uuid4()),
                        "status": "available", "files": [{**pin, "status": "unchanged"}]}
        with paths.use_workspace(workspace, strict=True):
            claim_id, _ = _approved_statement(title="Claim linked to Squad Work")
            other_id, _ = _approved_statement(title="Unrelated canvas claim", sensitivity="public")
            with Store() as store:
                graph = proof_graph.snapshot(store, UUID(claim_id), references=False)
                node_id = next(node["id"] for node in graph["nodes"] if node["kind"] == "hypothesis")
                claim, = store.query("human", "SELECT contract_sha256 FROM rm.claims WHERE id = %s", claim_id)
        draft = {"claim_id": claim_id, "node_id": node_id, "expected_revision": None,
                 "text": "Review this exact synthetic assumption."}
        canvas_route = "/api/project-canvas"
        with fixture_workbench(workspace, roles, registry, after_execute=lambda: bool(requests),
                               observations=observations) as server:
            saved = _request(server, "POST", "/api/proof-drafts", body=draft)["draft"]
            note = {"claim_id": claim_id, "node_id": node_id, "draft_revision": saved["revision"]}
            canvas = _request(server, "POST", canvas_route, body={"action": "move", "id": other_id, "x": 12, "y": 34})
            document = approve(server, inputs=[pin], direction={"proof_note": note})
            target_route = _PLACEMENT + document["run_id"]
            prior = wait_run(server, document["run_id"], lambda run: run["stage"] == "review")
            original_receipt = prior["steps"][0]["result_sha256"]
            assert original_receipt and len(requests) == 1
            assert prior["state"] == "ready" and not review_started.is_set()
            pending = _request(server, "GET", _RESULTS + document["run_id"])
            assert pending["run"]["id"] == document["run_id"]
            assert pending["run"]["offer_id"] == document["offer_id"]
            assert pending["final_delivery"] is None and pending["accepting_review"] is None
            item, = pending["items"]
            assert item["delivery_sha256"] == original_receipt and item["squad_stage"] == "execute"
            pending_placement = _request(server, "GET", target_route)
            assert pending_placement["placement"] == {"status": "unresolved", "reason": "reviewed_delivery_unavailable"}
            assert pending_placement["proposal"] is None
            assert pending_placement["proposal_sha256"] is None and "candidate_inputs" not in pending_placement
        with fixture_workbench(workspace, roles, registry, observations=observations) as reopened:
            # No read or mutation triggers the restarted worker.
            assert review_started.wait(10)
            run = wait_run(reopened, document["run_id"], lambda record: record["stage"] == "report")
            assert (run["state"], run["outcome"]) == ("completed", "passed")
            assert _request(reopened, "POST", _ROUTE + "/approve", body=document)["run"] == run
            assert _request(reopened, "GET", _ROUTE + "?offer=" + document["offer_id"])["runs"] == [run]

            projection = _request(reopened, "GET", _RESULTS + document["run_id"])
            execute, returned, new, accepted = projection["items"]
            private_tasks = _request(reopened, "GET", "/api/agent-work")["tasks"]
            workspace_work = f"/api/v1/workspaces/{paths.workspace_id(workspace)}/agent-work"
            public_tasks = _request(reopened, "GET", workspace_work)["items"]
            for private, public in zip(private_tasks, public_tasks, strict=True):
                task_id = private["id"]
                step, = [step for step in run["steps"] if step["task_id"] == task_id]
                origin = {"run_id": run["id"], "stage": step["stage"]}
                assert private == {**public, "squad_run": origin}
                assert "squad_run" not in public
                detail = _request(reopened, "GET", "/api/agent-work?task=" + task_id)["task"]
                public_detail = _request(reopened, "GET", workspace_work + "/" + task_id)["task"]
                assert "squad_run" not in public_detail
                assert detail == {**public_detail, "squad_run": origin}
            assert {row["squad_run"]["stage"] for row in private_tasks} == {"execute", "review", "rework", "review-rework"}
            assert projection["run"]["outcome"] == "passed"
            assert [row["placement"]["status"] for row in projection["items"]] == [
                "historical", "historical", "unplaced", "supporting",
            ]
            assert returned["squad_verdict"] == "return" and accepted["squad_verdict"] == "accept"
            receipt_keys = ("task_id", "generation", "delivery_sha256")
            assert projection["final_delivery"] == {key: new[key] for key in receipt_keys}
            assert projection["accepting_review"] == {key: accepted[key] for key in receipt_keys}
            for later, earlier in zip((returned, new, accepted), (execute, returned, new)):
                assert later["predecessor"] == {key: earlier[key] for key in receipt_keys}
            assert new["review"] is None  # The Squad verdict is not a human adoption.
            assert _request(reopened, "GET", _RESULTS + document["run_id"]) == projection
            placement = _request(reopened, "GET", target_route)
            assert placement["placement"] == {"status": "candidate", "reason": "recorded_proof_note"}
            assert placement["delivery"] == projection["final_delivery"]
            assert placement["accepting_review"] == projection["accepting_review"]
            assert placement["formal_verification"] == placement["adoption"] == "not_recorded"
            assert placement["proposal"] == {
                "kind": "contextual_attachment", "delivery": projection["final_delivery"],
                "target": {"claim_id": claim_id, "node_id": node_id, **claim},
                "basis": {"offer_id": document["offer_id"], "run_id": document["run_id"], "proof_note": note},
            }
            assert placement["candidate_inputs"] == [{**pin, "source_id": observations["source_id"]}]
            assert placement["decision"] is None
            assert _request(reopened, "GET", target_route) == placement
            assert _request(reopened, "GET", canvas_route) == canvas
            adoption = {
                "run_id": document["run_id"], "action_id": str(uuid4()), "decision": "attach",
                "proposal_sha256": placement["proposal_sha256"],
            }
            observations["files"][0]["sha256"] = "0" * 64
            changed = _request(reopened, "GET", target_route)
            assert changed["placement"] == {"status": "needs_recheck", "reason": "input_changed"}
            assert changed["proposal"] is None and changed["delivery"] == placement["delivery"]
            assert changed["proposal_sha256"] is None and "candidate_inputs" not in changed
            assert _request(reopened, "POST", _DECISION, body=adoption, status=409)["error"] == "agentWork.stale"
            observations["files"][0]["sha256"] = digest
            assert _request(reopened, "GET", target_route) == placement
            with paths.use_workspace(workspace, strict=True):
                artifact = paths.object_store() / placement["delivery"]["delivery_sha256"]
                saved_artifact = artifact.with_suffix(".held-by-test")
                artifact.rename(saved_artifact)
                try:
                    missing = _request(reopened, "GET", target_route)
                    assert missing["placement"] == {"status": "unresolved", "reason": "delivery_artifact_unavailable"}
                    assert missing["delivery"] == placement["delivery"] and missing["proposal"] is None
                    assert missing["proposal_sha256"] is None and "candidate_inputs" not in missing
                finally:
                    saved_artifact.rename(artifact)

            # A watcher snapshot can lag a save. Check the selected reference directly before signing.
            observer = reopened.source_observer
            observer.verified_inputs = lambda _: {**observations, "files": [{**pin, "status": "changed", "sha256": "0" * 64}]}
            assert _request(reopened, "POST", _DECISION, body=adoption, status=409)["error"] == "research_issue.input_changed"
            assert _request(reopened, "GET", target_route) == placement
            observer.verified_inputs = lambda _: observations
            _request(reopened, "POST", _DECISION, body=adoption, status=403, headers={"X-RM-Session": "invalid"})
            accepted_placement = _request(reopened, "POST", _DECISION, body=adoption)["decision"]
            assert accepted_placement["basis"]["proposal"] == placement["proposal"]
            assert accepted_placement["basis"]["accepting_review"] == placement["accepting_review"]
            assert accepted_placement["basis"]["inputs"] == placement["candidate_inputs"]
            assert _request(reopened, "POST", _DECISION, body=adoption)["decision"] == accepted_placement
            _request(reopened, "POST", _DECISION, body={**adoption, "decision": "dismiss"}, status=409)
            assert _request(reopened, "GET", canvas_route) == canvas

            task_id = placement["delivery"]["task_id"]
            linked_run = _request(reopened, "GET", _RESULTS + document["run_id"])
            final = next(item for item in linked_run["items"] if item["task_id"] == task_id)
            assert final["placement"] == {"status": "attached", "reason": "recorded_proof_note"}
            receipt = final["placement_decision"]
            assert receipt == {
                "run_id": document["run_id"], "action_id": adoption["action_id"],
                "decision": "attach", "target": placement["proposal"]["target"],
            }
            history = _request(reopened, "GET", _WORK_HISTORY)
            work_row = next(item for item in history["items"] if item["task_id"] == task_id)
            work_detail = _request(reopened, "GET", _WORK_DETAIL + task_id)["item"]
            for display in (work_row, work_detail):
                assert display["placement"] == final["placement"]
                assert display["placement_decision"] == receipt
            assert history["counts"] == {"attached": 1, "historical": 2, "supporting": 1, "unplaced": 0}
            assert _request(reopened, "GET", _WORK_HISTORY + "?limit=1")["counts"] == history["counts"]

        with fixture_workbench(workspace, roles, registry, observations=observations) as restarted:
            assert _request(restarted, "GET", _RESULTS + document["run_id"]) == linked_run
            assert _request(restarted, "GET", _WORK_HISTORY) == history

            attached = _request(restarted, "GET", target_route)
            assert attached["placement"] == {"status": "attached", "reason": "recorded_proof_note"}
            assert attached["decision"] == accepted_placement
            assert attached["proposal"] is None and attached["proposal_sha256"] is None
            assert "candidate_inputs" not in attached
            assert attached["formal_verification"] == attached["adoption"] == "not_recorded"
            assert _request(restarted, "GET", _ATTACHMENTS + claim_id)["items"] == [accepted_placement]
            assert _request(restarted, "GET", _ATTACHMENTS + other_id)["items"] == []
            observations["files"][0]["sha256"] = "0" * 64
            changed = _request(restarted, "GET", target_route)
            assert changed["placement"] == {"status": "needs_recheck", "reason": "input_changed"}
            assert changed["decision"] == accepted_placement
            observations["files"][0]["sha256"] = digest
            _request(restarted, "POST", "/api/proof-drafts", body={
                **draft, "expected_revision": saved["revision"], "text": "A later draft of the synthetic assumption.",
            })
            revised = _request(restarted, "GET", target_route)
            assert revised["placement"] == {"status": "needs_recheck", "reason": "proof_note_changed"}
            assert revised["proposal"] is None and revised["decision"] == accepted_placement
            assert revised["proposal_sha256"] is None and "candidate_inputs" not in revised
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", claim_id, ACTOR, REASON)
            withdrawn = _request(restarted, "GET", target_route)
            assert withdrawn["placement"] == {"status": "historical", "reason": "claim_archived"}
            assert withdrawn["delivery"] == placement["delivery"] and withdrawn["proposal"] is None

            assert withdrawn["decision"] == accepted_placement
            assert _request(restarted, "POST", _DECISION, body=adoption)["decision"] == accepted_placement
            assert _request(restarted, "GET", _ATTACHMENTS + claim_id)["items"] == [accepted_placement]

        assert source.read_bytes() == original
        assert original.decode().strip() not in json.dumps(requests)
        stages = [step["stage"] for step in run["steps"]]
        assert stages == [task["stage"] for task, _, _ in requests] == ["execute", "review", "rework", "review-rework"]
        assert [step["verdict"] for step in run["steps"]] == [None, "return", None, "accept"]
        assert run["steps"][0]["result_sha256"] == original_receipt
        assert len({step["task_id"] for step in run["steps"]}) == 4
        assert [model for _, model, _ in requests] == ["fixture-executor", "fixture-reviewer"] * 2
        assert all(cap == 192 for _, _, cap in requests)
        for step, previous, (task, _, _) in zip(run["steps"][1:], run["steps"], requests[1:]):
            assert step["predecessor_id"] == previous["task_id"]
            assert step["predecessor_sha256"] == previous["result_sha256"] == task["deliveries"][-1]["receipt_sha256"]
            assert step["usage"]["request_id"] == "fixture-" + step["stage"]


def test_reviewed_claim_dependency_preview_is_read_only_and_rechecks_both_endpoints(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _):
        with paths.use_workspace(workspace, strict=True), Store() as store:
            dependent, _ = _approved_statement()
            required, _ = _approved_statement(title="Prerequisite", sensitivity="public")
            required_hash = store.frozen(required)["contract_sha256"]
            dependent_hash = store.frozen(dependent)["contract_sha256"]
        pin = {"reference_id": str(uuid4()), "sha256": "b" * 64}
        observations = {"source_id": str(paths.workspace_id(workspace)), "revision": str(uuid4()),
                        "status": "available", "files": [{**pin, "status": "unchanged"}]}
        envelope = {"type": "trellin.claim-dependency", "version": 1,
                    "prerequisite": {"claim_id": required, "contract_sha256": required_hash},
                    "reason": "The bound claim uses the prerequisite's conclusion."}
        body = json.dumps(envelope)
        with recorded_provider(written_body=body) as (endpoint, calls, _):
            roles, registry = fixture_roles(endpoint)
            with fixture_workbench(workspace, roles, registry, observations=observations) as server:
                layout = _request(server, "POST", "/api/project-canvas",
                                  body={"action": "move", "id": required, "x": 91, "y": 42})
                approved = approve(server, inputs=[pin], direction={
                    "claim_id": dependent, "question": "Which prerequisite should we consider?",
                    "acceptance_criteria": "Return the exact justified dependency as a JSON draft: " + body})
                run = approved["run_id"]
                wait_run(server, run, lambda item: item["state"] == "completed")
                assert [entry[0]["stage"] for entry in calls] == ["execute", "review", "rework", "review-rework"]
                _request(server, "GET", _PLACEMENT + run, headers={"X-RM-Session": ""}, status=403)
                state = _request(server, "GET", _PLACEMENT + run)
                relation = state["relation_preview"]
                assert relation["status"] == "proposed" and relation["kind"] == "depends_on"
                assert relation["reason"] == envelope["reason"]
                assert relation["dependent"] == {"claim_id": dependent, "contract_sha256": dependent_hash,
                                                  "node_id": "goal:" + dependent}
                assert relation["prerequisite"] == {**envelope["prerequisite"], "node_id": "goal:" + required}
                assert relation["basis"] == {
                    "workspace_id": observations["source_id"], "offer_id": approved["offer_id"], "run_id": run,
                    "inputs": [{**pin, "source_id": observations["source_id"]}], "proof_note": None,
                    "delivery": state["delivery"], "accepting_review": state["accepting_review"]}
                assert state["proposal"]["kind"] == "contextual_attachment" and state["decision"] is None
                assert state["formal_verification"] == state["adoption"] == "not_recorded"
                assert _request(server, "GET", "/api/project-canvas") == layout
                observations["files"][0]["sha256"] = "c" * 64
                assert "relation_preview" not in _request(server, "GET", _PLACEMENT + run)
                observations["files"][0]["sha256"] = pin["sha256"]
                # A contextual decision has its own basis and signs only the attachment.
                signed = _request(server, "POST", _DECISION, body={
                    "run_id": run, "action_id": str(uuid4()), "decision": "attach",
                    "proposal_sha256": state["proposal_sha256"]})["decision"]
                assert signed["basis"]["proposal"] == state["proposal"]
        with fixture_workbench(workspace, observations=observations) as reopened:
            restored = _request(reopened, "GET", _PLACEMENT + run)
            assert restored["relation_preview"] == relation and restored["decision"] == signed
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", required, ACTOR, REASON)
            withdrawn = _request(reopened, "GET", _PLACEMENT + run)
            assert "relation_preview" not in withdrawn
            assert withdrawn["decision"] == signed and withdrawn["delivery"] == state["delivery"]
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.restore_claim(%s,%s,%s)", required, ACTOR, REASON)
            assert _request(reopened, "GET", _PLACEMENT + run)["relation_preview"] == relation
            # Model an already recorded dependency in the disposable fixture.
            import psycopg
            with psycopg.connect(_fixture_admin_dsn()) as owner:
                owner.execute("INSERT INTO rm.claim_edges (source_id, target_id, kind) VALUES (%s,%s,'depends_on')",
                              (dependent, required))
            assert "relation_preview" not in _request(reopened, "GET", _PLACEMENT + run)
    with project(tmp_path / "other", monkeypatch) as (unrelated, _), fixture_workbench(unrelated) as server:
        _request(server, "GET", _PLACEMENT + run, status=404)


def test_delivery_placement_upgrade_isolates_and_pages_recorded_decisions(tmp_path, monkeypatch):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import make_url

    from research_multiplier.storage.migrate import upgrade

    with (project(tmp_path, monkeypatch, revision="0088") as (workspace, logins),
          recorded_provider(return_first=False) as (endpoint, requests, _)):
        roles, registry = fixture_roles(endpoint)
        with paths.use_workspace(workspace, strict=True):
            claim_id, _ = _approved_statement(title="Frozen statement for several deliveries")
            other_id, _ = _approved_statement(title="Another frozen statement", sensitivity="public")
        with fixture_workbench(workspace, roles, registry) as server:
            runs = [approve(server, direction={"claim_id": claim_id, "question": f"Research context {index}"})
                    for index in range(3)]
            for row in runs:
                wait_run(server, row["run_id"], lambda run: run["state"] == "completed")
            old_preview = _request(server, "GET", _PLACEMENT + runs[0]["run_id"])
            assert old_preview["placement"]["status"] == "candidate"
            assert "proposal_sha256" not in old_preview
            assert "candidate_inputs" not in old_preview
            assert _request(server, "GET", _ATTACHMENTS + claim_id)["available"] is False
            initial = {"run_id": runs[0]["run_id"], "action_id": str(uuid4()), "decision": "attach",
                       "proposal_sha256": "0" * 64}
            assert _request(server, "POST", _DECISION, body=initial, status=409)["error"] == "agentWork.upgrade"

        database = conninfo_to_dict(logins["RM_HUMAN_DSN"])["dbname"]
        dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)
        upgrade(dsn, "0089")
        with fixture_workbench(workspace, roles, registry) as server:
            first = _request(server, "GET", _PLACEMENT + runs[0]["run_id"])
            assert first["proposal"] == old_preview["proposal"]
            assert first["candidate_inputs"] == []
            assert first["proposal"]["target"]["node_id"] == "goal:" + claim_id
            assert _request(server, "POST", _DECISION, body=initial, status=409)["error"] == "agentWork.stale"
            first_body = {**initial, "proposal_sha256": first["proposal_sha256"]}
            for role in ("AGENT", "SCHEDULER", "VERIFIER"):
                with psycopg.connect(logins[f"RM_{role}_DSN"], autocommit=True) as connection:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        connection.execute("SELECT rm.record_work_result_placement(%s,%s,%s,%s)", (
                            first_body["run_id"], first_body["action_id"], "attach", first["proposal_sha256"],
                        ))
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        connection.execute("SELECT * FROM rm.list_work_result_attachments(%s,NULL,NULL,1)", (claim_id,))
            with ThreadPoolExecutor(max_workers=2) as pool:
                replayed = list(pool.map(lambda _: _request(server, "POST", _DECISION, body=first_body), range(2)))
            assert replayed[0] == replayed[1]

            later = []
            for row, disposition in zip(runs[1:], ("attach", "dismiss"), strict=True):
                route = _PLACEMENT + row["run_id"]
                preview = _request(server, "GET", route)
                body = {"run_id": row["run_id"], "action_id": str(uuid4()), "decision": disposition,
                        "proposal_sha256": preview["proposal_sha256"]}
                result = _request(server, "POST", _DECISION, body=body)["decision"]
                assert _request(server, "GET", route)["decision"] == result
                assert _request(server, "GET", route)["placement"]["status"] == (
                    "attached" if disposition == "attach" else "dismissed"
                )
                later.append(result)
            page = _request(server, "GET", _ATTACHMENTS + claim_id + "&limit=1")
            assert page["items"] == [later[0]]
            cursor = page["page"]["next_cursor"]
            second = _request(server, "GET", _ATTACHMENTS + claim_id + "&limit=1&cursor=" + cursor)
            assert second["items"] == [replayed[0]["decision"]]
            assert second["page"] == {"limit": 1, "has_more": False, "next_cursor": None}
            _request(server, "GET", _ATTACHMENTS + other_id + "&cursor=" + cursor, status=400)
            assert len(requests) == 6
            old_history = _request(server, "GET", _WORK_HISTORY)
            assert old_history["counts"] == {"unplaced": 3, "supporting": 3}

        upgrade(dsn)
        with fixture_workbench(workspace, roles, registry) as server:
            counts = {"attached": 2, "dismissed": 1, "unplaced": 0, "supporting": 3}
            history = _request(server, "GET", _WORK_HISTORY + "?limit=2")
            assert history["counts"] == counts and history["page"]["has_more"]
            assert _request(server, "GET", _WORK_HISTORY + "?cursor=" + history["page"]["next_cursor"])["counts"] == counts
            decisions = (replayed[0]["decision"], *later)
            for decision in decisions:
                task_id = decision["basis"]["proposal"]["delivery"]["task_id"]
                detail = _request(server, "GET", _WORK_DETAIL + task_id)["item"]
                expected = "attached" if decision["decision"] == "attach" else "dismissed"
                assert detail["placement"]["status"] == expected
                assert detail["placement_decision"]["action_id"] == decision["action_id"]

            for role in ("AGENT", "SCHEDULER", "VERIFIER"):
                with psycopg.connect(logins[f"RM_{role}_DSN"], autocommit=True) as connection:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        connection.execute("SELECT rm.read_work_result_task_placement(%s)", (task_id,))
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        connection.execute("SELECT rm.read_work_result_linked_page(NULL,NULL,1)")

        archive, restored = tmp_path / "archive", tmp_path / "restored"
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
                    lookup = _request(server, "GET", _PLACEMENT + runs[0]["run_id"])
                    assert lookup["placement"] == {"status": "historical", "reason": "archived_run"}
                    assert lookup["decision"] == replayed[0]["decision"]
                    history = _request(server, "GET", _WORK_HISTORY)
                    assert history["counts"] == {"historical": 6, "unplaced": 0, "supporting": 0}
                    detail = _request(server, "GET", _WORK_DETAIL + lookup["delivery"]["task_id"])["item"]
                    assert detail["placement"] == {"status": "historical", "reason": "archived_run"}
                    assert detail["placement_decision"]["action_id"] == first_body["action_id"]
                    archived = _request(server, "GET", _ATTACHMENTS + claim_id)["items"]
                    assert archived == [
                        row | {"archived_workspace_id": str(paths.workspace_id(workspace))}
                        for row in (later[0], replayed[0]["decision"])
                    ]
                    assert _request(server, "POST", _DECISION, body=first_body, status=409)["error"] == "agentWork.stale"

        with project(tmp_path / "other", monkeypatch) as (other_workspace, _):
            with fixture_workbench(other_workspace) as other:
                _request(other, "GET", _PLACEMENT + runs[0]["run_id"], status=404)
                _request(other, "POST", _DECISION, body=first_body, status=404)
                assert _request(other, "GET", _ATTACHMENTS + claim_id)["items"] == []
                _request(other, "GET", _WORK_DETAIL + task_id, status=404)
                assert _request(other, "GET", _WORK_HISTORY)["counts"] == {"unplaced": 0, "supporting": 0}

        with fixture_workbench(workspace, roles, registry) as server:
            run = approve(server, direction={"claim_id": other_id, "question": "Can the target be withdrawn?"})
            wait_run(server, run["run_id"], lambda item: item["state"] == "completed")
            route = _PLACEMENT + run["run_id"]
            preview = _request(server, "GET", route)
            assert preview["proposal"]["target"]["node_id"] == "goal:" + other_id
            body = {"run_id": run["run_id"], "action_id": str(uuid4()), "decision": "dismiss",
                    "proposal_sha256": preview["proposal_sha256"]}
            with paths.use_workspace(workspace, strict=True), Store() as store:
                store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", other_id, ACTOR, REASON)
            stale = _request(server, "GET", route)
            assert stale["placement"] == {"status": "historical", "reason": "claim_archived"}
            assert stale["decision"] is stale["proposal_sha256"] is None
            assert "candidate_inputs" not in stale
            assert _request(server, "POST", _DECISION, body=body, status=409)["error"] == "agentWork.stale"


def test_squad_stops_after_an_unconfirmed_provider_send(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _), recorded_provider(disconnect=True) as (endpoint, requests, _):
        roles, registry = fixture_roles(endpoint)
        with fixture_workbench(workspace, roles, registry) as server:
            document = approve(server)
            run = wait_run(server, document["run_id"], lambda record: record["stage"] == "report")
            assert (run["state"], run["outcome"]) == ("blocked", "submission_unknown")
            assert run["steps"][0]["submitted_at"] and run["steps"][0]["result_sha256"] is None
        with fixture_workbench(workspace, roles, registry, after_execute=lambda: True) as reopened:
            assert _request(reopened, "GET", _ROUTE + "?run=" + document["run_id"])["run"] == run
            assert _request(reopened, "POST", _ROUTE + "/approve", body=document)["run"] == run
            blockers = _request(reopened, "GET", "/api/inbox")["items"]
            blocker = next(item for item in blockers if item["item_id"] == run["id"])
            assert blocker["detail"]["action"] == "reconcile_submission"

            fresh = {key: document[key] for key in ("offer_id", "squad_id")} | {"run_id": str(uuid4())}
            new_preview = _request(reopened, "POST", _ROUTE + "/preview", body=fresh)
            replacement = {**fresh, "token": new_preview["token"], "confirm_external": True}
            _request(reopened, "POST", _ROUTE + "/approve", body=replacement, status=409)
            review = {"run_id": run["id"], "call_id": run["steps"][0]["call_id"],
                      "reason": "The synthetic provider has no completed delivery for this request."}
            acknowledged = _request(reopened, "POST", _ROUTE + "/reconcile", body=review)["run"]
            assert acknowledged["state"] == "blocked" and acknowledged["reconciliation"]["call_id"] == review["call_id"]
            blockers = _request(reopened, "GET", "/api/inbox")["items"]
            assert all(item["item_id"] != run["id"] for item in blockers)
            assert _request(reopened, "POST", _ROUTE + "/approve", body=replacement)["run"]["state"] == "ready"
        assert len(requests) == 1



@contextmanager
def recorded_local_ollama(monkeypatch, *, deliveries=None, probes=None):
    requests = []
    deliveries = {} if deliveries is None else deliveries

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["model"] in {"fixture-executor:local", "fixture-reviewer:local"}
            if self.path == "/api/show":
                if probes is not None:
                    probes.append(body)
                reply = {"capabilities": ["completion"], "details": {"family": "fixture"}}
            else:
                assert self.path == "/api/chat"
                assert self.headers.get("Authorization") is None
                task = json.loads(body["messages"][1]["content"])
                stage = task["stage"]
                requests.append((task, body["model"]))
                if stage in deliveries:
                    item = deliveries[stage]
                else:
                    item = {"summary": "Synthetic " + stage, "body": "Only synthetic contents were reviewed."}
                    if stage in {"review", "review-rework"}:
                        item["decision"] = "return" if stage == "review" else "accept"
                reply = {"model": body["model"], "message": {"content": json.dumps(item)},
                         "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 4}
            response = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as provider:
        monkeypatch.setattr(local_ollama, "URL", f"http://127.0.0.1:{provider.server_port}")
        thread = Thread(target=provider.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        try:
            yield requests
        finally:
            provider.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


_ORIGINAL = "Fixture original 签准 source.\r\n"
_CHANGED = "Fixture externally saved version.\n"
_UNSELECTED = "Fixture unselected material."


@pytest.fixture
def linked_source_project(tmp_path, monkeypatch):
    with disposable_project_logins() as logins, monkeypatch.context() as fixture:
        for setting in tuple(os.environ):
            if setting.startswith("RM_") and setting != "RM_TEST_DSN":
                fixture.delenv(setting)
        fixture.setenv("RM_TRELLIN_HOME", str(tmp_path / "library"))
        fixture.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        for name, value in logins.items():
            fixture.setenv(name, value)

        def provision(workspace, *, minimal=False):
            # Library owns selection, registration and reference checks. Only
            # provision with this test's already disposable PostgreSQL logins.
            workspace = paths.initialize_workspace(workspace, minimal=minimal)
            with paths.use_workspace(workspace, strict=True):
                bind_workspace(workspace)
            return workspace

        fixture.setattr(desktop_library, "create_workspace", provision)
        root = tmp_path.resolve() / "synthetic research"
        root.mkdir()
        source = root / "paper.txt"
        source.write_bytes(_ORIGINAL.encode("utf-8"))
        source.chmod(0o640)
        unselected = root / "unselected.txt"
        unselected.write_text(_UNSELECTED, encoding="utf-8")

        library = desktop_library.Library()
        workspace = library.open_folder(root)
        project_id = str(paths.workspace_id(workspace))
        revision = library.source_info(project_id)["revision"]
        reference = library.track_source_reference(project_id, source.name, expected_revision=revision)["reference"]
        assert reference["sha256"] == sha256(_ORIGINAL.encode("utf-8")).hexdigest()
        pin = {"reference_id": reference["id"], "sha256": reference["sha256"]}
        yield workspace, library, source, pin


@contextmanager
def linked_workbench(fixture, *, pause=None):
    workspace, library, _, _ = fixture
    with SourceObserver(library, str(paths.workspace_id(workspace)), interval=.02) as observer:
        with fixture_workbench(workspace, after_execute=pause, observer=observer) as server:
            yield server


def connect_agent(server, role, descriptor):
    connection = _request(server, "POST", "/api/model-connections/add", body=descriptor)
    assert connection["provider"] == descriptor["provider"] and connection["fingerprint"]
    _request(server, "POST", "/api/team-agents/save", body={
        "id": str(uuid4()), "revision": 0, "name": role, "connection_id": connection["id"],
        "description": "", "instructions": "Use the selected synthetic input.", "avatar": "initials",
        "starters": [],
    })


def connect_local_agents(server):
    for role in ("Executor", "Reviewer"):
        connect_agent(server, role, {"provider": "ollama-native", "model": "fixture-" + role.lower()})
    assert _request(server, "GET", "/api/model-connections")["connections"] == []
    squad_connections = _request(server, "GET", "/api/model-connections?scope=squad")["connections"]
    assert {row["model"] for row in squad_connections} == {"fixture-executor:local", "fixture-reviewer:local"}


def replace_source(source):
    temporary = source.with_suffix(".tmp")
    temporary.write_bytes(_CHANGED.encode("utf-8"))
    temporary.chmod(0o640)
    temporary.replace(source)


def assert_source_metadata_only(value, source):
    serialized = json.dumps(value, ensure_ascii=False)
    assert _ORIGINAL.strip() not in serialized
    assert _CHANGED.strip() not in serialized
    assert _UNSELECTED not in serialized
    assert str(source.parent) not in serialized


def test_tracked_proof_note_offer_reopens_for_the_same_squad_preview(linked_source_project, monkeypatch):
    workspace, library, source, pin = linked_source_project
    workspace_id = str(paths.workspace_id(workspace))
    binding = library.source_info(workspace_id)["revision"]
    other = source.with_name("other.txt")
    other.write_text("Synthetic second tracked file.", encoding="utf-8")
    other_ref = library.track_source_reference(workspace_id, other.name, expected_revision=binding)["reference"]
    inventory_route = "/api/source-observations?view=work-inputs"
    issue_route = f"/api/v1/workspaces/{workspace_id}/research-issues"
    denied = {"X-RM-Session": "different-session"}
    probes = []

    def ready_inventory(server):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            report = _request(server, "GET", inventory_route)
            if report["status"] == "available":
                return report
            sleep(.02)
        pytest.fail("The tracked-file inventory did not become available.")

    with recorded_local_ollama(monkeypatch, probes=probes) as completions:
        with linked_workbench(linked_source_project) as server:
            _request(server, "GET", inventory_route, status=403, headers=denied)
            _request(server, "GET", inventory_route + "&workspace=" + str(uuid4()), status=400)
            with monkeypatch.context() as temporary:
                # A valid HTTP session still cannot read another observer's catalog.
                wrong_observer = SimpleNamespace(project_id=str(uuid4()))
                temporary.setattr(server, "source_observer", wrong_observer)
                _request(server, "GET", inventory_route, status=409)
            report = ready_inventory(server)
            assert report == {"source_id": workspace_id, "revision": binding, "status": "available", "files": [
                {**pin, "path": source.name, "status": "unchanged"},
                {"reference_id": other_ref["id"], "path": other.name, "status": "unchanged",
                 "sha256": other_ref["sha256"]},
            ]}
            assert_source_metadata_only(report, source)
            assert not probes and not completions

            claim = _request(server, "POST", "/api/theorems", body={
                "kind": "goal", "title": "Pinned source fixture", "wording": "Truth holds.", "lean": "True",
                "confirmed": True, "actor": ACTOR, "reason": REASON,
            })["claim_id"]
            note = {"claim_id": claim, "node_id": "goal:" + claim}
            saved = _request(server, "POST", "/api/proof-drafts", body={
                **note, "expected_revision": None, "text": "Check the exact selected text.",
            })["draft"]
            direction = {
                "title": "Synthetic linked Work",
                "deliverable": "A source comparison.",
                "acceptance_criteria": "Review this source version.",
                "required_capabilities": ["work.read", "input-content.read"],
                "proof_note": {**note, "draft_revision": saved["revision"]},
            }
            document = {"direction": direction, "inputs": [pin]}
            identifier = str(uuid4())
            headers = {"Idempotency-Key": identifier}
            draft = _request(server, "POST", issue_route + "/preview", body=direction)["draft"]
            assert draft["question"] == saved["text"] and draft["proof_note"] == direction["proof_note"]
            assert _request(server, "GET", issue_route)["items"] == []
            assert _request(server, "GET", _ROUTE + "?offer=" + identifier)["runs"] == []
            _request(server, "POST", issue_route, body=document, status=401, headers=headers | denied)
            _request(server, "POST", issue_route.replace(workspace_id, str(uuid4())),
                     body=document, status=404, headers=headers)
            issued = _request(server, "POST", issue_route, body=document, status=201, headers=headers)["issue"]
            assert issued["id"] == identifier and issued["direction"] == draft
            assert issued["inputs"] == [{**pin, "source_id": workspace_id}]
            assert not probes and not completions
            connect_local_agents(server)
            squad_id = save_fixture_squad(server)

        with linked_workbench(linked_source_project) as reopened:
            assert ready_inventory(reopened) == report
            [item] = _request(reopened, "GET", issue_route)["items"]
            assert item == {**issued, "input_status": "ready"}
            request = {"run_id": str(uuid4()), "offer_id": identifier, "squad_id": squad_id}
            before_preview = len(probes)
            preview = _request(reopened, "POST", _ROUTE + "/preview", body=request)
            assert preview["plan"]["offer"]["id"] == identifier
            assert preview["outgoing"]["input_pins"] == issued["inputs"]
            assert preview["outgoing"]["source_snapshot"]["file_count"] == 1
            assert preview["outgoing"]["source_snapshot"]["byte_count"] == len(_ORIGINAL.encode("utf-8"))
            assert sorted(probe["model"] for probe in probes[before_preview:]) == [
                "fixture-executor:local", "fixture-reviewer:local",
            ]
            assert all(set(probe) == {"model"} for probe in probes[before_preview:])
            assert not preview["external"] and not completions
            assert _request(reopened, "GET", _ROUTE + "?offer=" + identifier)["runs"] == []
            assert_source_metadata_only(preview, source)

            replace_source(source)
            stale_approval = _request(reopened, "POST", _ROUTE + "/approve", status=409,
                                      body={**request, "token": preview["token"], "confirm_external": False})
            assert stale_approval["error"] == "research_issue.input_changed"
            assert _request(reopened, "GET", _ROUTE + "?offer=" + identifier)["runs"] == []
            changed = _request(reopened, "POST", issue_route, body=document, status=409,
                               headers={"Idempotency-Key": str(uuid4())})
            assert changed["error"]["code"] == "research_issue.input_changed"
            _request(reopened, "POST", "/api/proof-drafts", body={
                **note, "expected_revision": saved["revision"], "text": "A separate new note revision.",
            })
            replay = _request(reopened, "POST", issue_route, body=document, status=201, headers=headers)
            assert replay["issue"] == issued
            conflict = _request(reopened, "POST", issue_route, body={"direction": direction},
                                status=409, headers=headers)
            assert conflict["error"]["code"] == "idempotency.conflict"
            assert len(_request(reopened, "GET", issue_route)["items"]) == 1 and not completions


def test_local_squad_reviews_frozen_source_after_reopen(linked_source_project, monkeypatch):
    workspace, _, source, pin = linked_source_project
    with recorded_local_ollama(monkeypatch) as requests:
        with linked_workbench(linked_source_project, pause=lambda: bool(requests)) as server:
            connect_local_agents(server)
            document, preview = preview_run(server, inputs=[pin], capabilities=("work.read", "input-content.read"))
            assert document["confirm_external"] is False
            snapshot = preview["plan"]["source_snapshot"]
            assert (snapshot["format_version"], snapshot["file_count"], snapshot["byte_count"]) == (
                1, 1, len(_ORIGINAL.encode("utf-8")),
            )
            assert_source_metadata_only(preview, source)
            with paths.use_workspace(workspace, strict=True):
                assert not (paths.object_store() / snapshot["sha256"]).exists()
            approved = _request(server, "POST", _ROUTE + "/approve", body=document)["run"]
            assert approved["plan"]["source_snapshot"] == snapshot
            assert_source_metadata_only(approved, source)
            prior = wait_run(server, document["run_id"], lambda run: run["stage"] == "review")
            assert prior["state"] == "ready" and len(requests) == 1
            first_delivery = prior["steps"][0]["result_sha256"]
            assert first_delivery
            assert source.read_bytes() == _ORIGINAL.encode("utf-8")

        replace_source(source)
        snapshot_path = _ROUTE + "/source-snapshot?run=" + document["run_id"]
        with linked_workbench(linked_source_project) as reopened:
            completed = wait_run(reopened, document["run_id"], lambda run: run["stage"] == "report")
            assert (completed["state"], completed["outcome"]) == ("completed", "passed")
            assert completed["steps"][0]["result_sha256"] == first_delivery
            assert completed["plan"]["source_snapshot"] == snapshot
            assert _request(reopened, "POST", _ROUTE + "/approve", body=document)["run"] == completed
            assert_source_metadata_only(completed, source)
            listed = _request(reopened, "GET", _ROUTE + "?offer=" + document["offer_id"])
            assert listed["runs"] == [completed]
            assert_source_metadata_only(listed, source)
            offers = _request(reopened, "GET", f"/api/v1/workspaces/{paths.workspace_id(workspace)}/research-issues")
            assert [(offer["id"], offer["input_status"]) for offer in offers["items"]] == [
                (document["offer_id"], "needs_recheck"),
            ]
            assert_source_metadata_only(offers, source)
            projection = _request(reopened, "GET", _RESULTS + document["run_id"])
            assert_source_metadata_only(projection, source)
            assert projection["items"][0]["delivery_sha256"] == first_delivery
            delivery, review = projection["items"][-2:]
            assert delivery["delivery_sha256"] == completed["steps"][-2]["result_sha256"]
            assert review["squad_verdict"] == "accept"
            assert projection["final_delivery"]["task_id"] == delivery["task_id"]
            assert projection["accepting_review"]["task_id"] == review["task_id"]
            expected = [{**pin, "text": _ORIGINAL}]
            private_read = _request(reopened, "GET", snapshot_path)
            assert private_read == {"source_snapshot": snapshot, "source_files": expected}
            _request(reopened, "GET", _ROUTE + "/reviewed-patch?run=" + document["run_id"], status=404)
            _request(reopened, "GET", _patch_download_path(document["run_id"]), status=404)
            denied = _request(reopened, "GET", snapshot_path, status=403,
                              headers={"X-RM-Session": "not-the-session"})
            assert_source_metadata_only(denied, source)

        # The stored input outlives the live selection and every stage receives
        # identical bytes, including both reviewers and the rework after restart.
        assert [task["stage"] for task, _ in requests] == ["execute", "review", "rework", "review-rework"]
        assert [model for _, model in requests] == ["fixture-executor:local", "fixture-reviewer:local"] * 2
        assert all(task["source_files"] == expected for task, _ in requests)
        for task, _ in requests:
            payload = json.dumps(task, ensure_ascii=False)
            assert _UNSELECTED not in payload and _CHANGED.strip() not in payload
            assert str(source.parent) not in payload
        assert source.read_bytes() == _CHANGED.encode("utf-8")
        assert source.stat().st_mode & 0o777 == 0o640
        assert sorted(path.name for path in source.parent.iterdir()) == ["paper.txt", "unselected.txt"]


def test_local_squad_rejects_edit_between_preview_and_approval(linked_source_project, monkeypatch):
    _, _, source, pin = linked_source_project
    with recorded_local_ollama(monkeypatch) as requests, linked_workbench(linked_source_project) as server:
        connect_local_agents(server)
        document, _ = preview_run(server, inputs=[pin])
        replace_source(source)
        rejected = _request(server, "POST", _ROUTE + "/approve", body=document, status=409)
        assert rejected["error"] == "research_issue.input_changed"
        assert_source_metadata_only(rejected, source)
        assert _request(server, "GET", _ROUTE + "?offer=" + document["offer_id"])["runs"] == []
        assert requests == []


@pytest.mark.parametrize("failure", ["edit", "missing", "corrupt"])
def test_local_squad_cannot_submit_with_unusable_approved_inputs(linked_source_project, monkeypatch, failure):
    workspace, _, source, pin = linked_source_project
    error = "research_issue.input_changed" if failure == "edit" else "agentWork.deliveryUnavailable"
    with recorded_local_ollama(monkeypatch) as requests:
        with linked_workbench(linked_source_project, pause=lambda: True) as server:
            connect_local_agents(server)
            document, preview = preview_run(server, inputs=[pin])
            approved = _request(server, "POST", _ROUTE + "/approve", body=document)["run"]
            assert approved["stage"] == "execute" and approved["state"] == "ready"
            assert approved["steps"] == []
            snapshot = preview["plan"]["source_snapshot"]
        if failure == "edit":
            replace_source(source)
        else:
            with paths.use_workspace(workspace, strict=True):
                manifest = paths.object_store() / snapshot["sha256"]
                assert manifest.is_file()
                if failure == "missing":
                    manifest.unlink()
                else:
                    manifest.write_bytes(b"Corrupted synthetic manifest.")
        with linked_workbench(linked_source_project) as reopened:
            blocked = wait_run(reopened, document["run_id"], lambda run: run["stage"] == "report")
            assert (blocked["state"], blocked["outcome"]) == ("blocked", error)
            # A blocked initial stage cannot mark a send, persist a delivery,
            # or leak frozen or unselected bytes through the ordinary read path.
            assert all(step["submitted_at"] is None and step["result_sha256"] is None for step in blocked["steps"])
            assert_source_metadata_only(blocked, source)
            blockers = _request(reopened, "GET", "/api/inbox")
            decision = next(item for item in blockers["items"] if item["item_id"] == blocked["id"])
            assert decision["detail"]["action"] == "review_work_inputs"
            assert_source_metadata_only(blockers, source)
        assert requests == []



def test_mixed_squad_cannot_request_source_contents(linked_source_project, tmp_path, monkeypatch):
    _, _, source, pin = linked_source_project
    registry = connections.Registry(tmp_path / "mixed-connections.sqlite3", secrets=Secrets())
    with recorded_local_ollama(monkeypatch) as requests, linked_workbench(linked_source_project) as server:
        # Exercise the real connection and Agent settings without using a
        # machine credential store or contacting the configured remote route.
        server.connections = server.agent_work.registry = registry
        connect_agent(server, "Executor", {"provider": "ollama-native", "model": "fixture-executor"})
        connect_agent(server, "Reviewer", {"provider": "openai", "model": "fixture-reviewer",
                                          "api_key": "test-secret-api-key"})
        run = propose_run(server, inputs=[pin], capabilities=("work.read", "input-content.read"))
        for request in (run, {**run, "output": "patch"}):
            rejected = _request(server, "POST", _ROUTE + "/preview", body=request, status=409)
            assert rejected["error"] == "agentWork.capabilityUnavailable"
            assert_source_metadata_only(rejected, source)
        assert _request(server, "GET", _ROUTE + "?offer=" + run["offer_id"])["runs"] == []
        assert requests == []


@pytest.mark.skipif(os.name != "posix", reason="Mac launcher pipes.")
def test_restored_link_can_run_only_a_separately_approved_offer(linked_source_project, tmp_path, monkeypatch):
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import make_url

    workspace, library, source, original_pin = linked_source_project
    original_id = str(paths.workspace_id(workspace))
    old_db = paths.database_id(workspace)
    original_binding = library.source_info(original_id)
    archive, restored = tmp_path / "archive", tmp_path / "restored"
    source_database = conninfo_to_dict(os.environ["RM_HUMAN_DSN"])["dbname"]
    original_dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=source_database).render_as_string(hide_password=False)
    original_entries = {file.name: (file.read_bytes(), file.stat().st_mode) for file in source.parent.iterdir()}

    with recorded_local_ollama(monkeypatch) as requests:
        with linked_workbench(linked_source_project, pause=lambda: bool(requests)) as original:
            connect_local_agents(original)
            old_request, old_preview = preview_run(original, inputs=[original_pin],
                                                   capabilities=("work.read", "input-content.read"))
            _request(original, "POST", _ROUTE + "/approve", body=old_request)
            original_run = wait_run(original, old_request["run_id"],
                                    lambda run: run["stage"] == "review" and run["state"] == "ready")
            step, = original_run["steps"]
            receipt_path = "/api/agent-work?task=" + step["task_id"]
            original_receipt = _request(original, "GET", receipt_path)["task"]
            assert original_receipt["delivery_sha256"] == step["result_sha256"]
            assert original_receipt["delivery"] is not None
            snapshot_path = _ROUTE + "/source-snapshot?run=" + old_request["run_id"]
            original_snapshot = _request(original, "GET", snapshot_path)
            assert original_snapshot["source_snapshot"] == old_preview["plan"]["source_snapshot"]
            assert original_snapshot["source_files"] == [{**original_pin, "text": _ORIGINAL}]
        with monkeypatch.context() as backup_env, paths.use_workspace(workspace, strict=True):
            receipt_bytes = (paths.object_store() / step["result_sha256"]).read_bytes()
            backup_env.setenv("RM_MIGRATION_DSN", original_dsn)
            project_archive.backup(archive)

        with disposable_database() as destination:
            with monkeypatch.context() as restore_env:
                restore_env.setenv("RM_MIGRATION_DSN", destination)
                project_archive.restore(archive, restored)
            restored_id = str(paths.workspace_id(restored))
            assert restored_id != original_id and paths.database_id(restored) != old_db
            assert library.register_external(restored)["id"] == restored_id

            with project_logins(destination) as logins, monkeypatch.context() as selected:
                credentials.write(restored_id, logins)
                for key in credentials.KEYS:
                    selected.delenv(key, raising=False)

                def assert_archived(server):
                    historical = _request(server, "GET", _ROUTE + "?run=" + old_request["run_id"])["run"]
                    assert (historical["archived_workspace_id"], historical["state"], historical["stage"]) == (
                        original_id, "ready", "review",
                    )
                    assert historical["steps"] == original_run["steps"]
                    assert _request(server, "GET", receipt_path)["task"] == {
                        **original_receipt, "archived_workspace_id": original_id,
                    }
                    assert _request(server, "GET", snapshot_path) == original_snapshot
                    replay = _request(server, "POST", _ROUTE + "/approve", body=old_request, status=409)
                    assert replay["error"] == "agentWork.stale"

                with _registered_session(restored_id) as native:
                    assert _request(native, "GET", "/api/source-observations")["status"] == "inactive"
                    assert_archived(native)

                def attach(path, digest):
                    child = subprocess.run(
                        [sys.executable, "-B", "-m", "research_multiplier.workbench.desktop",
                         "--storage-attach-source", restored_id],
                        input=json.dumps({"root": str(source.parent), "references": [{"path": path, "sha256": digest}]}),
                        text=True, capture_output=True, check=False, timeout=30,
                    )
                    return child.returncode, json.loads(child.stdout)

                for path, digest in ((source.name + ".missing", original_pin["sha256"]), (source.name, "0" * 64)):
                    assert attach(path, digest) == (2, {"version": 1, "status": "error", "code": "storage-verification"})
                assert not library.has_linked_source(restored_id)
                code, attached = attach(source.name, original_pin["sha256"])
                assert code == 0 and attached["status"] == "ready"
                assert attached["source"]["source_id"] == restored_id
                reference, = attached["references"]
                assert reference["path"] == source.name and reference["sha256"] == original_pin["sha256"]
                pin = {"reference_id": reference["id"], "sha256": reference["sha256"]}
                assert pin["reference_id"] != original_pin["reference_id"]
                assert library.open_folder(source.parent) == workspace

                with _registered_session(restored_id) as native:
                    deadline = monotonic() + 10
                    while monotonic() < deadline:
                        observed = _request(native, "GET", "/api/source-observations")
                        if observed["status"] == "available":
                            break
                        sleep(.02)
                    assert observed["status"] == "available" and observed["source_id"] == restored_id
                    file, = observed["files"]
                    assert file["reference_id"] == pin["reference_id"] and file["sha256"] == pin["sha256"]
                    assert_archived(native)
                assert len(requests) == 1

                for key, setting in logins.items():
                    selected.setenv(key, setting)
                restored_fixture = restored, library, source, pin
                with monkeypatch.context() as without_runtime:
                    without_runtime.delenv("RM_SCHEDULER_DSN")
                    with linked_workbench(restored_fixture) as server:
                        connect_local_agents(server)
                        fresh = propose_run(server, inputs=[pin], capabilities=("work.read", "input-content.read"))
                        blocked = _request(server, "POST", _ROUTE + "/preview", body=fresh, status=503)
                        assert blocked["error"] == "agentWork.runtimeUnavailable"

                with linked_workbench(restored_fixture) as server:
                    preview = _request(server, "POST", _ROUTE + "/preview", body=fresh)
                    pending = {**fresh, "token": preview["token"], "confirm_external": False}
                    replace_source(source)
                    rejected = _request(server, "POST", _ROUTE + "/approve", body=pending, status=409)
                    assert rejected["error"] == "research_issue.input_changed"
                    assert _request(server, "GET", _ROUTE + "?offer=" + fresh["offer_id"])["runs"] == []
                    assert len(requests) == 1
                    source.write_bytes(original_entries[source.name][0])

                    preview = _request(server, "POST", _ROUTE + "/preview", body=fresh)
                    assert preview["plan"]["offer"]["inputs"] == [{**pin, "source_id": restored_id}]
                    approved = _request(server, "POST", _ROUTE + "/approve", body={
                        **pending, "token": preview["token"],
                    })["run"]
                    assert approved["workspace_id"] == restored_id
                    assert approved["id"] != old_request["run_id"] and approved["offer_id"] != old_request["offer_id"]
                    completed = wait_run(server, fresh["run_id"], lambda run: run["stage"] == "report")
                    assert (completed["state"], completed["outcome"]) == ("completed", "passed")
                    assert_archived(server)

                with paths.use_workspace(restored, strict=True):
                    assert (paths.object_store() / step["result_sha256"]).read_bytes() == receipt_bytes

    assert [task["stage"] for task, _ in requests] == ["execute", "execute", "review", "rework", "review-rework"]
    assert all(task["source_files"] == [{**pin, "text": _ORIGINAL}] for task, _ in requests[1:])
    assert {file.name: (file.read_bytes(), file.stat().st_mode) for file in source.parent.iterdir()} == original_entries
    assert paths.database_id(workspace) == old_db and str(paths.workspace_id(workspace)) == original_id
    assert library.source_info(original_id) == original_binding


def _patch_download_path(run_id):
    return _ROUTE + "/reviewed-patch/download?run=" + run_id


def _assert_patch_download(server, reviewed):
    run_id = reviewed["run_id"]
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=20)
    try:
        connection.request("GET", _patch_download_path(run_id), headers={"X-RM-Session": server.session})
        response = connection.getresponse()
        body = response.read()
        assert response.status == 200
        assert response.getheader("Content-Type") == "application/octet-stream"
        assert response.getheader("Content-Disposition") == f'attachment; filename="reviewed-patch-{run_id}.patch"'
        assert response.getheader("Cache-Control") == "no-store"
        assert int(response.getheader("Content-Length")) == len(body)
        assert body == reviewed["patch"]["body"].encode("utf-8")
        return body
    finally:
        connection.close()


def _patch_task_path(task_id):
    return _ROUTE + "/reviewed-patch?task=" + task_id


def test_reviewed_patch_uses_final_accepted_receipts_and_checks_current_source(
    linked_source_project, tmp_path, monkeypatch,
):
    workspace, library, source, pin = linked_source_project
    project_id = str(paths.workspace_id(workspace))
    reference, = library.list_source_references(project_id)["references"]
    first_text = "Synthetic first proposal.\r\n"
    accepted_text = "Synthetic reviewed replacement.\r\n"
    deliveries = {
        stage: {"summary": "Synthetic " + stage,
                "changes": [{"reference_id": pin["reference_id"], "content": text}]}
        for stage, text in (("execute", first_text), ("rework", accepted_text))
    }
    file_before = source.read_bytes(), source.stat().st_mode
    with (
        recorded_local_ollama(monkeypatch, deliveries=deliveries) as requests,
        monkeypatch.context() as review,
    ):
        with linked_workbench(linked_source_project, pause=lambda: bool(requests)) as server:
            connect_local_agents(server)
            document, preview = preview_run(
                server, inputs=[pin], capabilities=("work.read", "input-content.read"), output="patch",
            )
            assert preview["plan"]["source_snapshot"]["format_version"] == 2
            assert_source_metadata_only(preview, source)
            route = _ROUTE + "/reviewed-patch?run=" + document["run_id"]
            download = _patch_download_path(document["run_id"])
            legacy = {key: value for key, value in document.items() if key != "output"}
            _request(server, "POST", _ROUTE + "/approve", body=legacy, status=409)
            assert requests == []
            _request(server, "POST", _ROUTE + "/approve", body=document)
            waiting = wait_run(server, document["run_id"],
                               lambda run: run["stage"] == "review" and run["state"] == "ready")
            assert waiting["steps"][0]["result_sha256"]
            _request(server, "GET", route, status=404)
            _request(server, "GET", download, status=404)
            _request(server, "GET", _patch_task_path(waiting["steps"][0]["task_id"]), status=404)
        assert [task["stage"] for task, _ in requests] == ["execute"]

        with linked_workbench(linked_source_project) as server:
            completed = wait_run(server, document["run_id"], lambda run: run["stage"] == "report")
            assert (completed["state"], completed["outcome"]) == ("completed", "passed")
            assert _request(server, "POST", _ROUTE + "/approve", body=document)["run"] == completed
            _request(server, "POST", _ROUTE + "/approve", body=legacy, status=409)
            assert (source.read_bytes(), source.stat().st_mode) == file_before
            assert_source_metadata_only(completed, source)
            headers = {}
            reply = _request(server, "GET", route, response_headers=headers)
            assert headers["Cache-Control"] == "no-store"
            assert reply["run_id"] == document["run_id"]
            assert reply["source_status"] == "ready" and reply["source_conflicts"] == []
            steps = {step["stage"]: step for step in completed["steps"]}
            final_tasks = [steps[stage]["task_id"] for stage in ("rework", "review-rework")]
            for task_id in final_tasks:
                assert _request(server, "GET", _patch_task_path(task_id)) == reply
            for stage in ("execute", "review"):
                _request(server, "GET", _patch_task_path(steps[stage]["task_id"]), status=404)
            _request(server, "GET", _patch_task_path(final_tasks[0]) + "&run=" + document["run_id"], status=400)
            _request(server, "GET", _patch_task_path(final_tasks[0]), status=403,
                     headers={"X-RM-Session": "not-the-session"})
            assert reply["delivery_receipt_sha256"] == steps["rework"]["result_sha256"]
            assert reply["review_receipt_sha256"] == steps["review-rework"]["result_sha256"]
            assert reply["delivery_receipt_sha256"] != steps["execute"]["result_sha256"]
            assert reply["review_receipt_sha256"] != steps["review"]["result_sha256"]
            patch = reply["patch"]
            assert patch["kind"] == "patch" and "patch_applies" in patch["checks"]
            assert _ORIGINAL.strip() in patch["body"] and accepted_text.strip() in patch["body"]
            assert first_text.strip() not in patch["body"]
            base_file, = patch["base_files"]
            assert base_file == {**pin, "path": source.name, "reference_revision": reference["revision"]}
            assert _request(server, "GET", route) == reply
            denied = _request(server, "GET", route, status=403, headers={"X-RM-Session": "not-the-session"})
            assert_source_metadata_only(denied, source)
            assert accepted_text.strip() not in json.dumps(denied, ensure_ascii=False)
            denied_download = _request(server, "GET", download, status=403, headers={"X-RM-Session": "not-the-session"})
            assert accepted_text.strip() not in json.dumps(denied_download, ensure_ascii=False)
            _request(server, "GET", download, status=403, headers={"Origin": "http://127.0.0.1:1"})
            _request(server, "GET", download + "&run=" + document["run_id"], status=400)

            exported = _assert_patch_download(server, reply)
            scratch = tmp_path.resolve() / "apply reviewed patch"
            scratch.mkdir()
            copy = scratch / source.name
            copy.write_bytes(file_before[0])
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", "-"], cwd=scratch, input=exported,
                check=True, timeout=10,
                env={**isolated_git_environment(), "GIT_CEILING_DIRECTORIES": str(scratch.parent)},
            )
            assert copy.read_bytes() == accepted_text.encode("utf-8")
            assert (source.read_bytes(), source.stat().st_mode) == file_before

            replace_source(source)
            assert _request(server, "GET", route) == {
                **reply, "source_status": "changed",
                "source_conflicts": [{"reason": "file_changed", "reference_id": pin["reference_id"]}],
            }
            _assert_patch_download(server, reply)
            assert source.read_bytes() == _CHANGED.encode("utf-8")
            source.write_bytes(file_before[0])
            assert _request(server, "GET", route) == reply

            displaced = source.rename(tmp_path / "displaced source")
            source.symlink_to(displaced)
            assert _request(server, "GET", route) == {
                **reply, "source_status": "unavailable",
                "source_conflicts": [{"reason": "file_unavailable", "reference_id": pin["reference_id"]}],
            }
            assert source.is_symlink() and displaced.read_bytes() == file_before[0]
            source.unlink()
            displaced.rename(source)

        # The run is complete. A background poll on a read-only server can hold
        # a shared workspace lease during the exclusive repair and rebind below.
        review.delenv("RM_SCHEDULER_DSN")
        with fixture_workbench(workspace) as server:
            assert _request(server, "GET", route) == {
                **reply, "source_status": "unavailable", "source_conflicts": [{"reason": "source_unavailable"}],
            }
            _assert_patch_download(server, reply)

        verify_file = desktop_source._verify_file

        def save_before_final_check(*args):
            replace_source(source)
            return verify_file(*args)

        # Avoid a periodic observer read so only this GET can trigger the save.
        observer = SourceObserver(library, project_id)
        with fixture_workbench(workspace, observer=observer) as server, monkeypatch.context() as racing:
            racing.setattr(desktop_source, "_verify_file", save_before_final_check)
            _assert_patch_download(server, reply)
            assert source.read_bytes() == file_before[0]
            assert _request(server, "GET", route) == {
                **reply, "source_status": "changed",
                "source_conflicts": [{"reason": "file_unstable", "reference_id": pin["reference_id"]}],
            }
        assert source.read_bytes() == _CHANGED.encode("utf-8")
        source.write_bytes(file_before[0])

        moved = source.rename(source.with_name("renamed.txt"))
        with fixture_workbench(workspace, observer=observer) as server:
            assert _request(server, "GET", route) == {
                **reply, "source_status": "changed",
                "source_conflicts": [{"reason": "file_missing", "reference_id": pin["reference_id"]}],
            }
            library.repair_source_reference(
                project_id, reference["id"], moved.name,
                expected_revision=library.source_info(project_id)["revision"],
                expected_reference_revision=reference["revision"],
            )
            assert _request(server, "GET", route) == {
                **reply, "source_status": "changed",
                "source_conflicts": [{"reason": "locator_changed", "reference_id": pin["reference_id"]}],
            }
        moved.rename(source)

        replacement = tmp_path.resolve() / "same content at another root"
        replacement.mkdir()
        new_file = replacement / source.name
        new_file.write_bytes(file_before[0])
        before = library.source_info(project_id)
        library.rebind_source(project_id, str(source.parent), str(replacement), expected_revision=before["revision"])
        with linked_workbench(linked_source_project) as server:
            assert _request(server, "GET", route) == {
                **reply, "source_status": "changed", "source_conflicts": [{"reason": "binding_changed"}],
            }
            _assert_patch_download(server, reply)
        assert (source.read_bytes(), source.stat().st_mode) == file_before
        assert new_file.read_bytes() == file_before[0]
        assert sorted(path.name for path in source.parent.iterdir()) == ["paper.txt", "unselected.txt"]

    assert [task["stage"] for task, _ in requests] == ["execute", "review", "rework", "review-rework"]
    assert [model for _, model in requests] == ["fixture-executor:local", "fixture-reviewer:local"] * 2
    reviewed = requests[-1][0]["deliveries"][-1]
    assert reviewed["receipt_sha256"] == reply["delivery_receipt_sha256"] and reviewed["delivery"] == patch

    with project(tmp_path / "unrelated", monkeypatch) as (unrelated, _), fixture_workbench(unrelated) as server:
        _request(server, "POST", _ROUTE + "/retire-directory/preview", body={"run_id": reply["run_id"]}, status=404)
        foreign = _request(server, "GET", route, status=404)
        assert accepted_text.strip() not in json.dumps(foreign, ensure_ascii=False)
        foreign_download = _request(server, "GET", download, status=404)
        assert accepted_text.strip() not in json.dumps(foreign_download, ensure_ascii=False)
        _request(server, "GET", _patch_task_path(final_tasks[0]), status=404)
        assert _request(server, "GET", _RESULTS + reply["run_id"], status=404) == {
            "error": "agentWork.missing",
        }
        assert _request(server, "GET", _PLACEMENT + reply["run_id"], status=404) == {"error": "agentWork.missing"}

    _assert_archived_reviewed_patch(workspace, library, source.parent, tmp_path, monkeypatch, route, reply, final_tasks)


def _fixture_admin_dsn():
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import make_url

    database = conninfo_to_dict(os.environ["RM_HUMAN_DSN"])["dbname"]
    return make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)


def _assert_archived_reviewed_patch(workspace, library, source_root, tmp_path, monkeypatch, route, expected, final_tasks):
    archive, restored = tmp_path / "patch archive", tmp_path / "restored patch"
    original_dsn = _fixture_admin_dsn()
    with monkeypatch.context() as backup_env, paths.use_workspace(workspace, strict=True):
        backup_env.setenv("RM_MIGRATION_DSN", original_dsn)
        project_archive.backup(archive)

    with disposable_database() as destination:
        with monkeypatch.context() as restore_env:
            restore_env.setenv("RM_MIGRATION_DSN", destination)
            project_archive.restore(archive, restored)
        restored_id = str(paths.workspace_id(restored))
        assert restored_id != str(paths.workspace_id(workspace))
        assert library.register_external(restored)["id"] == restored_id
        with project_logins(destination) as logins, monkeypatch.context() as selected:
            credentials.write(restored_id, logins)
            for key in credentials.KEYS:
                selected.delenv(key, raising=False)
            selected_files = [{key: row[key] for key in ("path", "sha256")}
                              for row in expected["patch"]["base_files"]]
            attached = library.attach_source(restored_id, str(source_root), selected_files)
            assert attached["source"]["status"] == "available"
            with _registered_session(restored_id) as native:
                action = {"run_id": expected["run_id"]}
                _request(native, "POST", _ROUTE + "/retire-directory/preview", body=action, status=404)
                _request(native, "POST", _ROUTE + "/retire-directory",
                         body={**action, "token": "0.invalid", "confirm_external": False}, status=404)
                archived = {**expected, "source_status": "archived"}
                assert _request(native, "GET", route) == archived
                for task in final_tasks:
                    assert _request(native, "GET", _patch_task_path(task)) == archived
                _assert_patch_download(native, expected)
                projection = _request(native, "GET", _RESULTS + expected["run_id"])
                assert projection["run"]["archived_workspace_id"] == str(paths.workspace_id(workspace))
                assert projection["run"]["outcome"] == "passed"
                assert [row["placement"]["reason"] for row in projection["items"]] == ["archived_run"] * 4
                assert projection["final_delivery"]["task_id"] == final_tasks[0]
                assert projection["accepting_review"]["task_id"] == final_tasks[1]
                detail = _request(native, "GET", "/api/work-results/detail?task=" + final_tasks[1])
                assert detail["available"] is True
                assert detail["item"]["delivery_sha256"] == projection["accepting_review"]["delivery_sha256"]
                assert detail["item"]["predecessor"] == projection["final_delivery"]
                results = _request(native, "GET", "/api/work-results?limit=2")
                older = _request(native, "GET", "/api/work-results?limit=2&cursor=" + results["page"]["next_cursor"])
                items = results["items"] + older["items"]
                assert results["counts"] == older["counts"] == {"unplaced": 0, "supporting": 0, "historical": 4}
                assert {item["task_id"] for item in items} == {item["task_id"] for item in projection["items"]}
                assert {item["archived_workspace_id"] for item in items} == {str(paths.workspace_id(workspace))}
                assert all(item["placement"] == {"status": "historical", "reason": "archived_run"}
                           and item["squad"]["run_id"] == expected["run_id"] for item in items)
                map_placement = _request(native, "GET", _PLACEMENT + expected["run_id"])
                assert map_placement["placement"] == {"status": "historical", "reason": "archived_run"}
                assert map_placement["proposal"] is None
                assert map_placement["delivery"] == projection["final_delivery"]


def test_unselected_reference_cannot_be_published_as_a_patch(linked_source_project, monkeypatch):
    _, _, source, pin = linked_source_project
    deliveries = {
        "execute": {"summary": "Synthetic invalid proposal",
                    "changes": [{"reference_id": str(uuid4()), "content": "Out of scope."}]},
    }
    original = source.read_bytes()
    with recorded_local_ollama(monkeypatch, deliveries=deliveries) as requests:
        with linked_workbench(linked_source_project) as server:
            connect_local_agents(server)
            run = propose_run(server, inputs=[pin], capabilities=("work.read", "input-content.read"))
            run["output"] = "patch"
            with monkeypatch.context() as missing_git:
                missing_git.setattr(workbench_squad_runs, "which", lambda _: None)
                blocked = _request(server, "POST", _ROUTE + "/preview", body=run, status=503)
                assert blocked["error"] == "agentWork.runtimeUnavailable"
                assert _request(server, "GET", _ROUTE + "?offer=" + run["offer_id"])["runs"] == []
                assert requests == []

            preview = _request(server, "POST", _ROUTE + "/preview", body=run)
            document = {**run, "token": preview["token"], "confirm_external": False}
            _request(server, "POST", _ROUTE + "/approve", body=document)
            run = wait_run(server, document["run_id"], lambda run: run["state"] == "blocked")
            assert run["outcome"] == "invalid_delivery"
            assert run["steps"][0]["result_sha256"] is None
            _request(server, "GET", _ROUTE + "/reviewed-patch?run=" + document["run_id"], status=404)
            _request(server, "GET", _patch_download_path(document["run_id"]), status=404)
    assert [task["stage"] for task, _ in requests] == ["execute"]
    assert source.read_bytes() == original


@pytest.mark.parametrize("kind", ["worktree", "copy", "folder"])
def test_per_run_directory_survives_review_restart_and_matches_final_receipt(
    linked_source_project, monkeypatch, kind,
):
    workspace, library, source, pin = linked_source_project
    mode = "direct" if kind == "folder" else "isolated"
    if kind == "worktree":
        for command in (["init"], ["add", "--all"], ["commit", "-m", "Synthetic base"]):
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
                            "-c", "commit.gpgsign=false", *command], cwd=source.parent,
                           env=isolated_git_environment(), check=True, capture_output=True, timeout=10)
    first, second = "Synthetic first version\n", "Synthetic accepted version\n"
    deliveries = {stage: {"summary": "Synthetic " + stage,
                          "changes": [{"reference_id": pin["reference_id"], "content": text}]}
                  for stage, text in (("execute", first), ("rework", second))}
    with recorded_local_ollama(monkeypatch, deliveries=deliveries) as requests:
        with linked_workbench(linked_source_project, pause=lambda: bool(requests)) as server:
            connect_local_agents(server)
            request = {**propose_run(server, inputs=[pin], capabilities=("work.read", "input-content.read")),
                       "output": "patch", "source_mode": mode}
            mode_route = _ROUTE + "/source-mode"
            preference = _request(server, "GET", mode_route)
            assert preference["source_mode"] is None
            preferred = {**preference, "source_mode": "direct" if mode == "isolated" else "isolated"}
            assert _request(server, "POST", mode_route, body=preferred) == preferred
            _request(server, "POST", mode_route, body={**preferred, "source_revision": str(uuid4())}, status=409)
            legacy = _request(server, "POST", _ROUTE + "/preview", body={k: v for k, v in request.items()
                                                                      if k != "source_mode"})
            assert "source_directory" not in legacy["plan"]
            preview = _request(server, "POST", _ROUTE + "/preview", body=request)
            assert preview["plan"]["source_directory"]["kind"] == kind
            home = library.anchor / "SquadDirectories"
            assert not home.exists()
            confirm = {**request, "token": preview["token"], "confirm_external": False}
            switched = {**confirm, "source_mode": "direct" if mode == "isolated" else "isolated"}
            _request(server, "POST", _ROUTE + "/approve", body=switched, status=409)
            _request(server, "POST", _ROUTE + "/approve", body=confirm)
            run = wait_run(server, request["run_id"], lambda row: row["stage"] in ("review", "report"))
            assert run["stage"] == "review" and run["state"] == "ready", run["outcome"]
            retire = _ROUTE + "/retire-directory"
            action = {"run_id": run["id"]}
            _request(server, "POST", retire + "/preview", body=action, status=404)
            if mode == "isolated":
                checkout, = home.rglob("checkout")
                assert (checkout / source.name).read_bytes() == first.encode()
                if kind == "copy":
                    assert list(checkout.iterdir()) == [checkout / source.name]
            else:
                assert not home.exists()
            assert source.read_bytes() == _ORIGINAL.encode()
        with linked_workbench(linked_source_project) as server:
            run = wait_run(server, request["run_id"], lambda row: row["stage"] == "report")
            assert run["outcome"] == "passed"
            _request(server, "POST", _ROUTE + "/approve", body=switched, status=409)
            reviewed = _request(server, "GET", _ROUTE + "/reviewed-patch?run=" + request["run_id"])
            if mode == "isolated":
                assert (checkout / source.name).read_bytes() == second.encode()
                manifest = json.loads((checkout.parent / "delivery.json").read_text())
                assert manifest["receipt"] == reviewed["delivery_receipt_sha256"] == run["steps"][-2]["result_sha256"]
            else:
                assert not home.exists()
            expected = reviewed["patch"]["body"].encode()
            assert second.encode() in expected and expected == _assert_patch_download(server, reviewed)
            assert _request(server, "GET", mode_route) == preferred
            if mode == "isolated":
                proposal = _request(server, "POST", retire + "/preview", body=action)
                assert proposal["state"] == "ready"
                approve = {**action, "confirm_external": False, "token": proposal["token"]}
                _request(server, "POST", retire, body={**approve, "token": confirm["token"]}, status=409)
                _request(server, "POST", retire, body=approve, headers={"X-RM-Session": "invalid"}, status=403)
                if kind == "copy":
                    import psycopg

                    with psycopg.connect(_fixture_admin_dsn(), autocommit=True) as admin:
                        admin.execute("REVOKE EXECUTE ON FUNCTION rm.approve_squad_run(uuid,jsonb,jsonb) FROM rm_human")
                        try:
                            assert _request(server, "POST", retire, body=approve, status=403)["error"] == "agentWork.identity"
                            assert _assert_patch_download(server, reviewed) == expected
                        finally:
                            admin.execute("GRANT EXECUTE ON FUNCTION rm.approve_squad_run(uuid,jsonb,jsonb) TO rm_human")
                assert checkout.exists()
                with monkeypatch.context() as other_workspace:
                    other_workspace.setattr(server.source_observer, "_project", str(uuid4()))
                    _request(server, "POST", retire, body=approve, status=409)
                foreign = checkout / "private.tmp"
                foreign.write_text("Concurrent")
                _request(server, "POST", retire, body=approve, status=409)
                assert foreign.read_text() == "Concurrent"
                foreign.unlink()
                retired = {"run_id": run["id"], "state": "retired_preserved"}
                assert _request(server, "POST", retire, body=approve) == retired
                assert _request(server, "POST", retire, body=approve) == retired
                assert not checkout.exists() and expected == _assert_patch_download(server, reviewed)
            else:
                _request(server, "POST", retire + "/preview", body=action, status=409)
            assert [body["stage"] for body, _ in requests] == ["execute", "review", "rework", "review-rework"]
            assert all(body["source_files"] == [{**pin, "text": _ORIGINAL}] for body, _ in requests)
            assert all(_UNSELECTED not in json.dumps(body) and str(source.parent) not in json.dumps(body)
                       for body, _ in requests)
            assert source.read_bytes() == _ORIGINAL.encode()
