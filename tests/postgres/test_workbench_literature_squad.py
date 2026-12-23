# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL regressions for parallel literature-research Squad reuse (#402)."""

from contextlib import contextmanager, nullcontext
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.model_adapters import ModelConfig
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.migrate import upgrade
from research_multiplier.workflows import workbench_squad_runs, workbench_squads
from research_multiplier.workflows.workbench_literature_squad import LITERATURE_TEMPLATE_ID
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_agent_work import bind, value
from tests.postgres.test_research_issues import DIRECTION, OFFER
from tests.postgres.test_squad_run_transitions import BILLING_ROUTE, authorization as seq_authorization


pytestmark = pytest.mark.postgres
APPROVE = "SELECT rm.approve_squad_run(%s,%s,%s)"
READ_RUN = "SELECT rm.read_squad_run(%s)"
DUE = "SELECT rm.due_squad_runs(10)"
WAKE = "SELECT rm.next_squad_wakeup()"
BEGIN_BRANCH = "SELECT rm.begin_squad_branch(%s,%s,%s,60)"
FINISH_BRANCH = "SELECT rm.finish_squad_branch(%s,%s,%s,%s,%s,%s,%s)"
RETRY_BRANCH = "SELECT rm.retry_squad_branch(%s,%s)"
JOIN_BRANCHES = "SELECT rm.join_squad_branches(%s,%s,%s,%s,%s,%s)"


PAPER_A = "11111111-1111-4111-8111-111111111111"
PAPER_B = "22222222-2222-4222-8222-222222222222"


def _literature_authorization(
    human,
    workspace,
    *,
    max_concurrency=2,
    partial_policy="require_all",
    token_budget=None,
    inputs=None,
):
    from psycopg.types.json import Jsonb

    offer_id = uuid4()
    pins = (
        inputs
        if inputs is not None
        else [
            {"reference_id": PAPER_A, "sha256": "1" * 64, "source_id": str(workspace)},
            {"reference_id": PAPER_B, "sha256": "2" * 64, "source_id": str(workspace)},
        ]
    )
    direction = {
        **DIRECTION,
        "required_capabilities": ["research.draft", "delivery.review"],
        "claim_id": None,
        "proof_note": None,
    }
    value(human, OFFER, workspace, offer_id, Jsonb(direction), Jsonb(pins))

    roles = ["executor", "reviewer"]
    profiles = [
        {
            "id": str(uuid4()),
            "name": role,
            "revision": 1,
            "connection_id": str(uuid4()),
            "instructions": f"{role} rules",
        }
        for role in roles
    ]
    second_researcher = {
        "id": str(uuid4()),
        "name": "researcher-b",
        "revision": 1,
        "connection_id": profiles[0]["connection_id"],
        "instructions": "researcher-b rules",
    }
    connections = [
        {
            "id": p["connection_id"],
            "provider": "openai-compatible",
            "model": "fixture",
            "fingerprint": fingerprint(p["id"]),
            "status": "connected",
        }
        for p in profiles
    ]
    squad = {
        "id": str(uuid4()),
        "name": "Lit Squad",
        "revision": 1,
        "template_id": LITERATURE_TEMPLATE_ID,
        "template_version": 1,
        "executor_id": profiles[0]["id"],
        "reviewer_id": profiles[1]["id"],
    }
    base_plan = workbench_squads._resolve(
        str(workspace),
        squad,
        {"id": str(offer_id), "direction": direction, "inputs": pins},
        profiles,
        connections,
    )["plan"]
    template = {
        **base_plan["template"],
        "max_concurrency": max_concurrency,
        "partial_policy": partial_policy,
    }
    if token_budget is not None:
        template["token_budget"] = token_budget
    branches = [
        {
            "branch_key": "subq-a",
            "agent_id": profiles[0]["id"],
            "subquestion": "Compare stationary sample complexity evidence.",
        },
        {
            "branch_key": "subq-b",
            "agent_id": second_researcher["id"],
            "subquestion": "Compare distribution-shift sample complexity evidence.",
        },
    ]
    plan = {key: val for key, val in base_plan.items() if key != "id"}
    plan["template"] = template
    plan["branches"] = branches
    plan["id"] = fingerprint(plan)

    run_id = uuid4()
    scopes = {
        role: {
            "agent_id": p["id"],
            "agent_revision": 1,
            "agent_name": role,
            "connection": {
                "id": c["id"],
                "fingerprint": c["fingerprint"],
                "provider": "openai-compatible",
                "model": "fixture",
            },
            "mode": "draft" if role == "executor" else "review",
            "execution_version": 1,
            "receipt_version": 1,
            "tools": ["read_work", "read_input_pins", "read_delivery"],
            "request_sha256": fingerprint({"run_id": str(run_id), "plan_id": plan["id"], "role": role}),
            "role_instructions_sha256": fingerprint(p["instructions"]),
            "billing_route_sha256": fingerprint(BILLING_ROUTE),
            "instructions": direction["deliverable"],
            "criteria": direction["acceptance_criteria"],
            "title": direction["title"],
            "external": True,
            "limits": {"wall_seconds": 30, "max_output_tokens": 250, "output_token_limit_enforced": True},
        }
        for role, p, c in zip(roles, profiles, connections, strict=True)
    }
    return run_id, plan, scopes, squad, profiles, second_researcher, connections, direction, pins


@pytest.fixture
def project():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0093")
        with (
            project_logins(dsn) as logins,
            psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
            psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
        ):
            workspace, _ = bind(human)
            seq_run_id, seq_plan, seq_scopes = seq_authorization(human, workspace)
            pre_upgrade = value(
                human, APPROVE, seq_run_id, psycopg.types.json.Jsonb(seq_plan), psycopg.types.json.Jsonb(seq_scopes)
            )
            upgrade(dsn)
            post_upgrade = value(human, READ_RUN, seq_run_id)
            assert post_upgrade == pre_upgrade
            assert "branches" not in post_upgrade
            yield dsn, workspace, logins, human, scheduler, seq_run_id


def test_migration_and_branch_role_boundaries(project):
    import psycopg
    from psycopg.types.json import Jsonb

    _, workspace, _, human, scheduler, _ = project
    run_id, plan, scopes, _, _, _, _, _, _ = _literature_authorization(human, workspace)

    # Rejects branch researcher equal to reviewer and invalid concurrency.
    bad_plan = {
        **plan,
        "branches": [
            {"branch_key": "subq-a", "agent_id": scopes["reviewer"]["agent_id"], "subquestion": "invalid"},
            {"branch_key": "subq-b", "agent_id": scopes["executor"]["agent_id"], "subquestion": "valid"},
        ],
    }
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        value(human, APPROVE, uuid4(), Jsonb(bad_plan), Jsonb(scopes))

    bad_conc = {**plan, "template": {**plan["template"], "max_concurrency": 9}}
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        value(human, APPROVE, uuid4(), Jsonb(bad_conc), Jsonb(scopes))

    approved = value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))
    assert len(approved["branches"]) == 2
    assert {b["state"] for b in approved["branches"]} == {"pending"}

    # Role separation: human cannot begin/finish/join branches; scheduler cannot retry.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(human, BEGIN_BRANCH, run_id, "subq-a", uuid4())
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(scheduler, RETRY_BRANCH, run_id, "subq-a")


def test_same_scheduler_runs_sequential_and_parallel_presets(project, monkeypatch, tmp_path):
    from psycopg.types.json import Jsonb

    dsn, workspace, logins, human, scheduler, seq_run_id = project
    monkeypatch.setenv("RM_SCHEDULER_DSN", logins["RM_SCHEDULER_DSN"])
    monkeypatch.setenv("RM_DATA_DIR", str(tmp_path))
    import psycopg
    from psycopg.rows import dict_row

    # Build a minimal Store matching the Workbench runtime using dict_row connections.
    conns = {
        "human": psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True, row_factory=dict_row),
        "scheduler": psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True, row_factory=dict_row),
    }
    try:

        class LocalStore:
            workspace_id = workspace

            @staticmethod
            def json(data):
                return Jsonb(data)

            @staticmethod
            def query(role, statement, *params):
                return conns[role].execute(statement, params).fetchall()

        human_store = LocalStore()
        artifacts = Artifacts(tmp_path / "artifacts")
        monkeypatch.setattr(workbench_squad_runs.work, "_artifacts", lambda: artifacts)

        @contextmanager
        def fake_before_submission(mark):
            mark(human_store, None)
            yield

        monkeypatch.setattr(workbench_squad_runs.project_budget, "before_submission", fake_before_submission)
        monkeypatch.setattr(workbench_squad_runs.project_budget, "route", lambda config: BILLING_ROUTE)
        monkeypatch.setattr(workbench_squad_runs.project_budget, "would_exceed_monthly_limit", lambda *args: False)

        # Approve the parallel literature run alongside the pre-upgrade sequential run.
        run_id, plan, scopes, squad, profiles, second_researcher, connections, direction, pins = (
            _literature_authorization(
                human,
                workspace,
                max_concurrency=2,
            )
        )
        value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))
        all_profiles = {p["id"]: p for p in [*profiles, second_researcher]}
        conn_map = {
            c["id"]: (
                ModelConfig(
                    "openai-compatible",
                    "fixture",
                    "fixture",
                    "http://127.0.0.1:9",
                    max_output_tokens=250,
                    timeout_seconds=30,
                ),
                {k: c[k] for k in ("id", "provider", "model", "fingerprint")},
            )
            for c in connections
        }
        registry = SimpleNamespace(
            resolve=conn_map.__getitem__,
            use=lambda cid: nullcontext(conn_map[cid]),
            list=lambda: connections,
        )
        agents = SimpleNamespace(
            agents=SimpleNamespace(list=lambda: list(all_profiles.values())),
            registry=registry,
            _agent=all_profiles.__getitem__,
        )

        class StubSquads:
            def resolve_offer(self, store, squad_id, offer, profs, reg):
                return workbench_squads._resolve(str(workspace), squad, offer, profiles, connections)

            def role_instructions(self, store, squad_id, role, base):
                return base

        branch_calls = []
        call_lock = Lock()

        def run_branch(run, branch):
            with call_lock:
                branch_calls.append((branch["branch_key"], branch["agent_id"]))
            if branch["branch_key"] == "subq-a":
                return (
                    {
                        "citations": [
                            {"reference_id": PAPER_A, "sha256": "1" * 64, "passage": "Alpha supports reuse."}
                        ],
                        "findings": [
                            {
                                "topic": "reuse",
                                "stance": "supports",
                                "claim": "Works on stationary data.",
                                "citations": [],
                            }
                        ],
                    },
                    {"input_tokens": 50, "output_tokens": 25},
                )
            return (
                {
                    "citations": [
                        {"reference_id": PAPER_A, "sha256": "1" * 64, "passage": "Alpha supports reuse."},
                        {"reference_id": PAPER_B, "sha256": "2" * 64, "passage": "Beta contradicts under shift."},
                    ],
                    "findings": [
                        {"topic": "reuse", "stance": "contradicts", "claim": "Fails under shift.", "citations": []}
                    ],
                },
                {"input_tokens": 60, "output_tokens": 30},
            )

        observed_review_packets = []

        def fake_complete(config, service, system, outgoing, max_tokens, timeout):
            stage = outgoing["stage"]
            if stage == "review":
                deliveries = outgoing["deliveries"]
                if "reviewer_packet" in deliveries[0]["delivery"]:
                    observed_review_packets.append(deliveries[0]["delivery"]["reviewer_packet"])
                return SimpleNamespace(
                    output={
                        "summary": "Reviewed merged literature",
                        "body": "Verified versions and conflict.",
                        "decision": "accept",
                    },
                    metadata={"input_tokens": 40, "output_tokens": 20},
                )
            return SimpleNamespace(
                output={"summary": f"Completed {stage}", "body": "Sequential delivery."},
                metadata={"input_tokens": 20, "output_tokens": 10},
            )

        monkeypatch.setattr(workbench_squad_runs, "complete_structured", fake_complete)
        monkeypatch.setattr(workbench_squad_runs.issues, "verify_inputs", lambda *args: None)
        monkeypatch.setattr(
            workbench_squad_runs.issues,
            "read_offer_direction",
            lambda store, oid: {"id": str(oid), "direction": direction, "inputs": pins},
        )

        scheduler_runner = workbench_squad_runs.SquadRuns(
            StubSquads(),
            agents,
            verified_inputs=lambda refs: {
                "files": [
                    {"reference_id": PAPER_A, "sha256": "1" * 64, "status": "available"},
                    {"reference_id": PAPER_B, "sha256": "9" * 64, "status": "available"},
                ]
            },
            branch_executor=run_branch,
        )

        # Cancel the pre-upgrade sequential run first via block_squad_run so the literature run executes,
        # then run a fresh sequential run through the same scheduler instance.
        value(scheduler, "SELECT rm.block_squad_run(%s,'execute','cancelled',%s)", seq_run_id, uuid4())
        # Literature run: poll 1 runs both branches in parallel and joins into review; poll 2 runs independent review.
        worker = uuid4()
        assert scheduler_runner.poll(human_store, worker) == 0
        mid = value(human, READ_RUN, run_id)
        assert mid["stage"] == "review" and mid["state"] == "ready"
        assert sorted(key for key, _ in branch_calls) == ["subq-a", "subq-b"]
        assert len({agent for _, agent in branch_calls}) == 2
        assert len(mid["steps"]) == 1 and mid["steps"][0]["stage"] == "execute"

        assert scheduler_runner.poll(human_store, worker) == 0
        done = value(human, READ_RUN, run_id)
        assert (done["state"], done["stage"], done["outcome"]) == ("completed", "report", "passed")
        assert len(observed_review_packets) == 1
        packet = observed_review_packets[0]
        assert len(packet["cited_versions"]) == 2
        assert len(packet["disagreements"]) == 1
        assert packet["source_issues"] == [
            {
                "reference_id": PAPER_B,
                "pinned_sha256": "2" * 64,
                "current_sha256": "9" * 64,
                "status": "changed",
            }
        ]
        assert value(scheduler, DUE) == []

        # Now drive a sequential run through the SAME scheduler object.
        seq_offer_id = uuid4()
        value(human, OFFER, workspace, seq_offer_id, Jsonb(direction), Jsonb([]))
        seq_squad = {
            **squad,
            "id": str(uuid4()),
            "template_id": "execute-and-review",
        }
        seq_plan = workbench_squads._resolve(
            str(workspace),
            seq_squad,
            {"id": str(seq_offer_id), "direction": direction, "inputs": []},
            profiles,
            connections,
        )["plan"]
        seq_run_2 = uuid4()
        seq_scopes_2 = {
            role: {
                **scopes[role],
                "request_sha256": fingerprint({"run_id": str(seq_run_2), "plan_id": seq_plan["id"], "role": role}),
            }
            for role in ("executor", "reviewer")
        }
        value(human, APPROVE, seq_run_2, Jsonb(seq_plan), Jsonb(seq_scopes_2))

        seq_squads = SimpleNamespace(
            resolve_offer=lambda store, sid, offer, profs, reg: workbench_squads._resolve(
                str(workspace),
                seq_squad,
                offer,
                profiles,
                connections,
            ),
            role_instructions=lambda store, sid, role, base: base,
        )
        monkeypatch.setattr(
            workbench_squad_runs.issues,
            "read_offer_direction",
            lambda store, oid: {"id": str(oid), "direction": direction, "inputs": []},
        )
        scheduler_runner.squads = seq_squads
        assert scheduler_runner.poll(human_store, worker) == 0  # execute
        assert scheduler_runner.poll(human_store, worker) == 0  # review (accept)
        seq_done = value(human, READ_RUN, seq_run_2)
        assert (seq_done["state"], seq_done["stage"], seq_done["outcome"]) == ("completed", "report", "passed")
        assert "branches" not in seq_done
    finally:
        for conn in conns.values():
            conn.close()


def test_restart_selective_retry_concurrency_and_policies(project):
    import psycopg
    from psycopg.types.json import Jsonb

    _, workspace, _, human, scheduler, _ = project
    run_id, plan, scopes, _, _, _, _, _, _ = _literature_authorization(human, workspace, max_concurrency=1)
    value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))

    worker_1 = uuid4()
    claimed_a = value(scheduler, BEGIN_BRANCH, run_id, "subq-a", worker_1)
    assert claimed_a["state"] == "running"
    # max_concurrency=1 blocks subq-b while subq-a holds a live lease.
    assert value(scheduler, BEGIN_BRANCH, run_id, "subq-b", worker_1) is None

    receipt_a = "a" * 64
    after_a = value(
        scheduler,
        FINISH_BRANCH,
        run_id,
        "subq-a",
        worker_1,
        receipt_a,
        Jsonb({"citations": [], "findings": []}),
        None,
        Jsonb({"input_tokens": 10, "output_tokens": 5}),
    )
    # Completed branch A survives a scheduler restart with a new worker ID.
    worker_2 = uuid4()
    claimed_b = value(scheduler, BEGIN_BRANCH, run_id, "subq-b", worker_2)
    assert claimed_b["attempt_no"] == 1
    value(
        scheduler,
        FINISH_BRANCH,
        run_id,
        "subq-b",
        worker_2,
        None,
        None,
        "transient_timeout",
        Jsonb({"input_tokens": 5, "output_tokens": 5}),
    )

    # Selective retry refuses completed branch A and retries only failed branch B.
    with pytest.raises(psycopg.errors.CheckViolation):
        value(human, RETRY_BRANCH, run_id, "subq-a")
    retried = value(human, RETRY_BRANCH, run_id, "subq-b")
    branches = {b["branch_key"]: b for b in retried["branches"]}
    assert branches["subq-a"]["state"] == "completed"
    assert branches["subq-a"]["result_sha256"] == receipt_a
    assert branches["subq-b"]["state"] == "pending"
    assert branches["subq-b"]["attempt_no"] == 2

    worker_3 = uuid4()
    claimed_b2 = value(scheduler, BEGIN_BRANCH, run_id, "subq-b", worker_3)
    assert claimed_b2["task_id"] == claimed_b["task_id"]
    assert claimed_b2["attempt_no"] == 2
    value(
        scheduler,
        FINISH_BRANCH,
        run_id,
        "subq-b",
        worker_3,
        "b" * 64,
        Jsonb({"citations": [], "findings": []}),
        None,
        Jsonb({"input_tokens": 8, "output_tokens": 4}),
    )
    # Check due_squad_runs picks up all-settled run ready to join.
    due = value(scheduler, DUE)
    assert any(item["id"] == str(run_id) for item in due)
    joined = value(scheduler, JOIN_BRANCHES, run_id, uuid4(), "c" * 64, "d" * 64, "e" * 64, worker_3)
    assert joined["stage"] == "review" and joined["state"] == "ready"
    assert {b["branch_key"]: b["result_sha256"] for b in joined["branches"]} == {
        "subq-a": receipt_a,
        "subq-b": "b" * 64,
    }
    assert after_a["branches"][0]["result_sha256"] == receipt_a

    # require_all policy blocks when a branch fails.
    r_req, p_req, s_req, _, _, _, _, _, _ = _literature_authorization(human, workspace, partial_policy="require_all")
    value(human, APPROVE, r_req, Jsonb(p_req), Jsonb(s_req))
    w = uuid4()
    value(scheduler, BEGIN_BRANCH, r_req, "subq-a", w)
    value(scheduler, BEGIN_BRANCH, r_req, "subq-b", w)
    value(scheduler, FINISH_BRANCH, r_req, "subq-a", w, "1" * 64, Jsonb({"citations": [], "findings": []}), None, None)
    value(scheduler, FINISH_BRANCH, r_req, "subq-b", w, None, None, "boom", None)
    blocked = value(scheduler, JOIN_BRANCHES, r_req, uuid4(), "2" * 64, "3" * 64, "4" * 64, w)
    assert (blocked["state"], blocked["stage"], blocked["outcome"]) == ("blocked", "report", "branch_failed")

    # allow_partial policy proceeds to review when at least one branch completes.
    r_par, p_par, s_par, _, _, _, _, _, _ = _literature_authorization(human, workspace, partial_policy="allow_partial")
    value(human, APPROVE, r_par, Jsonb(p_par), Jsonb(s_par))
    w2 = uuid4()
    value(scheduler, BEGIN_BRANCH, r_par, "subq-a", w2)
    value(scheduler, BEGIN_BRANCH, r_par, "subq-b", w2)
    value(scheduler, FINISH_BRANCH, r_par, "subq-a", w2, "5" * 64, Jsonb({"citations": [], "findings": []}), None, None)
    value(scheduler, FINISH_BRANCH, r_par, "subq-b", w2, None, None, "boom", None)
    proceeded = value(scheduler, JOIN_BRANCHES, r_par, uuid4(), "6" * 64, "7" * 64, "8" * 64, w2)
    assert (proceeded["state"], proceeded["stage"]) == ("ready", "review")
