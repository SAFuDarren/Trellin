# SPDX-License-Identifier: Apache-2.0
"""Exercise authorized Squad dispatch through the Workbench and a local HTTP model."""

from contextlib import contextmanager, nullcontext
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.model_adapters import ModelConfig
from research_multiplier.storage import paths
from research_multiplier.workbench.server import WorkbenchServer
from tests.postgres.test_workbench_batch_reads import project
from tests.postgres.test_workbench_routes import _request


pytestmark = pytest.mark.postgres
_ROUTE = "/api/squad-runs"


@contextmanager
def recorded_provider(*, disconnect=False):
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
            if stage in {"review", "review-rework"}:
                delivery["decision"] = "return" if stage == "review" else "accept"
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
def fixture_workbench(workspace, roles, registry, *, after_execute=None, observations=None):
    with WorkbenchServer(workspace, port=0) as server:
        server.team_agents = server.agent_work.agents = roles
        server.connections = server.agent_work.registry = registry
        if observations is not None:
            server.source_observer = SimpleNamespace(verified_inputs=lambda _: observations)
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


def approve(server, *, inputs=()):
    workspace_id = str(paths.workspace_id(server.workspace))
    work = _request(server, "POST", f"/api/v1/workspaces/{workspace_id}/research-issues", status=201,
                    headers={"Idempotency-Key": str(uuid4())}, body={"direction": {
                        "title": "Synthetic research Work", "question": "Does the fixture preserve each receipt?",
                        "deliverable": "A small comparison.", "acceptance_criteria": "Check the recorded version.",
                        "required_capabilities": ["work.read"],
                    }, "inputs": list(inputs)})["issue"]["id"]
    squad_id = str(uuid4())
    executor, reviewer = server.team_agents.list()
    _request(server, "POST", "/api/team-squads/save", body={
        "id": squad_id, "revision": 0, "name": "Fixture team", "template_id": "execute-and-review",
        "template_version": 1, "executor_id": executor["id"], "reviewer_id": reviewer["id"],
    })
    run = {"run_id": str(uuid4()), "offer_id": work, "squad_id": squad_id}
    preview = _request(server, "POST", _ROUTE + "/preview", body=run)
    assert preview["max_calls"] == 4 and preview["max_rework"] == 1
    assert _request(server, "GET", _ROUTE + "?offer=" + work)["runs"] == []
    document = {**run, "token": preview["token"], "confirm_external": True}
    response = _request(server, "POST", _ROUTE + "/approve", body=document)["run"]
    assert response["id"] == run["run_id"] and response["offer_id"] == work
    return document


def wait_run(server, identifier, predicate):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        run = _request(server, "GET", _ROUTE + "?run=" + identifier)["run"]
        if predicate(run):
            return run
        sleep(.02)
    pytest.fail("The authorized run did not reach its expected state.")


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
        with fixture_workbench(workspace, roles, registry, after_execute=lambda: bool(requests),
                               observations=observations) as server:
            document = approve(server, inputs=[pin])
            prior = wait_run(server, document["run_id"], lambda run: run["stage"] == "review")
            original_receipt = prior["steps"][0]["result_sha256"]
            assert original_receipt and len(requests) == 1
            assert prior["state"] == "ready" and not review_started.is_set()
        with fixture_workbench(workspace, roles, registry, observations=observations) as reopened:
            # No read or mutation triggers the restarted worker.
            assert review_started.wait(10)
            run = wait_run(reopened, document["run_id"], lambda record: record["stage"] == "report")
            assert (run["state"], run["outcome"]) == ("completed", "passed")
            assert _request(reopened, "POST", _ROUTE + "/approve", body=document)["run"] == run
            assert _request(reopened, "GET", _ROUTE + "?offer=" + document["offer_id"])["runs"] == [run]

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
