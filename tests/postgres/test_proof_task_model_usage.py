# SPDX-License-Identifier: Apache-2.0
"""Read synthetic model and verifier receipts through the normal proof-task API."""

import json
from uuid import UUID

import pytest

from research_multiplier import general_lean
from research_multiplier.policy import lean_budget
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import runtime, workbench_proof_tasks
from tests.postgres.test_workbench_batch_reads import project, running_server
from tests.postgres.test_workbench_routes import _approved_statement, _request


pytestmark = pytest.mark.postgres
OWNER = "Proof usage fixture worker"
DECIMAL_COST = "0.012345678901234567890123456789"


def _model(parameters, **usage):
    return {"provider": "fixture-provider", "id": "fixture-model", "family": "fixture-family",
            "parameters": parameters, "prompt_sha256": "a" * 64, **usage}


def _subject(store, claim_id):
    return {"claim_id": claim_id, "contract_sha256": store.frozen(claim_id)["contract_sha256"]}


def _formalization(anchor):
    return {"formalization_id": str(anchor["packet_id"]),
            "formalization_sha256": anchor["body"]["scope"]["principal_packet_sha256"]}


def _failure(store, subject, job, generation, *, model=None, transcript=None):
    body = {"job_id": str(job["id"]), "subject": subject, "generation": generation, "role": job["kind"],
            "context_sha256": "b" * 64, "harness_version": runtime.HARNESS, "finding": "no_result",
            "failure_reason": "Synthetic receipt detail."}
    if model is not None:
        body.update(model=model, transcript=transcript)
    return store.submit(job["kind"], job["id"], OWNER, generation, body)


def _ordinary_attempt(store, subject, kind, payload, operation, **receipt):
    job = runtime.schedule(store, subject, kind, payload, 120, operation, model_calls=int(kind != "verify"))
    [lease] = store.claim_job(kind, OWNER, 120, job["id"])
    _failure(store, subject, job, lease["lease_generation"], **receipt)


def test_proof_task_totals_are_exact_and_exclude_unreported_reservations(tmp_path, monkeypatch):
    with project(tmp_path, monkeypatch) as (workspace, _):
        with paths.use_workspace(workspace, strict=True):
            claim, statement = _approved_statement(title="Proof usage fixture", sensitivity="public")
            other_claim, other_statement = _approved_statement(
                title="Other proof usage fixture", sensitivity="public", premise="The second proof fixture assumes True.",
            )
            with Store() as store:
                subject, other = _subject(store, claim), _subject(store, other_claim)
                [anchor] = store.query("human", "SELECT * FROM rm.lean_statement_status WHERE id = %s", statement)
                [other_anchor] = store.query("human", "SELECT * FROM rm.lean_statement_status WHERE id = %s", other_statement)
                transcript = Artifacts(paths.object_store(), workspace=False).put({"data": "Synthetic private metadata."})
                payload = {**_formalization(anchor), "lean_author": True, "lean_search": True}
                job = runtime.schedule(store, subject, "prove", payload, 120, "recorded-proof-usage", model_calls=1)
                [first] = lean_budget.claim(store, OWNER, 120, job["id"], retry=False)
                assert first["lease_generation"] == 1
                _failure(store, subject, job, 1,
                         model=_model({"model_id_reported": True, "notes": "Synthetic private metadata."},
                                      input_tokens=15, cost_usd=DECIMAL_COST),
                         transcript=transcript)

                [second] = lean_budget.claim(store, OWNER, 120, job["id"], retry=True)
                assert second["lease_generation"] == 2
                _failure(store, subject, job, 2,
                         model=_model({"model_id_reported": False, "requested_model": "fixture-model"},
                                      output_tokens=0, cost_usd="0"),
                         transcript=transcript)

                [unreported] = lean_budget.claim(store, OWNER, 120, job["id"], retry=True)
                assert unreported["lease_generation"] == 3
                _ordinary_attempt(store, subject, "prove", {**_formalization(anchor), "lean_author": "true"}, "legacy-role",
                                  model=_model({"requested_model": "fixture-model"}, input_tokens=0), transcript=transcript)
                _ordinary_attempt(store, subject, "small_case", {"lean_author": True}, "explicit-other-role",
                                  model=_model({"model_id_reported": "true"}, output_tokens=7, cost_usd="0"),
                                  transcript=transcript)
                _ordinary_attempt(store, other, "prove", {**_formalization(other_anchor), "lean_author": True}, "other-claim",
                                  model=_model({}, input_tokens=99, cost_usd="1"), transcript=transcript)

                environment = anchor["body"]["environment"]
                _ordinary_attempt(store, subject, "verify", {
                    "target": "goal", "lean_statement_id": statement, "statement_sha256": anchor["statement_sha256"],
                    "checker": general_lean.CHECKER, "checker_revision": environment["inputs"]["driver"],
                    "verification_environment_sha256": environment["sha256"], "submission": transcript,
                    "basis_version_ids": [],
                }, "deterministic-verifier")

                mismatch = store.transaction("human", lambda: workbench_proof_tasks._recorded_model_usage(
                    store, UUID(claim), other["contract_sha256"]), read_only=True)
                assert mismatch["total"]["recorded_attempts"] == 0

        with running_server(workspace) as server:
            task = _request(server, "GET", f"/api/proof-task?claim={claim}")
            assert _request(server, "GET", f"/api/proof-task?claim={claim}") == task
            other_task = _request(server, "GET", f"/api/proof-task?claim={other_claim}")

    usage = task["recorded_model_usage"]
    assert usage["contract_sha256"] == subject["contract_sha256"]
    assert task["search_budget"] == {"call_limit": 8, "reserved_calls": 3, "remaining_calls": 5}
    assert usage["total"] == {
        "recorded_attempts": 4,
        "input_tokens": {"reported_total": 15, "reported_attempts": 2, "unknown_attempts": 2},
        "output_tokens": {"reported_total": 7, "reported_attempts": 2, "unknown_attempts": 2},
        "cost_usd": {"reported_total": DECIMAL_COST, "reported_attempts": 3, "unknown_attempts": 1},
        "model_identity": {"reported": 1, "requested_fallback": 1, "unknown": 2},
    }
    assert usage["proving"] == {
        "recorded_attempts": 2,
        "input_tokens": {"reported_total": 15, "reported_attempts": 1, "unknown_attempts": 1},
        "output_tokens": {"reported_total": 0, "reported_attempts": 1, "unknown_attempts": 1},
        "cost_usd": {"reported_total": DECIMAL_COST, "reported_attempts": 2, "unknown_attempts": 0},
        "model_identity": {"reported": 1, "requested_fallback": 1, "unknown": 0},
    }
    assert set(usage["other_roles"]) == {"prove", "small_case"}
    legacy = usage["other_roles"]["prove"]
    assert legacy["input_tokens"] == {"reported_total": 0, "reported_attempts": 1, "unknown_attempts": 0}
    assert legacy["cost_usd"] == {"reported_total": None, "reported_attempts": 0, "unknown_attempts": 1}
    assert legacy["model_identity"] == {"reported": 0, "requested_fallback": 0, "unknown": 1}
    other_role = usage["other_roles"]["small_case"]
    assert other_role["model_identity"]["unknown"] == 1
    assert other_role["cost_usd"] == {"reported_total": "0", "reported_attempts": 1, "unknown_attempts": 0}
    assert other_task["recorded_model_usage"]["total"]["input_tokens"]["reported_total"] == 99
    serialized = json.dumps(usage)
    for detail in ("Synthetic private metadata.", "Synthetic receipt detail.", "fixture-provider",
                   "fixture-model", transcript["uri"], OWNER):
        assert detail not in serialized
