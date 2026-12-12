# SPDX-License-Identifier: Apache-2.0
"""Exercise automatic Research Issue claims through the local Workbench."""

from contextlib import contextmanager
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest

from research_multiplier.policy import project_budget
from research_multiplier.storage import paths
from research_multiplier.workflows.workbench_auto_claim import AutoClaims
from tests.postgres.test_workbench_batch_reads import project
from tests.postgres.test_workbench_routes import ACTOR, REASON, _request
from tests.postgres.test_workbench_squad_runs import (
    _budget_limit,
    _budget_tariff,
    fixture_workbench,
    recorded_local_ollama,
    wait_run,
)


pytestmark = pytest.mark.postgres

_RUNS = "/api/squad-runs"
_AUTO = _RUNS + "/auto-claim"
_ACCEPT = {"summary": "Synthetic review", "body": "The supplied receipt was checked.", "decision": "accept"}


@contextmanager
def _pause_auto_claims(monkeypatch, paused):
    normal_poll = AutoClaims.poll

    def poll(worker, store):
        if paused():
            return False
        return normal_poll(worker, store)

    with monkeypatch.context() as patch:
        patch.setattr(AutoClaims, "poll", poll)
        yield


def _connection(server, model):
    return _request(server, "POST", "/api/model-connections/add",
                    body={"provider": "ollama-native", "model": model})["id"]


def _agent(server, *, name, connection, capabilities):
    return _request(server, "POST", "/api/team-agents/save", body={
        "id": str(uuid4()),
        "revision": 0,
        "name": name,
        "connection_id": connection,
        "description": "",
        "instructions": "Use only the synthetic research issue and exact predecessor delivery.",
        "avatar": "initials",
        "starters": [],
        "capabilities": capabilities,
        "tools": ["read_work", "read_delivery"],
    })["agent"]


def _squad(server, executor, reviewer):
    return _request(server, "POST", "/api/team-squads/save", body={
        "id": str(uuid4()),
        "revision": 0,
        "name": executor["name"] + " squad",
        "template_id": "execute-and-review",
        "template_version": 1,
        "executor_id": executor["id"],
        "reviewer_id": reviewer["id"],
    })["squad"]["id"]


def _offer(server, *, question, capability, squad_ids):
    workspace_id = paths.workspace_id(server.workspace)
    issue = _request(server, "POST", f"/api/v1/workspaces/{workspace_id}/research-issues", status=201,
                     headers={"Idempotency-Key": str(uuid4())}, body={
        "direction": {
            "title": "Synthetic research direction",
            "question": question,
            "deliverable": "A bounded test result.",
            "acceptance_criteria": "Check the exact predecessor.",
            "required_capabilities": [capability],
        },
        "inputs": [],
    })["issue"]
    return {"offer_id": issue["id"], "run_id": str(uuid4()), "squad_ids": squad_ids,
            "required_tools": ["read_work"]}


def _preview(server, offer):
    preview = _request(server, "POST", _AUTO + "/preview", body=offer)
    assert preview["run_id"] == offer["run_id"] and preview["offer_id"] == offer["offer_id"]
    assert preview["max_calls"] == 4
    return preview


def _approval(offer, preview):
    return {**offer, "token": preview["token"], "confirm_external": False}


def _status(server, offer):
    authorization, = _request(server, "GET", _AUTO + "?offer=" + offer["offer_id"])["authorizations"]
    assert authorization["id"] == offer["run_id"] and authorization["offer_id"] == offer["offer_id"]
    return authorization


def _wait_claim(server, offer):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        authorization = _status(server, offer)
        if authorization["state"] == "claimed":
            assert authorization["run_id"] == offer["run_id"]
            return authorization
        sleep(.02)
    pytest.fail("An authorized research issue was not claimed.")


def test_auto_claim_rechecks_approved_candidates_and_resumes_exact_handoff(tmp_path, monkeypatch):
    with (
        project(tmp_path, monkeypatch) as (workspace, _),
        recorded_local_ollama(monkeypatch, deliveries={"review": _ACCEPT}) as requests,
    ):
        paused = Event()
        with _pause_auto_claims(monkeypatch, paused.is_set), fixture_workbench(workspace) as server:
            executor = _connection(server, "fixture-executor")
            reviewer_connection = _connection(server, "fixture-reviewer")
            reviewer = _agent(server, name="Reviewer", connection=reviewer_connection,
                              capabilities=["delivery.review"])
            first = _agent(server, name="A Draft", connection=executor, capabilities=["research.draft"])
            fallback = _agent(server, name="B Draft", connection=executor, capabilities=["research.draft"])
            reader = _agent(server, name="C Reader", connection=executor, capabilities=["delivery.read"])
            first_squad, fallback_squad, reader_squad = (
                _squad(server, agent, reviewer) for agent in (first, fallback, reader)
            )
            draft = _offer(server, question="Which synthetic draft survives reopening?", capability="research.draft",
                           squad_ids=[first_squad, fallback_squad, reader_squad])
            preview = _preview(server, draft)
            assert [candidate["executor_id"] for candidate in preview["candidates"]] == [first["id"], fallback["id"]]
            assert {candidate["reviewer_id"] for candidate in preview["candidates"]} == {reviewer["id"]}
            assert [candidate["squad_id"] for candidate in preview["excluded"]] == [reader_squad]
            assert _request(server, "GET", _AUTO + "?offer=" + draft["offer_id"]) == {"authorizations": []}
            assert not _request(server, "GET", _RUNS + "?offer=" + draft["offer_id"])["runs"]
            assert requests == []

            approval = _approval(draft, preview)
            _request(server, "POST", _AUTO + "/authorize", body=approval, status=403,
                     headers={"X-RM-Session": "not-the-local-session"})
            _request(server, "POST", _AUTO + "/authorize", body={**approval, "token": "tampered"}, status=409)
            assert _request(server, "GET", _AUTO + "?offer=" + draft["offer_id"]) == {"authorizations": []}

            paused.set()
            original = _request(server, "POST", _AUTO + "/authorize", body=approval)["authorization"]
            assert original["state"] == "pending" and original["run_id"] is None
            assert _request(server, "GET", _AUTO) == {"authorizations": [{
                "id": draft["run_id"], "offer_id": draft["offer_id"], "state": "pending", "run_id": None,
            }]}
            assert _request(server, "POST", _AUTO + "/authorize", body=approval)["authorization"] == original

            # A revision change invalidates this previously eligible winner without changing the approved fallback.
            changed = _request(server, "POST", "/api/team-agents/save",
                               body={**first, "instructions": "A new, unapproved revision."})["agent"]
            assert changed["revision"] != first["revision"]
            assert requests == []

        with fixture_workbench(workspace, after_execute=lambda: bool(requests)) as restarted:
            authorization = _wait_claim(restarted, draft)
            assert authorization["executor_id"] == fallback["id"]
            assert _request(restarted, "GET", _AUTO) == {"authorizations": []}
            prior = wait_run(restarted, draft["run_id"], lambda run: run["stage"] == "review")
            assert prior["offer_id"] == draft["offer_id"]
            executed, = prior["steps"]
            assert executed["result_sha256"] and len(requests) == 1
            assert requests[0][0]["stage"] == "execute"

        with fixture_workbench(workspace) as reopened:
            run = wait_run(reopened, draft["run_id"], lambda record: record["stage"] == "report")
            assert (run["state"], run["outcome"]) == ("completed", "passed")
            step, review = run["steps"]
            assert step == executed
            assert review["predecessor_id"] == executed["task_id"]
            assert review["predecessor_sha256"] == executed["result_sha256"]
            assert review["verdict"] == "accept"
            assert [request["stage"] for request, _ in requests] == ["execute", "review"]
            assert _status(reopened, draft) == authorization
            replayed = _request(reopened, "POST", _AUTO + "/authorize", body=approval)["authorization"]
            assert replayed == authorization
            _request(reopened, "POST", _AUTO + "/authorize", status=409,
                     body={**approval, "required_tools": ["read_delivery"]})
            assert _request(reopened, "GET", _RUNS + "?offer=" + draft["offer_id"])["runs"] == [run]

            reading = _offer(reopened, question="Which synthetic delivery can be read?", capability="delivery.read",
                             squad_ids=[fallback_squad, reader_squad])
            preview = _preview(reopened, reading)
            assert [candidate["executor_id"] for candidate in preview["candidates"]] == [reader["id"]]
            _request(reopened, "POST", _AUTO + "/authorize", body=_approval(reading, preview))
            assert _wait_claim(reopened, reading)["executor_id"] == reader["id"]
            report = wait_run(reopened, reading["run_id"], lambda record: record["stage"] == "report")
            assert report["state"] == "completed" and report["offer_id"] == reading["offer_id"]
            assert [request["stage"] for request, _ in requests] == ["execute", "review", "execute", "review"]


def test_revoking_pending_authority_does_not_start_work_on_reopen(tmp_path, monkeypatch):
    with (
        project(tmp_path, monkeypatch) as (workspace, _),
        recorded_local_ollama(monkeypatch, deliveries={"review": _ACCEPT}) as requests,
    ):
        with _pause_auto_claims(monkeypatch, lambda: True), fixture_workbench(workspace) as server:
            executor = _agent(server, name="Executor", connection=_connection(server, "fixture-executor"),
                              capabilities=["research.draft"])
            reviewer = _agent(server, name="Reviewer", connection=_connection(server, "fixture-reviewer"),
                              capabilities=["delivery.review"])
            offer = _offer(server, question="Can a revoked approval still dispatch?", capability="research.draft",
                           squad_ids=[_squad(server, executor, reviewer)])
            preview = _preview(server, offer)
            approval = _approval(offer, preview)
            _request(server, "POST", _AUTO + "/authorize", status=409,
                     body={**approval, "confirm_external": True})
            assert _request(server, "GET", _AUTO + "?offer=" + offer["offer_id"]) == {"authorizations": []}
            _request(server, "POST", _AUTO + "/authorize", body=approval)
            server.write(_budget_limit, 100)
            assert _status(server, offer)["reason"] == "no_current_candidate"
            revoked = _request(server, "POST", _AUTO + "/revoke",
                               body={"run_id": offer["run_id"]})["authorization"]
            assert revoked["state"] == "revoked" and revoked["run_id"] is None
            assert _request(server, "POST", _AUTO + "/revoke", body={"run_id": offer["run_id"]})["authorization"] == revoked

        with fixture_workbench(workspace) as reopened:
            assert _status(reopened, offer) == revoked
            assert _request(reopened, "POST", _AUTO + "/authorize", body=approval)["authorization"] == revoked
            with reopened.open_store() as store:
                assert reopened.auto_claims.poll(store) is False
            assert _request(reopened, "GET", _RUNS + "?offer=" + offer["offer_id"])["runs"] == []
            assert requests == []


@pytest.mark.parametrize(("max_input_bytes", "max_output_tokens"), [(1, 4200), (16_000_000, 1)])
def test_auto_claim_skips_candidates_without_a_sufficient_tariff(
    tmp_path, monkeypatch, max_input_bytes, max_output_tokens,
):
    with (
        project(tmp_path, monkeypatch) as (workspace, _),
        recorded_local_ollama(monkeypatch, deliveries={"review": _ACCEPT}) as requests,
    ):
        with _pause_auto_claims(monkeypatch, lambda: True), fixture_workbench(workspace) as server:
            primary_connection = _connection(server, "fixture-executor")
            priced_connection = _connection(server, "fixture-reviewer")
            primary = _agent(server, name="A Draft", connection=primary_connection, capabilities=["research.draft"])
            fallback = _agent(server, name="B Draft", connection=priced_connection, capabilities=["research.draft"])
            reviewer = _agent(server, name="Reviewer", connection=priced_connection, capabilities=["delivery.review"])
            primary_squad, fallback_squad = (_squad(server, agent, reviewer) for agent in (primary, fallback))
            offer = _offer(server, question="Which authorized route still fits its rate envelope?",
                           capability="research.draft", squad_ids=[primary_squad, fallback_squad])

            server.write(_budget_limit, 100)
            priced_config = server.connections.config(priced_connection)
            server.write(_budget_tariff, priced_config, 1)
            no_primary_tariff = _preview(server, offer)
            assert [candidate["executor_id"] for candidate in no_primary_tariff["candidates"]] == [fallback["id"]]
            assert [candidate["squad_id"] for candidate in no_primary_tariff["excluded"]] == [primary_squad]

            primary_config = server.connections.config(primary_connection)
            primary_route = server.write(_budget_tariff, primary_config, 1)
            priced = _preview(server, offer)
            assert [candidate["executor_id"] for candidate in priced["candidates"]] == [primary["id"], fallback["id"]]
            _request(server, "POST", _AUTO + "/authorize", body=_approval(offer, priced))

            # A newly tightened tariff invalidates only the original first choice.
            def narrow_tariff(store):
                store.query("human", "SELECT rm.set_project_model_tariff(%s,%s,%s,%s,%s,%s,%s)",
                            primary_route, store.json(project_budget.route(primary_config)),
                            1, max_input_bytes, max_output_tokens, ACTOR, REASON)

            server.write(narrow_tariff)
            assert requests == []

        with fixture_workbench(workspace) as reopened:
            assert _wait_claim(reopened, offer)["executor_id"] == fallback["id"]
            run = wait_run(reopened, offer["run_id"], lambda record: record["stage"] == "report")
            assert (run["state"], run["outcome"]) == ("completed", "passed")
            assert [(request["stage"], model) for request, model in requests] == [
                ("execute", "fixture-reviewer:local"), ("review", "fixture-reviewer:local"),
            ]
