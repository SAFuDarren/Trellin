# SPDX-License-Identifier: Apache-2.0
"""Measure the private evidence list against recorded synthetic project history."""

from collections import Counter
from contextlib import closing
from contextvars import ContextVar
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from importlib.metadata import version
import json
from math import ceil
import os
import platform
from queue import SimpleQueue
from time import perf_counter

import pytest

from research_multiplier import production
from research_multiplier.policy.contracts import validate
from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head
from research_multiplier.storage.postgres import DatabaseOperationError, Store
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import formalization, workbench_results
from tests.postgres.test_workbench_batch_reads import project, running_server
from tests.postgres.test_workbench_routes import ACTOR, REASON, _pending_evidence


pytestmark = pytest.mark.postgres
ROUTE = "/api/work-results/evidence"
FIXTURE_VERSION = 1
BATCH_SIZE = 128
COLD_SAMPLES = 24
WARMUPS = 5
WARM_SAMPLES = 100


def _historical_seed(workspace):
    packet = formalization.draft(
        {"vertices": ["a", "b", "c"], "edges": [["a", "b"], ["b", "c"]], "colors": 2},
        "Synthetic historical two-colourable graph",
        domain="graph-coloring",
    )
    formalization.confirm(packet["id"], packet["version"], packet["packet_sha256"], [], ACTOR, REASON)
    directory, _ = production.run_formalized(packet["id"], workspace / "runs" / "claims", strategy="program")
    return json.loads((directory / "run.json").read_bytes())["evidence_id"]


def _fill_cohort(store, seed, size, placement):
    (subject,) = store.query(
        "human",
        """
        SELECT e.claim_id::text, e.contract_sha256, e.attempt_id::text, e.artifact_uri, e.artifact_sha256
        FROM rm.evidence e
        JOIN rm.claims claim ON (claim.id, claim.contract_sha256) = (e.claim_id, e.contract_sha256)
        JOIN rm.attempts proof ON (proof.id, proof.claim_id, proof.contract_sha256) =
            (e.attempt_id, e.claim_id, e.contract_sha256)
        JOIN rm.attempts verified ON (verified.id, verified.claim_id, verified.contract_sha256) =
            (e.verification_attempt_id, e.claim_id, e.contract_sha256)
        WHERE e.id = %s AND e.kind = 'exact_certificate' AND e.verdict = 'verified'
            AND claim.kind = 'researcher_claim' AND claim.frozen_at IS NOT NULL
            AND proof.role = 'prove' AND proof.finding = 'exact_proof'
            AND verified.role = 'verify' AND verified.finding = 'exact_proof'
    """,
        seed,
    )
    claim = subject["claim_id"]
    revision = sha256(f"workbench-evidence-fixture-v{FIXTURE_VERSION}".encode()).hexdigest()
    receipt = {
        "subject": {"claim_id": claim, "contract_sha256": subject["contract_sha256"]},
        "attempt_id": subject["attempt_id"],
        "kind": "numeric",
        "verdict": "inconclusive",
        "diff_status": "undetermined",
        "audit_mode": "none",
        "artifact": {
            "uri": subject["artifact_uri"],
            "sha256": subject["artifact_sha256"],
        },
        "verifier": {
            "name": "synthetic-workbench-fixture",
            "version": str(FIXTURE_VERSION),
        },
        "provenance": {"code_revision": revision, "environment_sha256": revision},
        "result": {"fixture_sequence": 0},
    }
    validate("verification", "EvidenceReceipt", receipt)
    approved = str(store.review(seed, "approve", ACTOR, REASON))
    expected = {seed: (claim, placement, "exact_certificate", "approved", approved)}
    for start in range(0, size - 1, BATCH_SIZE):
        rows = store.query(
            "verifier",
            """
            SELECT index, rm.issue_evidence(%s::jsonb || jsonb_build_object(
                'result', jsonb_build_object('fixture_sequence', index)
            )) AS id
            FROM generate_series(%s::integer, %s::integer) AS series(index)
        """,
            store.json(receipt),
            start,
            min(start + BATCH_SIZE, size - 1) - 1,
        )
        returns = [row["id"] for row in rows if row["index"] % 5 == 0]
        reviewed = {}
        if returns:
            reviewed = {
                row["id"]: str(row["review_id"])
                for row in store.query(
                    "human",
                    """
                    SELECT id, rm.review_evidence(id, 'return', %s, %s) AS review_id
                    FROM unnest(%s::uuid[]) AS records(id)
                """,
                    ACTOR,
                    REASON,
                    returns,
                )
            }
        for row in rows:
            review_id = reviewed.get(row["id"])
            expected[str(row["id"])] = (
                claim,
                placement,
                "numeric",
                "returned" if review_id else "pending",
                review_id,
            )
    if placement == "historical":
        store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s)", claim, ACTOR, REASON)
    assert len(expected) == size
    return expected


def _populate(workspace, size):
    with paths.use_workspace(workspace, strict=True):
        attached = _pending_evidence(workspace)
        historical = _historical_seed(workspace)
        with Store() as store:
            return {
                **_fill_cohort(store, attached, size - size // 4, "attached"),
                **_fill_cohort(store, historical, size // 4, "historical"),
            }


@pytest.fixture
def projection_queries(monkeypatch):
    active = ContextVar("projection_queries", default=None)
    completed = SimpleQueue()
    original_read, original_query = WorkbenchServer.read, Store.query

    def query(store, role, statement, *values):
        commands = active.get()
        if commands is not None:
            commands.append((role, statement, values))
        return original_query(store, role, statement, *values)

    def read(server, action, *values):
        if action is not workbench_results.list_evidence:
            return original_read(server, action, *values)
        commands = []
        token = active.set(commands)
        try:
            return original_read(server, action, *values)
        finally:
            active.reset(token)
            completed.put(commands)

    monkeypatch.setattr(Store, "query", query)
    monkeypatch.setattr(WorkbenchServer, "read", read)
    return completed


class _ReadFailure(AssertionError):
    def __init__(self, started, *, http_status=None, error=None, payload_bytes=None):
        self.outcome = {
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
            "http_status": http_status,
            "error": error,
            "payload_bytes": payload_bytes,
        }
        super().__init__(self.outcome)


def _measure(server, queries):
    start = perf_counter()
    status = None
    try:
        with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=120)) as connection:
            connection.request("GET", ROUTE, headers={"X-RM-Session": server.session})
            response = connection.getresponse()
            status = response.status
            body = response.read()
    except (OSError, HTTPException) as error:
        raise _ReadFailure(start, http_status=status, error=type(error).__name__) from None
    elapsed_ms = (perf_counter() - start) * 1000
    if status != 200:
        raise _ReadFailure(start, http_status=status, payload_bytes=len(body))
    assert len(body) == int(response.getheader("Content-Length"))
    commands = queries.get_nowait()
    assert commands and {role for role, _, _ in commands} == {"human"}
    return elapsed_ms, body, commands


def _fixture_mix(expected):
    return {
        key: dict(Counter(values[index] for values in expected.values()))
        for index, key in ((1, "placement"), (2, "kind"), (3, "review_status"))
    }


def _check_fixture(body, expected, workload):
    response = json.loads(body)
    assert response["available"] and len(response["items"]) == len(expected)
    actual = {}
    for item in response["items"]:
        actual[item["evidence_id"]] = (
            item["claim_id"],
            item["placement"]["status"],
            item["kind"],
            item["review_status"],
            item["review_id"],
        )
        if item["review_id"]:
            assert item["reviewed_by"] == ACTOR and item["reviewed_at"]
        else:
            assert item["reviewed_by"] is None and item["reviewed_at"] is None
    assert actual == expected
    assert response["counts"] == {**workload["placement"], "unplaced": 0}
    order = [(item["issued_at"], item["evidence_id"]) for item in response["items"]]
    assert order == sorted(sorted(order, key=lambda item: item[1]), key=lambda item: item[0], reverse=True)


def _plans(workspace, commands):
    with paths.use_workspace(workspace, strict=True), Store() as store:
        return store.transaction(
            "human",
            lambda: [
                store.query(role, "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, *values)[0]["QUERY PLAN"][0]
                for role, statement, values in commands
            ],
            read_only=True,
        )


def test_evidence_list_benchmark_fixture_and_instrumentation(tmp_path, monkeypatch, projection_queries):
    with project(tmp_path, monkeypatch) as (workspace, _):
        expected = _populate(workspace, 8)
        with running_server(workspace) as server:
            _, body, queries = _measure(server, projection_queries)
        assert len(queries) == 2
        mix = _fixture_mix(expected)
        assert mix == {
            "placement": {"attached": 6, "historical": 2},
            "kind": {"exact_certificate": 2, "numeric": 6},
            "review_status": {"approved": 2, "returned": 2, "pending": 4},
        }
        _check_fixture(body, expected, mix)
        assert len({item["issued_at"] for item in json.loads(body)["items"]}) < 8
        assert all("Execution Time" in plan for plan in _plans(workspace, queries))


def _environment(workspace):
    with paths.use_workspace(workspace, strict=True), Store() as store:
        (database,) = store.query(
            "human",
            """
            SELECT current_setting('server_version') AS postgres,
                   (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector,
                   current_setting('shared_buffers') AS shared_buffers,
                   current_setting('effective_cache_size') AS effective_cache_size,
                   current_setting('work_mem') AS work_mem,
                   current_setting('jit') AS jit,
                   current_setting('max_parallel_workers_per_gather') AS max_parallel_workers_per_gather
        """,
        )
    return {
        "system": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "logical_cpus": os.cpu_count(),
        "python": platform.python_version(),
        "package": version("research-multiplier"),
        "psycopg": version("psycopg"),
        "schema": migration_head(),
        "database": database,
    }


def _summarize(samples):
    times = sorted(sample[0] for sample in samples)
    return {
        "samples": len(times),
        **{f"p{p}_ms": round(times[ceil(p * len(times) / 100) - 1], 3) for p in (50, 95, 99)},
        "max_payload_bytes": max(sample[1] for sample in samples),
        "projection_sql_round_trips": sorted({sample[2] for sample in samples}),
    }


def _emit(pytestconfig, report):
    pytestconfig.pluginmanager.get_plugin("terminalreporter").write_line(
        "WORKBENCH_EVIDENCE_METRICS " + json.dumps(report, sort_keys=True),
    )


@pytest.mark.skipif(
    os.environ.get("RM_WORKBENCH_EVIDENCE_BENCHMARK") != "1",
    reason="set RM_WORKBENCH_EVIDENCE_BENCHMARK=1 for the scale benchmark",
)
@pytest.mark.parametrize("size", (1_000, 10_000, 100_000), ids=("1k", "10k", "100k"))
def test_evidence_list_scale(tmp_path, monkeypatch, projection_queries, pytestconfig, size):
    with project(tmp_path, monkeypatch) as (workspace, _):
        expected = _populate(workspace, size)
        assert len(expected) == size
        report = {
            "route": ROUTE,
            "fixture_version": FIXTURE_VERSION,
            "evidence_rows": size,
            "fixture_claims": 2,
            "fixture_mix": _fixture_mix(expected),
            "environment": _environment(workspace),
            "concurrency": 1,
            "warmups": WARMUPS,
        }
        cold, warm = [], []
        finished_warmups = 0
        phase = "cold"
        try:
            for _ in range(COLD_SAMPLES):
                with running_server(workspace) as server:
                    elapsed, body, commands = _measure(server, projection_queries)
                cold.append((elapsed, len(body), len(commands)))
            with running_server(workspace) as server:
                phase = "warmup"
                for _ in range(WARMUPS):
                    _measure(server, projection_queries)
                    finished_warmups += 1
                phase = "warm"
                for _ in range(WARM_SAMPLES):
                    elapsed, body, commands = _measure(server, projection_queries)
                    warm.append((elapsed, len(body), len(commands)))
        except _ReadFailure as failure:
            report["failure"] = {"phase": phase, **failure.outcome}
            report["successful_samples"] = {"cold": len(cold), "warmup": finished_warmups, "warm": len(warm)}
            _emit(pytestconfig, report)
            pytest.fail(f"Evidence list request failed during {phase}. See WORKBENCH_EVIDENCE_METRICS.", pytrace=False)
        _check_fixture(body, expected, report["fixture_mix"])
        report.update(
            {
                "cold_first_request_after_workbench_start": _summarize(cold),
                "warm_workbench": _summarize(warm),
            }
        )
        try:
            report["projection_query_plans"] = _plans(workspace, commands)
        except DatabaseOperationError as error:
            report["plan_error"] = error.state
            _emit(pytestconfig, report)
            raise
    _emit(pytestconfig, report)
