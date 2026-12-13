# SPDX-License-Identifier: Apache-2.0
"""Exercise every current workbench API route with an actual project database."""

from hashlib import sha256
from http.client import HTTPConnection
from importlib.resources import files
import json
import os
from threading import Thread
from types import SimpleNamespace
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest

from research_multiplier import general_lean, production
from research_multiplier.cli import main
from research_multiplier.models import connections
from research_multiplier.policy import lean_budget
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.lean_progress import hold_lean_pass, pending_lean_passes
from research_multiplier.storage.postgres import DatabaseOperationError, Store, bind_workspace
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import (
    formalization, intake, literature, research_plans, research_review, runtime, workbench_project_canvas, workbench_proof_drafts,
    workbench_proof_tasks,
)
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.postgres

ACTOR = "Workbench fixture"
REASON = "Reviewed the synthetic fixture."
TITLE = "Restricted workbench fixture"


def _document(value):
    return json.dumps(value).encode()


def _approved_statement(*, title=TITLE, sensitivity="restricted", premise=None):
    target = _document({
        "title": title,
        "domain": "lean-core",
        "sensitivity": sensitivity,
        "statement": "Zero is equal to itself." if sensitivity == "restricted" else "One is equal to itself.",
        "formal": {"lean": {"proposition": "(0 : Nat) = 0" if sensitivity == "restricted" else "(1 : Nat) = 1"}},
    })
    starting_basis = _document({"items": [{
        "kind": "hypothesis",
        "natural": premise or (
            "The fixture assumes True." if sensitivity == "restricted" else "The public fixture uses True."
        ),
        "formal": {"lean": {"proposition": "True"}},
    }]})
    with Store() as store:
        preview = intake.preview_target(store, target)
        frozen = intake.freeze_target(store, target, preview["target_sha256"], ACTOR, REASON)
        draft = intake.draft(store, starting_basis, target_id=frozen["id"])
        intake.confirm(store, draft["id"], draft["intake_sha256"],
                       {"i1": {"action": "accept", "reason": REASON}}, ACTOR, REASON)

        packet_id = intake.target(store, frozen["id"])["packet_id"]
        packet = formalization.read(store, "id", packet_id)
        contract = store.frozen(packet["claim_id"])
        goal, hypotheses = general_lean._target(json.loads(contract["contract_bytes"]))
        source = general_lean._type_source(goal, hypotheses).encode()
        # The statement has synthetic runtime hashes and receives no Lean receipt.
        fixture_hash = sha256(b"workbench fixture environment").hexdigest()
        body = {
            "theorem": general_lean.THEOREM,
            "candidate_theorem": general_lean.CANDIDATE,
            "checker": general_lean.CHECKER,
            "theorem_type": goal,
            "trusted_source": Artifacts(paths.object_store(), workspace=False).put_bytes(source),
            "environment": {
                "toolchain": general_lean.TOOLCHAIN,
                "sha256": fixture_hash,
                "inputs": {
                    "driver": fixture_hash,
                    "compiler": fixture_hash,
                    "native_runtime_policy": "native-lean-v1",
                    "native_runtime_sha256": fixture_hash,
                },
            },
            "scope": {
                "principal_packet_sha256": packet["packet_sha256"],
                "claim_contract_sha256": contract["contract_sha256"],
                "lean_hypotheses": hypotheses,
            },
        }
        statement = store.query("human", "SELECT * FROM rm.propose_lean_core_statement(%s,%s)",
                                packet_id, store.json(body))[0]
        store.query("human", "SELECT rm.confirm_lean_statement(%s,%s,%s,%s,%s)",
                    statement["id"], statement["version"], statement["statement_sha256"], ACTOR, REASON)
    return str(packet["claim_id"]), str(statement["id"])


def _pending_evidence(workspace):
    packet = formalization.draft(
        {"vertices": ["a", "b"], "edges": [["a", "b"]], "colors": 2},
        "Synthetic two-colourable graph",
        domain="graph-coloring",
    )
    formalization.confirm(packet["id"], packet["version"], packet["packet_sha256"], [], ACTOR, REASON)
    directory, _ = production.run_formalized(packet["id"], workspace / "runs" / "claims", strategy="program")
    return json.loads((directory / "run.json").read_text())["evidence_id"]


@pytest.fixture
def workbench(tmp_path, monkeypatch, request):
    with disposable_project_logins(revision=getattr(request, "param", "head")) as logins:
        for name in tuple(os.environ):
            if name.startswith("RM_"):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
            claim_id, statement_id = _approved_statement()
            evidence_id = _pending_evidence(workspace)
        with WorkbenchServer(workspace, claim_id=claim_id, port=0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield server, claim_id, statement_id, evidence_id
            finally:
                server.shutdown()
                thread.join()


def _request(server, method, path, *, body=None, status=200, headers=None, response_headers=None):
    headers = {"X-RM-Session": server.session, **(headers or {})}
    if method == "POST":
        headers.update({"Origin": server.origin, "Content-Type": "application/json"})
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=20)
    try:
        connection.request(method, path, body=None if body is None else _document(body), headers=headers)
        response = connection.getresponse()
        payload = json.loads(response.read())
        assert response.status == status, (method, path, response.status)
        if response_headers is not None:
            response_headers.update(response.getheaders())
        return payload
    finally:
        connection.close()


def test_automation_approval_and_pause_are_bound_to_the_reviewed_revision(workbench, monkeypatch):
    server, claim, statement, _ = workbench
    launches = []

    def start_worker(identifier, connected_model=False, route_slots=1):
        launches.append(identifier)
        return True

    monkeypatch.setattr(server, "_start_worker", start_worker)
    lean, _ = _request(server, "GET", "/api/automation")["templates"]
    row = next(candidate for candidate in lean["claims"] if candidate["claim_id"] == claim)
    draft = {"claim_id": claim, "packet_id": row["packet_id"], "lean_statement_id": statement,
             "template": "lean-reuse", "priority": 5}
    rule = _request(server, "POST", "/api/automation/propose", body=draft)
    assert rule["priority"] == 5 and not rule["approved"] and rule["pause_revision"] == 0
    approval = {"policy_id": rule["policy_id"], "fingerprint": rule["fingerprint"], "reason": REASON}
    pause = {**approval, "revision": 0, "paused": True}
    approve_url, pause_url = "/api/automation/approve", "/api/automation/pause"
    _request(server, "POST", pause_url, body=pause, status=409)
    _request(server, "POST", approve_url, body={**approval, "fingerprint": "0" * 64}, status=409)
    assert launches == []
    assert _request(server, "POST", approve_url, body=approval)["run"] == "started"
    _request(server, "POST", pause_url, body=pause, headers={"X-RM-Session": "wrong-project"}, status=403)
    _request(server, "POST", pause_url, body={**pause, "revision": False}, status=400)
    paused = _request(server, "POST", pause_url, body=pause)
    assert paused["state"] == "paused" and paused["pause_revision"] == 1
    schemas = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    fields = schemas["components"]["schemas"]
    Draft202012Validator(fields["AutomationPauseRequest"], format_checker=FormatChecker()).validate(pause)
    pause_result = Draft202012Validator(fields["AutomationPauseReview"], format_checker=FormatChecker())
    pause_result.validate(paused)
    duplicate = _request(server, "POST", approve_url, body=approval)
    assert duplicate["run"] == "already" and duplicate["paused"]
    proof = _request(server, "GET", "/api/proof-task?claim=" + claim)
    assert proof["blocker"] == "proof_task.paused" and not proof["can_start"]
    command = {"claim_id": claim, "token": proof["scope"]["token"], "reason": REASON, "model_rounds": 0}
    _request(server, "POST", "/api/proof-task/start", body=command, status=409)
    resume = {**pause, "paused": False, "revision": 1}
    _request(server, "POST", pause_url, body={**resume, "fingerprint": "0" * 64}, status=409)
    resumed = _request(server, "POST", pause_url, body=resume)
    pause_result.validate(resumed)
    assert not resumed["paused"] and resumed["pause_revision"] == 2
    _request(server, "POST", pause_url, body=pause, status=409)
    assert launches == [rule["policy_id"]]
    # A deliberate continuation must preserve the signed custom priority, even through Proof task.
    assert _request(server, "POST", "/api/proof-task/start", body=command) == {"policy_id": rule["policy_id"]}
    _request(server, "POST", "/api/automation/stop", body={"policy_id": rule["policy_id"], "reason": REASON})
    _request(server, "POST", pause_url, body={**pause, "revision": 2}, status=409)
    assert launches == [rule["policy_id"]] * 2


def test_on_device_route_settings_match_the_cli_policy_and_resume(workbench, monkeypatch, capsys):
    server, claim, statement, _ = workbench
    profile = "RESEARCH_MULTIPLIER_PRIVATE_LEAN_AUTHOR_"
    for key, value in {"PROVIDER": "ollama-native", "MODEL": "fixture", "FAMILY": "fixture"}.items():
        monkeypatch.setenv(profile + key, value)
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        [anchor] = store.query("human", "SELECT packet_id FROM rm.lean_statement_status WHERE id = %s", statement)
    command = ["--workspace", str(server.workspace), "advance", "propose", "--for-packet", str(anchor["packet_id"]),
               "--lean-model-rounds", "2", "--lean-route-parallelism", "2", "--lean-route-stall-limit", "1",
               "--confirm-local"]
    assert main(command) == 0
    cli_policy = json.loads(capsys.readouterr().out)
    [lean, _] = _request(server, "GET", "/api/automation")["templates"]
    assert any(row["claim_id"] == claim and row.get("local_routes") for row in lean["claims"])
    view = _request(server, "GET", "/api/proof-task?claim=" + claim)
    assert view["policy"] is None
    command = {"claim_id": claim, "token": view["scope"]["token"], "reason": REASON, "model_rounds": 2,
               "route_parallelism": 2, "route_stall_limit": 1}
    launches = []

    def start_worker(identifier, connected_model=False, route_slots=1):
        launches.append((identifier, connected_model, route_slots))
        return True

    monkeypatch.setattr(server, "_start_worker", start_worker)
    for _ in range(2):
        assert _request(server, "POST", "/api/proof-task/start", body=command) == {"policy_id": cli_policy["id"]}
    persisted = _request(server, "GET", "/api/proof-task?claim=" + claim)["policy"]
    assert persisted["fingerprint"] == cli_policy["policy_sha256"]
    assert (persisted["model_rounds"], persisted["route_parallelism"], persisted["route_stall_limit"]) == (2, 2, 1)
    approved = _request(server, "POST", "/api/automation/approve", body={
        "policy_id": cli_policy["id"], "fingerprint": cli_policy["policy_sha256"], "reason": REASON,
    })
    assert approved["model_rounds"] == 2 and approved["route_parallelism"] == 2 and approved["route_stall_limit"] == 1
    # Only the explicit Proof task requests start or continue the signed model search.
    assert approved["run"] == "already"
    assert launches == [(cli_policy["id"], False, 2)] * 2


def test_workbench_canvas_links_leave_recorded_proof_dependencies_intact(workbench, tmp_path, monkeypatch):
    server, claim, *_ = workbench
    monkeypatch.setattr(server, "project_canvas",
                        workbench_project_canvas.ProjectCanvas(server.workspace, settings_file=tmp_path / "canvas.sqlite3"))
    with paths.use_workspace(server.workspace, strict=True):
        other, _ = _approved_statement(title="Second canvas fixture", sensitivity="public")
        with Store() as store:
            recent = store.query("human", """
                SELECT rm.create_claim(
                    c.contract_snapshot || jsonb_build_object(
                        'claim_id', gen_random_uuid(), 'title', 'Newer canvas fixture ' || numbered.number
                    )
                ) AS id
                FROM rm.claims c CROSS JOIN generate_series(1, 100) numbered(number)
                WHERE c.id = %s
            """, claim)
            store.query("human", """
                SELECT rm.freeze_claim(id, %s, %s) FROM unnest(%s::uuid[]) AS copies(id)
            """, ACTOR, REASON, [row["id"] for row in recent])
    endpoint = "/api/project-canvas"
    recent_claims = _request(server, "GET", "/api/claims")["claims"]
    project_claims = _request(server, "GET", endpoint + "/claims")["claims"]
    assert len(recent_claims) == 100
    assert claim not in {item["id"] for item in recent_claims}
    assert {item["id"] for item in project_claims} >= {claim, other}
    assert [{key: value for key, value in item.items() if key not in {"obligations", "assurance", "uses"}}
            for item in project_claims[:100]] == recent_claims
    assert all(item["obligations"] == {"verified": 0, "total": 0} for item in project_claims)
    before = _request(server, "GET", f"/api/graph?claim={claim}")
    # #356: the graph carries the claim's ledger; a claim without Lean history has an empty one.
    assert before["ledger"] == {"lemmas": [], "tried_routes": [], "counts": {"lemmas": 0, "tried_routes": 0}}
    absent = {"action": "link", "source": claim, "target": str(uuid4())}
    assert _request(server, "POST", endpoint, body=absent, status=409) == {"error": "project_canvas.missing"}
    assert _request(server, "POST", endpoint, body={**absent, "target": other})["links"] == [
        {"source": claim, "target": other, "directed": True},
    ]
    after = _request(server, "GET", f"/api/graph?claim={claim}")
    assert after["nodes"] == before["nodes"]
    assert after["edges"] == before["edges"]


def test_canvas_foundations_read_exact_frozen_basis_versions(workbench):
    server, *_ = workbench
    canvas = "/api/project-canvas"
    endpoint = canvas + "/foundations"
    before = _request(server, "GET", endpoint)
    proposition = {"lean": {"proposition": "True"}}
    source_sha = sha256(b"synthetic foundation source").hexdigest()

    def admit(store, key, kind, title, **fields):
        body = {"kind": kind, "natural": title, "formal": proposition, **fields}
        item, = store.query("human", "SELECT * FROM rm.propose_formal_item(%s,%s)", key, store.json(body))
        store.query("human", "SELECT rm.approve_formal_item(%s,%s,%s,%s)",
                    item["id"], item["version_sha256"], ACTOR, REASON)
        return item

    def freeze(store, title, *items):
        versions = [str(item["id"]) for item in items]
        frame, = store.query("human", "SELECT * FROM rm.create_research_goal(%s)", store.json({
            "title": title, "domain": "lean-core", "objective": "Check a synthetic basis.",
            "sensitivity": "restricted", "basis_version_ids": versions,
        }))
        store.query("human", "SELECT rm.confirm_research_goal(%s,%s,%s,%s)",
                    frame["id"], frame["frame_sha256"], ACTOR, REASON)
        candidate, = store.query("human", "SELECT * FROM rm.propose_research_conjecture(%s,%s)",
                                 frame["id"], store.json({
            "statement": "The fixture proposition holds.", "formal": proposition,
            "provenance": {"kind": "human", "basis_version_ids": versions},
        }))
        selected, = store.query("human", "SELECT * FROM rm.select_research_conjecture(%s,%s,%s,%s)",
                                candidate["id"], candidate["conjecture_sha256"], ACTOR, REASON)
        return str(selected["claim_id"])

    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        old = admit(store, "fixture:definition", "definition", "First definition wording.")
        shared = admit(store, "fixture:hypothesis", "hypothesis", "A shared hypothesis.",
                       source={"sha256": source_sha})
        theorem = admit(store, "fixture:theorem", "theorem", "An established theorem.")
        admit(store, "fixture:unused", "definition", "An unused definition.")
        first = freeze(store, "First foundation claim", old, shared, theorem)
        current = admit(store, "fixture:definition", "definition", "Second definition wording.")
        second = freeze(store, "Second foundation claim", current, shared)
        store.query("human", "SELECT rm.retire_verification_input(%s,%s,%s)", "source", source_sha, REASON)

    _request(server, "POST", canvas, body={"action": "move", "id": first, "x": 10, "y": 20})
    saved_canvas = _request(server, "POST", canvas, body={"action": "link", "source": first, "target": second})
    result = _request(server, "GET", endpoint)
    node_ids = {node["id"]: node for node in result["nodes"]}
    assert len(result["nodes"]) == len(node_ids) == len(before["nodes"]) + 3
    for item, status in ((old, "retired"), (current, "current"), (shared, "stale")):
        version_id = str(item["id"])
        assert node_ids[f"item:{version_id}"] == {
            "id": f"item:{version_id}", "title": item["body"]["natural"], "kind": item["body"]["kind"], "status": status,
            "reference": {"basis_version_id": version_id, "version": item["version"], "sha256": item["version_sha256"]},
        }
    links = {(edge["source"], edge["target"]) for edge in result["edges"]}
    assert len(result["edges"]) == len(links) == len(before["edges"]) + 4
    assert links == {(edge["source"], edge["target"]) for edge in before["edges"]} | {
        (f"item:{old['id']}", first), (f"item:{current['id']}", second),
        (f"item:{shared['id']}", first), (f"item:{shared['id']}", second),
    }
    library = _request(server, "GET", f"/api/library/item?version={old['id']}")
    assert library["id"] == str(old["id"]) and library["sha256"] == old["version_sha256"]
    assert _request(server, "GET", canvas) == saved_canvas


@pytest.mark.parametrize(("provider", "family"), [("codex-cli", "openai"), ("claude-code", "anthropic")])
def test_connected_proof_policy_checks_model_scope_and_budget(workbench, monkeypatch, provider, family):
    server, restricted_claim, *_ = workbench
    with paths.use_workspace(server.workspace, strict=True):
        claim, statement_id = _approved_statement(title="Public connected proof fixture", sensitivity="public")
    identity = {"id": str(uuid4()), "provider": provider, "model": "native-default", "fingerprint": "a" * 64}
    monkeypatch.setattr(workbench_proof_tasks, "_public_model_identity",
                        lambda identifier: identity if identifier == identity["id"] else None)
    selection = {key: identity[key] for key in ("id", "fingerprint")}
    view = server.proof_task(UUID(claim))
    assert view["external_model_allowed"] is True
    document = {"claim_id": claim, "token": view["scope"]["token"], "model_rounds": 1, "reason": REASON,
                "public_model": selection, "confirm_external": True}

    for unexpected, error in (
        ({"token": "b" * 64}, "stale"),
        ({"confirm_external": False}, "invalid"),
        ({"public_model": {**selection, "fingerprint": "b" * 64}}, "external_unavailable"),
    ):
        with pytest.raises(workbench_proof_tasks.ProofTaskError, match=rf"proof_task\.{error}"):
            server.write(workbench_proof_tasks.start, {**document, **unexpected})
    restricted = server.proof_task(UUID(restricted_claim))
    legacy = {"claim_id": restricted_claim, "token": restricted["scope"]["token"], "reason": REASON}
    with pytest.raises(workbench_proof_tasks.ProofTaskError, match="proof_task.external_unavailable"):
        server.write(workbench_proof_tasks.start, {**document, **legacy})
    legacy_id = UUID(server.write(workbench_proof_tasks.start, {**legacy, "model_rounds": 0})["policy_id"])
    policy_id = UUID(server.write(workbench_proof_tasks.start, document)["policy_id"])
    assert server.proof_task(UUID(claim))["policy"]["public_model"] == identity

    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        assert [item.policy_id for item in pending_lean_passes(store, 8, [policy_id, legacy_id])] == [legacy_id]
        assert pending_lean_passes(store, 8, None, public_model_policies=True) == []
        [selected] = pending_lean_passes(store, 8, [policy_id, legacy_id], public_model_policies=True)
        assert selected.policy_id == policy_id and selected.statement_id == UUID(statement_id)
        assert store.query("scheduler", "SELECT rm.lock_lean_progress(%s,%s) AS acquired",
                           policy_id, selected.inputs_sha256) == [{"acquired": False}]
        with hold_lean_pass(store, selected) as held:
            assert held is not None and held.settings().public_model == identity

        [statement] = store.query("human", "SELECT * FROM rm.lean_statement_status WHERE id = %s", statement_id)
        artifacts = Artifacts(paths.object_store(), workspace=False)
        proof = artifacts.put({"action": "proof", "proof": {"rfl": True}})
        body = statement["body"]
        subject = {"claim_id": claim, "contract_sha256": statement["contract_sha256"]}
        payload = {"lean_author": True, "lean_search": True, "formalization_id": str(statement["packet_id"]),
                   "formalization_sha256": body["scope"]["principal_packet_sha256"],
                   "author_statement_id": statement_id, "author_statement_sha256": statement["statement_sha256"],
                   "lean_progress_policy_id": str(policy_id), "public_model": identity, "input": proof}
        for unexpected in ({"public_model": {**identity, "provider": "anthropic"}},
                           {"author_statement_sha256": "b" * 64},
                           {"lean_progress_policy_id": str(legacy_id)}):
            with pytest.raises(DatabaseOperationError) as blocked:
                runtime.schedule(store, subject, "prove", {**payload, **unexpected}, 120, str(uuid4()), model_calls=1)
            assert blocked.value.state == "23514"

        job = runtime.schedule(store, subject, "prove", payload, 120, str(uuid4()), model_calls=1)
        [lease] = lean_budget.claim(store, "connected-fixture", 120, job["id"], retry=False)
        generation = lease["lease_generation"]
        model = {"provider": provider, "id": "reported-fixture", "family": family, "prompt_sha256": "c" * 64,
                 "parameters": {"requested_model": "native-default", "model_id_reported": True},
                 "input_tokens": 20, "output_tokens": 8}
        proposal = {"job_id": str(job["id"]), "subject": subject, "generation": generation, "role": "prove",
                    "context_sha256": proof["sha256"], "harness_version": runtime.HARNESS, "route_key": "public-v0a",
                    "finding": "numeric_observation", "artifact": proof, "transcript": proof}
        for unexpected in ({"provider": "anthropic"}, {"parameters": {"requested_model": "another-model"}}):
            with pytest.raises(DatabaseOperationError) as blocked:
                store.submit("prove", job["id"], "connected-fixture", generation,
                             {**proposal, "model": {**model, **unexpected}})
            assert blocked.value.state == "23514"
        store.submit("prove", job["id"], "connected-fixture", generation, {**proposal, "model": model})
        result = store.latest_attempt(job["id"])
        assert result["model_provider"] == provider and result["model_id"] == "reported-fixture"
        assert result["finding"] == "numeric_observation"

        second = runtime.schedule(store, subject, "prove", payload, 120, str(uuid4()), model_calls=1)
        with pytest.raises(lean_budget.Exhausted):
            lean_budget.claim(store, "connected-fixture", 120, second["id"], retry=False)
        server.write(workbench_proof_tasks.stop, {"claim_id": claim, "policy_id": str(policy_id), "reason": REASON})
        with pytest.raises(DatabaseOperationError) as blocked:
            lean_budget.claim(store, "connected-fixture", 120, second["id"], retry=False)
        assert blocked.value.state == "23514"
        assert pending_lean_passes(store, 1, [policy_id], public_model_policies=True) == []


def test_removing_a_connection_keeps_queued_proof_bound_to_its_original_model(workbench, monkeypatch, tmp_path):
    server, *_ = workbench
    monkeypatch.setattr(connections, "_settings_file", lambda: tmp_path / "models.sqlite")
    executable = tmp_path / "codex"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    executable.chmod(0o700)
    registry = connections.Registry()
    original = registry.add({"provider": "codex-cli", "model": "fixture-original", "binary": str(executable)})
    original_identity = registry.identity(original["id"])
    with paths.use_workspace(server.workspace, strict=True):
        claim, _ = _approved_statement(title="Queued connection replacement fixture", sensitivity="public")

    view = server.proof_task(UUID(claim))
    document = {"claim_id": claim, "token": view["scope"]["token"], "model_rounds": 1, "reason": REASON,
                "public_model": {key: original_identity[key] for key in ("id", "fingerprint")},
                "confirm_external": True}
    policy = server.write(workbench_proof_tasks.start, document)["policy_id"]

    replacement = registry.add({"provider": "codex-cli", "model": "fixture-replacement", "binary": str(executable)})
    replacement_identity = registry.identity(replacement["id"])
    registry.remove(original["id"])
    waiting = server.proof_task(UUID(claim))
    assert waiting["state"] == "waiting"
    assert waiting["blocker"] == "proof_task.external_unavailable"
    assert waiting["policy"]["id"] == policy and waiting["policy"]["public_model"] == original_identity

    new_document = {**document, "public_model": {key: replacement_identity[key] for key in ("id", "fingerprint")}}
    with pytest.raises(workbench_proof_tasks.ProofTaskError, match=r"proof_task\.external_unavailable"):
        server.write(workbench_proof_tasks.start, new_document)
    server.write(workbench_proof_tasks.stop, {"claim_id": claim, "policy_id": policy, "reason": REASON})
    new_policy = server.write(workbench_proof_tasks.start, new_document)["policy_id"]
    assert new_policy != policy
    assert server.proof_task(UUID(claim))["policy"]["public_model"] == replacement_identity


def test_proof_draft_reopens_and_is_consumed_only_by_exact_queue_request(workbench):
    server, claim, statement, _ = workbench
    node = "goal:" + claim
    path = f"/api/proof-drafts?claim_id={claim}&node_id={node}"
    activity = "/api/activity?claim=" + claim
    assert _request(server, "GET", activity)["proof_draft_available"]
    assert _request(server, "GET", path) == {"draft": None}

    text = "  Check the fixture assumption first.  "
    note = {"claim_id": claim, "node_id": node}
    record = _request(server, "POST", "/api/proof-drafts",
                      body={**note, "expected_revision": None, "text": text})["draft"]
    assert record["text"] == text
    with WorkbenchServer(server.workspace, port=0) as reopened:
        saved = reopened.read(workbench_proof_drafts.read, UUID(claim), node)["draft"]
        assert saved["revision"] == UUID(record["revision"])
        assert saved["text"] == text
    assert not _request(server, "GET", activity)["guidance"]

    endpoint = f"/api/v1/workspaces/{paths.workspace_id(server.workspace)}/research-issues/preview"
    scope = {"title": "Inspect the synthetic assumption", "deliverable": "One recorded finding",
             "acceptance_criteria": "Cite the checked assumption", "required_capabilities": ["verification.lean"]}
    proposal = {**scope, "proof_note": {**note, "draft_revision": record["revision"]}}
    expected = {"draft": {**proposal, "claim_id": claim, "question": text.strip()}}
    assert _request(server, "POST", endpoint, body=proposal) == expected
    inline = {**scope, "question": "Can the fixture assumption be weakened?", "claim_id": claim}
    assert _request(server, "POST", endpoint, body=inline) == {"draft": {**inline, "proof_note": None}}
    missing = _request(server, "POST", endpoint, body={**inline, "claim_id": str(uuid4())}, status=404)
    assert missing["error"]["code"] == "research_issue.not_found"
    assert _request(server, "GET", path) == {"draft": record}
    assert not _request(server, "GET", activity)["guidance"]

    queue = {**note, "statement_id": statement, "request_id": str(uuid4()),
             "text": text, "draft_revision": record["revision"]}
    _request(server, "POST", "/api/guidance", body={**queue, "statement_id": str(uuid4())}, status=409)
    assert _request(server, "GET", path) == {"draft": record}
    receipt = _request(server, "POST", "/api/guidance", body=queue)
    assert receipt["draft_consumed"] and receipt["text"] == text.strip()
    assert _request(server, "GET", path) == {"draft": None}

    updated = _request(server, "POST", "/api/proof-drafts",
                       body={**note, "expected_revision": None, "text": text})["draft"]
    stale = _request(server, "POST", endpoint, body=proposal, status=409)
    assert stale["error"]["code"] == "research_issue.stale"
    repeated = _request(server, "POST", "/api/guidance", body=queue)
    assert repeated["id"] == receipt["id"] and repeated["draft_consumed"] is False
    assert _request(server, "GET", path) == {"draft": updated}
    response = _request(server, "POST", "/api/proof-drafts/discard",
                        body={**note, "expected_revision": record["revision"]}, status=409)
    assert response["error"] == "proof_draft_conflict"
    assert _request(server, "POST", "/api/proof-drafts/discard",
                    body={**note, "expected_revision": updated["revision"]}) == {"draft": None}


def test_proof_draft_can_be_saved_before_lean_statement_confirmation(workbench):
    server, *_ = workbench
    target = _document({
        "title": "Unconfirmed proof draft fixture", "domain": "lean-core", "sensitivity": "public",
        "statement": "Every natural number equals itself.",
        "formal": {"lean": {"proposition": "∀ n : Nat, n = n"}},
    })
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        preview = intake.preview_target(store, target)
        frozen = intake.freeze_target(store, target, preview["target_sha256"], ACTOR, REASON)
        draft = intake.draft(store, b'{"items": []}', target_id=frozen["id"])
        intake.confirm(store, draft["id"], draft["intake_sha256"], {}, ACTOR, REASON)
        claim = str(intake.target(store, frozen["id"])["claim_id"])

    path = "/api/activity?claim=" + claim
    assert _request(server, "GET", path)["guidance_blocker"] == "scope"
    node = "goal:" + claim
    body = {"claim_id": claim, "node_id": node, "expected_revision": None, "text": "Check reflexivity."}
    _request(server, "POST", "/api/proof-drafts", body={**body, "node_id": "other-node"}, status=404)
    record = _request(server, "POST", "/api/proof-drafts", body=body)
    assert record["draft"]["text"] == body["text"]
    assert _request(server, "GET", f"/api/proof-drafts?claim_id={claim}&node_id={node}") == record
    assert _request(server, "GET", path)["guidance"] == []


@pytest.mark.parametrize("workbench", ["0081"], indirect=True)
def test_old_workbench_detects_unavailable_draft_storage(workbench):
    server, claim, _, _ = workbench
    assert not _request(server, "GET", "/api/activity?claim=" + claim)["proof_draft_available"]
    reply = _request(server, "GET", f"/api/proof-drafts?claim_id={claim}&node_id=goal:{claim}", status=503)
    assert reply == {"error": "proof_draft_unavailable"}


def test_handoff_previews_selected_scope_and_rejects_changed_notes(workbench, capsys, tmp_path):
    server, claim, statement, _ = workbench
    command = ["--workspace", str(server.workspace), "research", "handoff", "--claim", claim]
    assert main(command) == 0
    preview = json.loads(capsys.readouterr().out)
    [selected] = preview["snapshot"]["claims"]
    assert selected["graph"]["claim"]["id"] == claim
    assert "The fixture assumes True." in json.dumps(selected["scope"]["hypotheses"])
    assert "postgresql://" not in json.dumps(preview)

    server.add_guidance(UUID(claim), UUID(statement), uuid4(), "goal:" + claim, "Check this next.", "local", False)
    output = tmp_path / "handoff"
    assert main([*command, "--out", str(output), "--confirm", preview["snapshot_sha256"]]) == 2
    assert not output.exists()
    capsys.readouterr()

    assert main(command) == 0
    revised = json.loads(capsys.readouterr().out)
    assert revised["snapshot_sha256"] != preview["snapshot_sha256"]
    assert main([*command, "--out", str(output), "--confirm", revised["snapshot_sha256"]]) == 0
    for name in ("handoff.html", "handoff.md"):
        report = (output / name).read_text()
        assert "Check this next." in report
        assert "Synthetic two-colourable graph" not in report


def test_versioned_claims_matches_the_contract_and_legacy_snapshot(workbench, monkeypatch, capsys):
    server, claim_id, *_ = workbench
    workspace_id = paths.workspace_id(server.workspace)
    path = f"/api/v1/workspaces/{workspace_id}/claims"
    schemas = files("research_multiplier").joinpath("schemas")
    openapi = json.loads(schemas.joinpath("workbench.openapi.json").read_text(encoding="utf-8"))
    contract = openapi["paths"]["/api/v1/workspaces/{workspace_id}/claims"]["get"]
    success_schema = contract["responses"]["200"]["content"]["application/json"]["schema"]
    snapshot = Draft202012Validator({**success_schema, "components": openapi["components"]},
                                    format_checker=FormatChecker())
    error_contract = Draft202012Validator(json.loads(schemas.joinpath("error.schema.json").read_text(encoding="utf-8")))

    legacy = _request(server, "GET", "/api/claims")
    headers = {}
    current = _request(server, "GET", path, response_headers=headers)
    snapshot.validate(current)
    assert current == {
        "items": legacy["claims"], "next_cursor": None, "claim_id": legacy["claim_id"], "claim_codes": True,
    }
    assert legacy["claim_id"] == claim_id and legacy["claim_codes"] is True
    assert any(item["id"] == claim_id and item["title"] == TITLE for item in current["items"])
    assert UUID(headers["X-Request-Id"])
    entry = json.loads(capsys.readouterr().err)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": "/api/v1/workspaces/{workspace_id}/claims", "status": 200,
                     "request_id": headers["X-Request-Id"]}

    for target, status, code, request_headers in (
        (path.replace(str(workspace_id), str(uuid4())), 404, "claims.not_found", {}),
        (path, 401, "request.unauthenticated", {"X-RM-Session": "wrong"}),
        (path, 403, "request.forbidden", {"Origin": "http://foreign.example"}),
        (path + "?cursor=unexpected", 400, "claims.invalid_query", {}),
    ):
        response_headers = {}
        failure = _request(server, "GET", target, status=status, headers=request_headers,
                           response_headers=response_headers)
        error_contract.validate(failure)
        assert str(status) in contract["responses"]
        assert failure["error"]["code"] == code
        assert failure["error"]["request_id"] == response_headers["X-Request-Id"]
        assert TITLE not in json.dumps(failure)

    monkeypatch.setattr(server, "claim_id", None)
    unselected = _request(server, "GET", path)
    snapshot.validate(unselected)
    assert unselected == {**current, "claim_id": None}


def test_workbench_api_reads_and_persists_project_records(workbench):
    server, claim_id, statement_id, evidence_id = workbench
    claims = _request(server, "GET", "/api/claims")
    assert claims["claim_id"] == claim_id
    assert any(claim["id"] == claim_id and claim["title"] == TITLE for claim in claims["claims"])

    atlas = _request(server, "GET", "/api/atlas")
    atlas_claim = next(claim for claim in atlas["claims"] if claim["id"] == claim_id)
    atlas_nodes = {node["id"]: node for node in atlas_claim["nodes"]}

    doctor = _request(server, "GET", "/api/doctor?fresh=1")
    assert any(check["id"] == "workspace" and check["status"] == "ok" for check in doctor["checks"])

    graph = _request(server, "GET", f"/api/graph?claim={claim_id}")
    assert graph["claim"]["id"] == claim_id and graph["claim"]["statement_id"] == statement_id
    goal = next(node for node in graph["nodes"] if node["kind"] == "goal")
    premise = next(node for node in graph["nodes"] if node["kind"] == "hypothesis")
    for node in (goal, premise):
        assert atlas_nodes[node["id"]]["title"] == node["title"]
        assert set(atlas_nodes[node["id"]]) == {"id", "kind", "status", "title"}
    premise_id = premise["reference"]["basis_version_id"]

    assert claims["claim_codes"] is True
    initial_code = goal["code"]
    assert _request(server, "GET", f"/api/claim-code?code={initial_code}") == {
        "claim_id": claim_id, "node_id": goal["id"],
    }
    assert _request(server, "POST", "/api/claim-code", body={"claim_id": claim_id, "code": "REF35"}) == {
        "code": "REF35",
    }
    renamed = _request(server, "GET", f"/api/graph?claim={claim_id}")
    assert renamed["claim"]["code"] == "REF35"
    rebuilt = {node["id"]: node["code"] for node in renamed["nodes"]}
    assert rebuilt == {node["id"]: f"REF35-{node['code'].split('-')[1]}" for node in graph["nodes"]}
    graph_template = "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/graph"
    workspace_id = paths.workspace_id(server.workspace)
    graph_endpoint = graph_template.format(workspace_id=workspace_id, claim_id=claim_id)
    versioned_graph = _request(server, "GET", graph_endpoint)
    assert versioned_graph == renamed
    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    schema = openapi["paths"][graph_template]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(versioned_graph)
    missing_graph = _request(
        server, "GET", graph_template.format(workspace_id=workspace_id, claim_id=uuid4()), status=404,
    )
    assert missing_graph["error"]["code"] == "claim_graph.not_found"
    for lookup_code in (initial_code, rebuilt[goal["id"]]):
        assert _request(server, "GET", f"/api/claim-code?code={lookup_code}") == {
            "claim_id": claim_id, "node_id": goal["id"],
        }

    impact = _request(server, "GET", f"/api/impact?claim={claim_id}&basis={premise_id}")
    assert impact["basis_version_id"] == premise_id and impact["includes_frozen_scope"]
    assert any(node["id"] == goal["id"] for node in impact["scope"])

    activity_path = f"/api/activity?claim={claim_id}"
    activity = _request(server, "GET", activity_path)
    assert activity["guidance_channels"] == ["local"] and not activity["guidance"]

    inbox = _request(server, "GET", "/api/inbox")
    assert any(item["kind"] == "review_evidence" and item["item_id"] == evidence_id for item in inbox["items"])

    library = _request(server, "GET", "/api/library")
    assert any(item["id"] == premise_id and item["kind"] == "hypothesis" for item in library["items"])

    team = _request(server, "GET", "/api/team")
    assert any(job["kind"] == "verify" for job in team["jobs"])
    assert not team["agents"]
    assert _request(server, "GET", "/api/progress")["policies"] == []
    assert _request(server, "GET", "/api/threads")["threads"] == []

    note = {
        "claim_id": claim_id, "statement_id": statement_id, "request_id": str(uuid4()),
        "node_id": goal["id"], "text": "Read this local test note.", "audience": "local",
    }
    # An unrelated statement must not authorize a write for this claim.
    _request(server, "POST", "/api/guidance", body={**note, "statement_id": str(uuid4())}, status=409)
    saved = _request(server, "POST", "/api/guidance", body=note)
    repeated = _request(server, "POST", "/api/guidance", body=note)
    assert saved["id"] == repeated["id"] == note["request_id"]
    _request(server, "POST", "/api/guidance", body={**note, "text": "Different content."}, status=409)
    legacy_activity = _request(server, "GET", activity_path)
    messages = legacy_activity["guidance"]
    assert [(item["id"], item["text"]) for item in messages] == [(note["request_id"], note["text"])]
    workspace_id = paths.workspace_id(server.workspace)
    template = "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/activity"
    endpoint = template.format(workspace_id=workspace_id, claim_id=claim_id)
    versioned_activity = _request(server, "GET", endpoint)
    assert versioned_activity == legacy_activity
    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    schema = openapi["paths"][template]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(versioned_activity)
    missing_activity = _request(
        server, "GET", template.format(workspace_id=workspace_id, claim_id=uuid4()), status=404,
    )
    assert missing_activity["error"]["code"] == "claim_activity.not_found"
    threads = _request(server, "GET", "/api/threads")["threads"]
    thread = next(item for item in threads if item["claim_id"] == claim_id and item["node_id"] == goal["id"])
    assert any(event["kind"] == "guidance" and event["text"] == note["text"] for event in thread["events"])

    decision = _request(server, "POST", "/api/review", body={
        "evidence_id": evidence_id, "action": "approve", "actor": ACTOR, "reason": REASON,
    })
    assert decision["id"]
    after_review = _request(server, "GET", "/api/inbox")
    assert not any(item["kind"] == "review_evidence" and item["item_id"] == evidence_id
                   for item in after_review["items"])
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        persisted = store.query("human", "SELECT review_status FROM rm.evidence_foundation_status WHERE id = %s",
                                evidence_id)
        recorded, = store.query("human", """
            SELECT e.claim_id::text AS claim_id, e.kind::text AS kind, e.verdict::text AS verdict,
                   c.decisive_evidence_id::text AS decisive
            FROM rm.evidence e JOIN rm.claim_foundation_status c ON c.id = e.claim_id WHERE e.id = %s
        """, evidence_id)
    assert persisted == [{"review_status": "approved"}]
    # #345: the approval is listed in Decision records with who decided and why.
    records = _request(server, "GET", "/api/decision-records")["records"]
    approved = next(row for row in records if row["evidence_id"] == evidence_id)
    assert (approved["source"], approved["action"], approved["reason"]) == ("claim", "approve", REASON)
    assert approved["actor"]
    assert approved["claim_id"] == recorded["claim_id"] and approved["claim_title"]
    # The project map reports the reviewed evidence by its recorded kind, as decisive or as support (#342).
    mapped = {item["id"]: item for item in _request(server, "GET", "/api/project-canvas/claims")["claims"]}
    assurance = mapped[recorded["claim_id"]]["assurance"]
    if recorded["decisive"] == evidence_id:
        assert assurance == {"kind": recorded["kind"], "review": "approved", "supporting": []}
    else:
        assert assurance["supporting"] == ([recorded["kind"]] if recorded["verdict"] == "verified" else [])


def test_guidance_and_clarification_emit_once_for_each_committed_change(workbench):
    server, claim_id, statement_id, evidence_id = workbench
    workspace_id = paths.workspace_id(server.workspace)
    local_user = paths.local_user_id(server.workspace)
    assert local_user is not None

    class Aborted(Exception):
        pass

    with paths.use_workspace(server.workspace, strict=True), Store() as store, Store() as reader:
        initial = reader.query("human", "SELECT rm.workspace_event_cursor(%s) AS head", workspace_id)[0]["head"]

        def events_after(cursor):
            return reader.query("human", "SELECT * FROM rm.read_workspace_events(%s,%s,100)", workspace_id, cursor)

        def write_guidance(request_id):
            return store.query("human", "SELECT rm.add_workbench_guidance(%s,%s,%s,%s,%s)", request_id,
                               claim_id, statement_id, f"goal:{claim_id}", "Synthetic guidance text.")

        def aborted_write():
            write_guidance(uuid4())
            assert not events_after(initial)
            raise Aborted

        with pytest.raises(Aborted):
            store.transaction("human", aborted_write)
        assert not events_after(initial)

        first = uuid4()

        def committed_writes():
            write_guidance(first)
            write_guidance(uuid4())
            assert not events_after(initial)

        store.transaction("human", committed_writes)
        write_guidance(first)
        guidance, = events_after(initial)
        assert (guidance["id"], guidance["type"], guidance["user_id"]) == (
            initial + 1, "workspace.changed", local_user,
        )
        assert (guidance["subject_kind"], guidance["subject_id"], guidance["data"]) == (
            "workspace", workspace_id, {"area": "activity", "claim_id": claim_id},
        )

        # The target-first Lean claim is frozen against legacy clarifications.
        # Use the other fixture claim that follows the original review workflow.
        evidence, = store.query("human", "SELECT claim_id FROM rm.evidence_foundation_status WHERE id = %s", evidence_id)
        packet = formalization.read(store, "claim_id", evidence["claim_id"])
        item_id = packet["packet"]["items"][0]["id"]
        request_id = formalization.request(store, packet["id"], item_id,
                                          "Synthetic research question.", "Synthetic research impact.")
        assert formalization.resolve(request_id, ACTOR, REASON) == request_id
        requested, resolved = events_after(guidance["id"])
        assert [row["id"] for row in (requested, resolved)] == [initial + 2, initial + 3]
        assert [row["type"] for row in (requested, resolved)] == ["workspace.changed"] * 2
        assert [row["user_id"] for row in (requested, resolved)] == [None, local_user]
        expected_data = {"area": "clarification", "claim_id": str(evidence["claim_id"])}
        assert [row["data"] for row in (requested, resolved)] == [expected_data, expected_data]


@pytest.mark.parametrize("action", ["approve", "return"])
def test_versioned_review_records_the_bound_local_user_and_is_idempotent(workbench, monkeypatch, action):
    server, _, _, evidence_id = workbench
    workspace_id = paths.workspace_id(server.workspace)
    local_user = paths.local_user_id(server.workspace)
    assert local_user is not None
    # Two waiting results with the same title must be handled independently.
    with paths.use_workspace(server.workspace, strict=True):
        other_id = _pending_evidence(server.workspace)

    def pending(snapshot):
        return {item["item_id"]: item["claim_id"] for item in snapshot["items"] if item["kind"] == "review_evidence"}

    inbox = _request(server, "GET", "/api/inbox")
    waiting = pending(inbox)
    assert set(waiting) == {evidence_id, other_id}
    reviewed_claim = waiting[evidence_id]
    assert reviewed_claim != waiting[other_id]
    starting_cursor = inbox["workspace_events"]["cursor"]
    # #328: the workbench signs decisions with the bound researcher instead of asking for a name.
    assert inbox["review_identity"] == {"workspace_id": str(workspace_id), "display_name": "Local researcher"}
    endpoint = f"/api/v1/workspaces/{workspace_id}/evidence/{evidence_id}/reviews"
    headers = {"Idempotency-Key": str(uuid4())}
    review = {"decision": action, "reason": REASON}
    bad = _request(server, "POST", endpoint, headers=headers, body={**review, "actor": "Not the user"}, status=400)
    assert bad["error"]["code"] == "request.invalid"
    with monkeypatch.context() as mismatched:
        different_user = uuid4()
        mismatched.setattr(paths, "local_user_id", lambda workspace: different_user)
        denied = _request(server, "POST", endpoint, headers=headers, body=review, status=403)
        assert denied["error"]["code"] == "review.identity_required"
    assert pending(_request(server, "GET", "/api/inbox")) == waiting
    created = _request(server, "POST", endpoint, headers=headers, body=review, status=201)
    assert created["user_id"] == str(local_user)
    assert _request(server, "POST", endpoint, headers=headers, body=review, status=201) == created
    opposite = "return" if action == "approve" else "approve"
    different = _request(server, "POST", endpoint, headers=headers, body={**review, "decision": opposite}, status=409)
    assert different["error"]["code"] == "idempotency.conflict"
    other_endpoint = f"/api/v1/workspaces/{workspace_id}/evidence/{other_id}/reviews"
    reused = _request(server, "POST", other_endpoint, headers=headers, body=review, status=409)
    assert reused["error"]["code"] == "idempotency.conflict"
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        rows = store.query("human", """
            SELECT id::text, evidence_id::text, action, reason, user_id, actor_ref
            FROM rm.decisions WHERE evidence_id IN (%s, %s)
        """, evidence_id, other_id)
        starting_events = store.query("human", "SELECT * FROM rm.read_workspace_events(%s,0,100)", workspace_id)
    assert rows == [{"id": created["id"], "evidence_id": evidence_id, "action": action, "reason": REASON,
                     "user_id": local_user, "actor_ref": "Local researcher"}]
    records = _request(server, "GET", "/api/decision-records")["records"]
    recorded, = [row for row in records if row["evidence_id"] in waiting]
    assert recorded["id"] == created["id"]
    assert (recorded["claim_id"], recorded["evidence_id"]) == (reviewed_claim, evidence_id)
    assert (recorded["actor"], recorded["action"], recorded["reason"]) == ("Local researcher", action, REASON)
    assert recorded["decided_at"]

    setup_types = {row["type"] for row in starting_events if row["id"] <= int(starting_cursor)}
    assert {"claim.frozen", "basis.confirmed", "lean_statement.confirmed", "job.status_changed",
            "evidence.recorded"} <= setup_types
    event_id = str(int(starting_cursor) + 1)
    after_review = _request(server, "GET", "/api/inbox")
    assert pending(after_review) == {other_id: waiting[other_id]}
    assert after_review["workspace_events"] == {
        "workspace_id": str(workspace_id), "cursor": event_id, "coverage": "workspace-writes-v1",
    }
    reader = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        reader.request("GET", f"/api/v1/workspaces/{workspace_id}/events",
                       headers={"X-RM-Session": server.session, "Last-Event-ID": starting_cursor})
        response = reader.getresponse()
        assert response.status == 200 and response.getheader("Content-Type").startswith("text/event-stream")
        assert response.readline() == b": connected\n"
        assert response.readline() == b"\n"
        assert response.readline() == f"id: {event_id}\n".encode("ascii")
        assert response.readline() == b"event: evidence.reviewed\n"
        record = json.loads(response.readline().removeprefix(b"data: "))
        assert record == {
            "id": event_id, "type": "evidence.reviewed", "schema_version": 1, "workspace_id": str(workspace_id),
            "occurred_at": record["occurred_at"], "actor": {"kind": "user", "id": str(local_user)},
            "subject": {"kind": "evidence", "id": evidence_id},
            "data": {"decision_id": created["id"], "claim_id": reviewed_claim, "action": action},
        }
        assert record["occurred_at"].endswith("Z")
    finally:
        reader.close()


def test_review_links_to_closed_or_other_project_evidence_cannot_record_a_decision(workbench):
    server, _, _, evidence = workbench
    workspace = paths.workspace_id(server.workspace)
    reason = {"decision": "approve", "reason": REASON}
    pending = _request(server, "GET", "/api/inbox")["items"]
    assert any(item["item_id"] == evidence for item in pending)

    def review(path, status):
        return _request(server, "POST", path, headers={"Idempotency-Key": str(uuid4())}, body=reason, status=status)

    wrong_workspace = review(f"/api/v1/workspaces/{uuid4()}/evidence/{evidence}/reviews", 404)
    missing_evidence = review(f"/api/v1/workspaces/{workspace}/evidence/{uuid4()}/reviews", 404)
    assert wrong_workspace["error"]["code"] == missing_evidence["error"]["code"] == "review.not_found"
    assert _request(server, "GET", "/api/inbox")["items"] == pending

    route = f"/api/v1/workspaces/{workspace}/evidence/{evidence}/reviews"
    created = review(route, 201)
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        store.promote(evidence, "Promote the accepted fixture result.")
    assert all(item["item_id"] != evidence for item in _request(server, "GET", "/api/inbox")["items"])
    assert review(route, 409)["error"]["code"] == "review.not_pending"
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        recorded = store.query("human", """
            SELECT id::text FROM rm.decisions WHERE evidence_id = %s AND action IN ('approve', 'return')
        """, evidence)
    assert recorded == [{"id": created["id"]}]


@pytest.mark.parametrize("include_legacy_name", [False, True])
def test_legacy_review_records_the_session_identity(workbench, include_legacy_name, monkeypatch):
    server, _, _, evidence_id = workbench
    body = {"evidence_id": evidence_id, "action": "approve", "reason": REASON}
    if include_legacy_name:
        body["actor"] = "Caller-selected name"

    with monkeypatch.context() as mismatched:
        different_user = uuid4()
        mismatched.setattr(paths, "local_user_id", lambda workspace: different_user)
        _request(server, "POST", "/api/review", body=body, status=403)
    created = _request(server, "POST", "/api/review", body=body)

    local_user = paths.local_user_id(server.workspace)
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        records = store.query("human", "SELECT id::text, actor_ref, user_id FROM rm.decisions WHERE evidence_id=%s",
                              evidence_id)
    assert records == [{"id": created["id"], "actor_ref": "Local researcher", "user_id": local_user}]


@pytest.mark.parametrize("workbench", ["0072"], indirect=True)
def test_legacy_review_keeps_the_original_contract_before_identity(workbench):
    server, _, _, evidence_id = workbench
    inbox = _request(server, "GET", "/api/inbox")
    assert "review_identity" not in inbox
    evidence = _request(server, "GET", "/api/work-results/evidence")
    assert evidence["available"] and any(row["evidence_id"] == evidence_id for row in evidence["items"])
    detail = _request(server, "GET", "/api/work-results/evidence/detail?evidence=" + evidence_id)
    assert detail["receipt"]["evidence_id"] == evidence_id and detail["frozen_scope"]["statement"]
    preview = f"/api/work-results/placement-preview?offer={uuid4()}&evidence={evidence_id}"
    assert _request(server, "GET", preview, status=403) == {"error": "research_issue.identity_required"}
    assert any(item["item_id"] == evidence_id for item in inbox["items"])
    body = {"evidence_id": evidence_id, "action": "approve", "reason": REASON}
    _request(server, "POST", "/api/review", body=body, status=400)
    created = _request(server, "POST", "/api/review", body={**body, "actor": ACTOR})
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        records = store.query("human", "SELECT id::text, actor_ref FROM rm.decisions WHERE evidence_id=%s", evidence_id)
    assert records == [{"id": created["id"], "actor_ref": ACTOR}]


def test_plan_records_creation_and_cancellation_identity(workbench):
    server, claim_id, _, _ = workbench
    user = paths.local_user_id(server.workspace)
    assert user is not None
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        packet = formalization.read(store, "claim_id", claim_id)
        plan = research_plans.create({
            "title": "Store draft attribution",
            "max_parallel": 1,
            "budget_seconds": 60,
            "steps": [{"key": "snapshot", "action": "snapshot", "packet_id": str(packet["id"])}],
        })
        assert plan["user_id"] == user and plan["cancelled_user_id"] is None
        assert research_plans.cancel(plan["id"], REASON)["id"] == plan["id"]
        queried = research_plans.show(plan["id"])
        assert queried["plan"]["user_id"] == queried["plan"]["cancelled_user_id"] == user
        assert queried["plan"]["body_sha256"] == plan["body_sha256"]
        assert queried["steps"][0]["status"] == "cancelled"


def test_opted_in_stream_notifies_lease_expiry_without_advancing_the_cursor(workbench):
    from research_multiplier.workflows import runtime, workspace_events

    server, claim_id, _, _ = workbench
    workspace_id = paths.workspace_id(server.workspace)
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        frozen = store.frozen(claim_id)
        subject = {"claim_id": claim_id, "contract_sha256": frozen["contract_sha256"]}
        job = runtime.schedule(store, subject, "small_case", {}, 20, "workbench-clock", model_calls=0)
        leased, = store.claim_job("small_case", "clock-fixture", 2, job["id"])
        assert leased["status"] == "running"
        head = workspace_events.capability(store)["workspace_events"]["cursor"]
    clock = HTTPConnection("127.0.0.1", server.server_port, timeout=6)
    try:
        clock.request("GET", f"/api/v1/workspaces/{workspace_id}/events", headers={
            "X-RM-Session": server.session,
            "Last-Event-ID": head,
            "X-RM-Workbench-Updates": "workspace-writes-v1",
        })
        response = clock.getresponse()
        assert response.status == 200
        assert response.readline() == b": connected\n"
        assert response.readline() == b"\n"
        assert response.readline() == b": workbench-runtime-changed\n"
        assert response.readline() == b"\n"
        assert response.readline() == b": workbench-runtime-changed\n"
        team = _request(server, "GET", "/api/team")
        job_state = next(item["state"] for item in team["jobs"] if item["id"] == str(job["id"]))
        assert job_state == "lease_expired"
        assert _request(server, "GET", "/api/inbox")["workspace_events"]["cursor"] == head
    finally:
        clock.close()


def test_evidence_results_keep_exact_scope_review_and_recheck_history(workbench, monkeypatch):
    server, replacement, _, evidence_id = workbench
    endpoint = "/api/work-results/evidence"
    snapshot = _request(server, "GET", endpoint)
    assert snapshot["available"] and snapshot["counts"] == {"attached": 1, "historical": 0, "unplaced": 0}
    original, = snapshot["items"]
    claim_id = original["claim_id"]
    assert original["evidence_id"] == evidence_id and not original["needs_recheck"]
    assert original["review_status"] == "pending" and original["review_id"] is None
    assert original["placement"] == {"status": "attached", "reason": "frozen_claim", "node_id": "goal:" + claim_id}
    graph = _request(server, "GET", "/api/graph?claim=" + claim_id)
    assert original["placement"]["node_id"] in {node["id"] for node in graph["nodes"]}
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        record, = store.query("human", """
            SELECT e.artifact_sha256, e.issuance_sha256, e.attempt_id::text, e.verdict, e.diff_status,
                   e.verifier_name, e.verifier_version, c.contract_sha256
            FROM rm.evidence e JOIN rm.claims c ON (c.id, c.contract_sha256) = (e.claim_id, e.contract_sha256)
            WHERE e.id = %s
        """, evidence_id)
        assert record == {key: original[key] for key in record}
        decision = store.review(evidence_id, "return", ACTOR, REASON)
        store.query("human", "SELECT rm.retire_verification_input('source',%s,%s)", original["artifact_sha256"], REASON)
        store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s,%s)", claim_id, ACTOR, REASON, replacement)
    result = _request(server, "GET", endpoint)
    item, = result["items"]
    assert result["counts"] == {"attached": 0, "historical": 1, "unplaced": 0}
    assert item["placement"] == {"status": "historical", "reason": "superseded", "node_id": None}
    assert item["needs_recheck"] and item["review_status"] == "returned"
    assert item["review_id"] == str(decision) and item["reviewed_by"] == ACTOR and item["reviewed_at"]
    assert {key: item[key] for key in record} == record
    detail = _request(server, "GET", endpoint + "/detail?evidence=" + evidence_id)
    assert detail["receipt"] == item and detail["frozen_scope"]["effective_status"] == "superseded"
    with WorkbenchServer(server.workspace, port=0) as reopened:
        thread = Thread(target=reopened.serve_forever, daemon=True)
        thread.start()
        try:
            assert _request(reopened, "GET", endpoint) == result
        finally:
            reopened.shutdown()
            thread.join()
    monkeypatch.setenv("RM_HUMAN_DSN", os.environ["RM_AGENT_DSN"])
    assert _request(server, "GET", endpoint, status=404) == {"error": "Research record unavailable in this project."}


def test_evidence_detail_scopes_literature_to_its_recorded_result(workbench, tmp_path):
    server, _, _, evidence_id = workbench
    endpoint = "/api/work-results/evidence/detail?evidence="
    assert _request(server, "GET", endpoint + str(uuid4()), status=404)
    baseline = _request(server, "GET", endpoint + evidence_id)
    receipt = baseline["receipt"]
    claim = receipt["claim_id"]
    assert baseline["check"] is None and baseline["source_fidelity"] == {"status": "not_recorded"}
    assert baseline["literature"] == {"available": True, "claim_sources": [], "reviews": []}
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        assert baseline["frozen_scope"]["statement"] == json.loads(store.frozen(claim)["contract_bytes"])["statement"]
        other = store.issue_exact({
            "subject": {"claim_id": claim, "contract_sha256": receipt["contract_sha256"]},
            "attempt_id": receipt["attempt_id"], "kind": "numeric", "verdict": "inconclusive",
            "diff_status": "undetermined", "audit_mode": "none",
            "artifact": {"uri": "urn:sha256:" + receipt["artifact_sha256"], "sha256": receipt["artifact_sha256"]},
            "verifier": {"name": "fixture", "version": "1"},
            "provenance": {"code_revision": "b" * 64, "environment_sha256": "a" * 64}, "result": {},
        })
        pdf = tmp_path / "source.pdf"
        pdf.write_bytes(b"%PDF-1.4\nSynthetic original")
        identifier = "doi:10.1234/fixture"
        source = research_review.archive_source(store, claim, identifier, {
            "title": "Fixture original", "locator": "Lemma 2", "excerpt": "A narrower fixture statement.",
            "convention_map": {},
        }, pdf)
        research_review.confirm_source(store, source["id"], source["source_sha256"], ACTOR, REASON)
        log = tmp_path / "search.json"
        log.write_text(json.dumps({"query": "Fixture term", "searched_in": "Fixture index", "identifiers": [identifier]}))
        search_id = literature.import_search(store, claim, log)["search"]["id"]
        literature.link_source(store, search_id, 1, source["id"])
        store.review(evidence_id, "approve", ACTOR, REASON)

        def review(assessment, evidence, originals):
            return str(store.query("human", "SELECT rm.record_novelty_review(%s,%s,%s,%s,%s,%s,%s) AS id",
                                   claim, evidence, assessment, originals,
                                   store.json({"search_scope": "Fixture index", "comparison": "Fixture comparison",
                                               "search_ids": [str(search_id)]}), ACTOR, REASON)[0]["id"])

        earlier = review("not_found", None, [])
        claim_review, = _request(server, "GET", endpoint + str(other))["literature"]["reviews"]
        assert (claim_review["scope"], claim_review["status"]) == ("claim", "possibly_known")
        specific = review("distinct", evidence_id, [source["id"]])

    selected = _request(server, "GET", endpoint + evidence_id)
    first, second = selected["literature"]["reviews"]
    assert (first["id"], first["scope"], first["status"]) == (specific, "evidence", "human_cleared")
    assert first["source_ids"] == [str(source["id"])] and first["search_ids"] == [str(search_id)]
    assert (second["id"], second["scope"], second["status"]) == (earlier, "claim", "superseded")
    assert selected["source_fidelity"] == {"status": "not_recorded"}
    original, = selected["literature"]["claim_sources"]
    assert original["confirmed_by"] == ACTOR and original["locator"] == "Lemma 2" and not original["retired"]
    unrelated = _request(server, "GET", endpoint + str(other))
    assert unrelated["receipt"]["verdict"] == "inconclusive" and unrelated["literature"]["reviews"] == [second]
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        store.query("human", "SELECT rm.retire_verification_input('source',%s,%s)", source["source_sha256"], REASON)
    withdrawn = _request(server, "GET", endpoint + evidence_id)
    assert withdrawn["literature"]["reviews"][0]["status"] == "needs_review"
    assert withdrawn["literature"]["claim_sources"][0]["retired"]
    assert withdrawn["receipt"] == selected["receipt"]


def test_placement_preview_tracks_exact_work_note_inputs_and_evidence(workbench, monkeypatch):
    server, other_claim, _, evidence = workbench
    workspace_id = str(paths.workspace_id(server.workspace))
    receipt = _request(server, "GET", "/api/work-results/evidence/detail?evidence=" + evidence)["receipt"]
    claim, node = receipt["claim_id"], receipt["placement"]["node_id"]
    graph_path = "/api/graph?claim=" + claim
    graph = _request(server, "GET", graph_path)
    reference = str(uuid4())
    pin = {"reference_id": reference, "sha256": "b" * 64}
    observations = {"source_id": workspace_id, "revision": str(uuid4()), "status": "available",
                    "files": [{**pin, "status": "available"}]}
    server.source_observer = SimpleNamespace(verified_inputs=lambda _: observations, current_snapshot=lambda: observations)
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        note = workbench_proof_drafts.save(store, UUID(claim), node, None, "Fixture note.")["draft"]
    note_pin = {"claim_id": claim, "node_id": node, "draft_revision": str(note["revision"])}
    work = f"/api/v1/workspaces/{workspace_id}/research-issues"
    direction = {"title": "Identical title", "deliverable": "Synthetic result",
                 "acceptance_criteria": "Compare inputs", "required_capabilities": ["file.read"]}

    def record(source, inputs):
        return _request(server, "POST", work, headers={"Idempotency-Key": str(uuid4())},
                        body={"direction": {**direction, **source}, "inputs": inputs}, status=201)["issue"]["id"]

    original = record({"proof_note": note_pin}, [pin])
    unrelated = record({"claim_id": other_claim, "question": "Fixture note."}, [])
    same_claim = record({"claim_id": claim, "question": "Fixture note."}, [])

    def preview(offer, item=evidence, **kwargs):
        return _request(server, "GET", f"/api/work-results/placement-preview?offer={offer}&evidence={item}", **kwargs)

    head = _request(server, "GET", "/api/inbox")["workspace_events"]["cursor"]
    result = preview(original)
    assert result["placement"] == {"status": "candidate", "reason": "shared_frozen_claim"}
    assert result["proposal"] == {"kind": "contextual_attachment", "offer_id": original, "claim_id": claim,
                                  "contract_sha256": receipt["contract_sha256"], "node_id": node, "evidence_id": evidence}
    assert result["offer"]["proof_note"] == note_pin and result["receipt"] == receipt
    assert result["offer"]["inputs"] == [{**pin, "source_id": workspace_id}]
    assert preview(original) == result and preview(same_claim)["proposal"]["offer_id"] == same_claim
    mismatch = preview(unrelated)
    assert mismatch["proposal"] is None and mismatch["placement"]["reason"] == "claim_mismatch"
    missing = preview(original, str(uuid4()))
    assert missing["proposal"] is missing["receipt"] is None and missing["placement"]["reason"] == "evidence_unavailable"
    assert preview(str(uuid4()), status=404) == {"error": "research_issue.not_found"}
    assert _request(server, "GET", graph_path) == graph
    assert _request(server, "GET", "/api/inbox")["workspace_events"]["cursor"] == head

    observations["files"][0]["sha256"] = "c" * 64
    changed = preview(original)
    assert changed["proposal"] is None and changed["placement"] == {"status": "needs_recheck", "reason": "input_changed"}
    assert changed["offer"]["inputs"] == result["offer"]["inputs"] and changed["receipt"] == receipt
    observations["files"][0]["sha256"] = pin["sha256"]
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        workbench_proof_drafts.save(store, UUID(claim), node, note["revision"], "Revised fixture note.")
    revised = preview(original)
    assert revised["proposal"] is None and revised["placement"]["reason"] == "proof_note_changed"
    assert revised["offer"]["proof_note"] == note_pin
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        store.query("human", "SELECT rm.retire_verification_input('source',%s,%s)", receipt["artifact_sha256"], REASON)
    assert preview(same_claim)["placement"] == {"status": "needs_recheck", "reason": "evidence_needs_recheck"}
    with paths.use_workspace(server.workspace, strict=True), Store() as store:
        store.query("human", "SELECT rm.withdraw_claim(%s,%s,%s,%s)", claim, ACTOR, REASON, other_claim)
    historical = preview(same_claim)
    assert historical["proposal"] is None and historical["placement"] == {"status": "historical", "reason": "superseded"}
    assert historical["receipt"]["issuance_sha256"] == receipt["issuance_sha256"]
    monkeypatch.setenv("RM_HUMAN_DSN", os.environ["RM_AGENT_DSN"])
    assert preview(original, status=404) == {"error": "Research record unavailable in this project."}


def test_model_budget_route_sets_updates_and_removes_monthly_allowance(workbench):
    server, _, _, _ = workbench
    initial = _request(server, "GET", "/api/team")
    assert initial["budget"]["policy"] is None

    saved = _request(server, "POST", "/api/model-budget", body={"limit_usd": "20", "reason": "Monthly budget"})
    assert saved["policy"]["monthly_usd"] == "20.000000"
    assert saved["policy"]["limit_usd"] == "20.000000"
    assert _request(server, "GET", "/api/team")["budget"]["policy"]["limit_usd"] == "20.000000"

    updated = _request(server, "POST", "/api/model-budget", body={"limit_usd": "45.50", "reason": "Expand allowance"})
    assert updated["policy"]["limit_usd"] == "45.500000"

    cleared = _request(server, "POST", "/api/model-budget", body={"unlimited": True, "reason": "Remove cap"})
    assert cleared["policy"]["limit_usd"] is None
    assert _request(server, "GET", "/api/team")["budget"]["policy"]["limit_usd"] is None

    assert _request(server, "POST", "/api/model-budget", body={"limit_usd": "-1"}, status=400) == {
        "error": "team.usage.invalidAmount",
    }
