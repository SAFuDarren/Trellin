# SPDX-License-Identifier: Apache-2.0
"""Validate workbench fixture GET responses against documented OpenAPI schemas."""

import http.client
import importlib.util
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

jsonschema = pytest.importorskip("jsonschema")

pytestmark = pytest.mark.offline

ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads((ROOT / "research_multiplier" / "schemas" / "workbench.openapi.json").read_text(encoding="utf-8"))
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "workbench_fixture.py"

ENDPOINTS = [
    "/api/claims",
    "/api/atlas",
    "/api/impact",
    "/api/activity",
    "/api/agent-work",
    "/api/conversations",
    "/api/team-agents",
    "/api/team-squads",
    "/api/squad-runs",
    "/api/model-connections",
    "/api/project-intake/grants",
    "/api/project-canvas",
    "/api/project-canvas/ideas",
    "/api/project-canvas/active-agents",
    "/api/project-canvas/dispatch",
    "/api/project-canvas/claims",
    "/api/project-canvas/intake",
    "/api/lean-setup",
    "/api/squad-runs/source-workspace",
    "/api/source-writeback/consent",
    "/api/model-connections/native",
    "/api/doctor",
    "/api/graph",
    "/api/inbox",
    "/api/library",
    "/api/team",
    "/api/progress",
    "/api/automation",
    "/api/threads",
    "/api/role-models",
    "/api/decision-records",
    "/api/proof-task?claim=11111111-1111-4111-8111-111111111111",
]


def _load_fixture():
    spec = importlib.util.spec_from_file_location("workbench_fixture_contract", FIXTURE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _deref(schema):
    if isinstance(schema, dict):
        if "$ref" in schema:
            ref = schema["$ref"]
            assert ref.startswith("#/components/schemas/"), f"Unsupported ref: {ref}"
            name = ref.removeprefix("#/components/schemas/")
            return _deref(SPEC["components"]["schemas"][name])
        return {key: _deref(value) for key, value in schema.items()}
    if isinstance(schema, list):
        return [_deref(item) for item in schema]
    return schema


@pytest.fixture(scope="module")
def fixture_port():
    fixture = _load_fixture()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fixture.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("path", ENDPOINTS)
def test_fixture_get_response_matches_openapi_schema(fixture_port, path):
    conn = http.client.HTTPConnection("127.0.0.1", fixture_port, timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        assert response.status == 200
        payload = json.loads(response.read().decode("utf-8"))
    finally:
        conn.close()

    spec_path = path.split("?", 1)[0]
    raw_schema = SPEC["paths"][spec_path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    jsonschema.Draft202012Validator(_deref(raw_schema)).validate(payload)


def test_project_canvas_foundations_schema_accepts_canonical_shape():
    raw_schema = SPEC["paths"]["/api/project-canvas/foundations"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    jsonschema.Draft202012Validator(_deref(raw_schema)).validate(
        {"nodes": [{"id": "item:1", "kind": "definition", "title": "D", "status": "current"}], "edges": []}
    )


def test_remaining_v1_get_contracts_are_documented():
    clarification = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}"]["get"]
    assert clarification["operationId"] == "getWorkspaceClarification"
    raw_schema = clarification["responses"]["200"]["content"]["application/json"]["schema"]
    jsonschema.Draft202012Validator(_deref(raw_schema)).validate(
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "title": "Sample clarification",
            "sensitivity": "public",
            "questions": ["Is n positive?"],
            "answers": None,
            "reason": None,
            "statement": "For every n, P(n).",
            "kind": "target",
            "status": "waiting",
            "next_id": None,
            "proposal": None,
            "accepted": None,
        }
    )
    jsonschema.Draft202012Validator(_deref(raw_schema)).validate(
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "title": "Sample clarification",
            "sensitivity": "restricted",
            "questions": ["Is n positive?"],
            "answers": ["Yes"],
            "reason": "Clarified domain.",
            "statement": "For every n, P(n).",
            "kind": "conjecture",
            "status": "confirmed",
            "next_id": None,
            "proposal": {
                "token": "a" * 64,
                "proposition": "∀ n, P n",
                "parameters": [{"name": "n", "type": "Nat"}],
            },
            "accepted": {
                "id": "22222222-2222-4222-8222-222222222222",
                "kind": "conjecture",
                "claim_id": "33333333-3333-4333-8333-333333333333",
            },
        }
    )
    events = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/events"]["get"]
    assert events["operationId"] == "streamWorkspaceEvents"
    assert "text/event-stream" in events["responses"]["200"]["content"]
    legacy_path = Path(__file__).resolve().parents[2] / "web" / "scripts" / "legacy-api-routes.txt"
    legacy_lines = [line.strip() for line in legacy_path.read_text(encoding="utf-8").splitlines()]
    assert not [line for line in legacy_lines if line.startswith("GET /api/v1/")]


def test_remaining_v1_post_contracts_are_documented():
    expected_ops = {
        "/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/answer": "answerWorkspaceClarification",
        "/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/prepare": "prepareWorkspaceClarification",
        "/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/confirm": "confirmWorkspaceClarification",
        "/api/v1/workspaces/{workspace_id}/evidence/{evidence_id}/reviews": "reviewWorkspaceEvidence",
    }
    for path, operation_id in expected_ops.items():
        op = SPEC["paths"][path]["post"]
        assert op["operationId"] == operation_id
    answer_req = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/answer"]["post"][
        "requestBody"
    ]["content"]["application/json"]["schema"]
    jsonschema.Draft202012Validator(_deref(answer_req)).validate({"answers": ["Yes"], "reason": "Confirmed domain."})
    prepare_req = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/prepare"]["post"][
        "requestBody"
    ]["content"]["application/json"]["schema"]
    jsonschema.Draft202012Validator(_deref(prepare_req)).validate({"scope": "local"})
    confirm_req = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/clarifications/{clarification_id}/confirm"]["post"][
        "requestBody"
    ]["content"]["application/json"]["schema"]
    jsonschema.Draft202012Validator(_deref(confirm_req)).validate({"token": "a" * 64, "reason": "Matches intent."})
    review_op = SPEC["paths"]["/api/v1/workspaces/{workspace_id}/evidence/{evidence_id}/reviews"]["post"]
    jsonschema.Draft202012Validator(_deref(review_op["requestBody"]["content"]["application/json"]["schema"])).validate(
        {"decision": "approve", "reason": "Evidence checks out."}
    )
    jsonschema.Draft202012Validator(
        _deref(review_op["responses"]["201"]["content"]["application/json"]["schema"])
    ).validate(
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "user_id": "22222222-2222-4222-8222-222222222222",
        }
    )
    legacy_path = Path(__file__).resolve().parents[2] / "web" / "scripts" / "legacy-api-routes.txt"
    legacy_lines = [line.strip() for line in legacy_path.read_text(encoding="utf-8").splitlines()]
    assert not [line for line in legacy_lines if "/api/v1/" in line]


def test_private_route_tables_match_openapi_operation_ids():
    from research_multiplier.workbench import routes_api

    expected = {}
    for path, item in SPEC["paths"].items():
        if path.startswith("/api/v1/"):
            continue
        for method in ("get", "post"):
            if method in item:
                expected[f"{method.upper()} {path}"] = item[method]["operationId"]

    actual = {}
    for path, spec in routes_api.GET_ROUTES.items():
        if spec.operation_id is not None:
            actual[f"GET {path}"] = spec.operation_id
    for path, spec in routes_api.POST_ROUTES.items():
        if spec.operation_id is not None:
            actual[f"POST {path}"] = spec.operation_id

    assert actual == expected


def test_private_get_batch_1_contracts_are_documented():
    samples = {
        "/api/release-updates": (
            "getReleaseUpdates",
            {
                "installed_version": "1.0.246",
                "automatic": False,
                "last_checked_at": None,
                "status": "not_checked",
                "available": None,
            },
        ),
        "/api/source-observations": (
            "getSourceObservations",
            {"source_id": None, "revision": None, "status": "inactive", "files": [], "generation": 0},
        ),
        "/api/project-intake/models": ("listProjectIntakeModels", {"models": ["local-model"]}),
        "/api/project-intake": ("listRecentProjectIntake", {"drafts": []}),
        "/api/theorems": ("listRecentTheorems", {"drafts": []}),
        "/api/claim-code": (
            "resolveClaimCode",
            {"claim_id": "11111111-1111-4111-8111-111111111111", "node_id": "n1"},
        ),
        "/api/library/item": (
            "getLibraryItem",
            {
                "id": "11111111-1111-4111-8111-111111111111",
                "version": 1,
                "sha256": "a" * 64,
                "natural": "A statement.",
                "lean": "True",
                "mode": "goal",
                "available": True,
            },
        ),
        "/api/proof-note-pins": ("getProofNotePins", {"available": False, "visible": False, "pins": []}),
        "/api/proof-note-pins/note": (
            "getProofNotePin",
            {
                "note": {
                    "claim_id": "11111111-1111-4111-8111-111111111111",
                    "node_id": "n1",
                    "revision": "22222222-2222-4222-8222-222222222222",
                    "claim_title": "Sample claim",
                    "node_title": None,
                    "text": "Draft note.",
                }
            },
        ),
    }
    for path, (op_id, payload) in samples.items():
        op = SPEC["paths"][path]["get"]
        assert op["operationId"] == op_id
        raw_schema = op["responses"]["200"]["content"]["application/json"]["schema"]
        jsonschema.Draft202012Validator(_deref(raw_schema)).validate(payload)


def test_all_get_routes_are_documented():
    expected_ops = {
        "/api/conversations/thread": "getConversationThread",
        "/api/goal-review": "getGoalReviewDetail",
        "/api/intake-review": "getIntakeReviewDetail",
        "/api/project-canvas/work-results": "listProjectCanvasWorkResults",
        "/api/proof-drafts": "getProofDraft",
        "/api/squad-runs/source-mode": "getSquadSourceMode",
        "/api/squad-runs/auto-claim": "getSquadAutoClaims",
        "/api/squad-runs/source-snapshot": "getSquadSourceSnapshot",
        "/api/squad-runs/reviewed-patch": "getSquadReviewedPatch",
        "/api/squad-runs/reviewed-patch/download": "downloadSquadReviewedPatch",
        "/api/work-results": "listLegacyWorkResults",
        "/api/work-results/detail": "getLegacyWorkResultDetail",
        "/api/work-results/squad-run": "getSquadWorkResults",
        "/api/work-results/evidence": "listLegacyEvidence",
        "/api/work-results/evidence/detail": "getLegacyEvidenceDetail",
        "/api/work-results/placement-preview": "previewWorkResultPlacement",
        "/api/work-results/delivery-placement-preview": "previewDeliveryPlacement",
        "/api/work-results/scope-premise-preview": "previewScopePremise",
        "/api/work-results/delivery-attachments": "listDeliveryAttachments",
    }
    for path, op_id in expected_ops.items():
        assert SPEC["paths"][path]["get"]["operationId"] == op_id
    legacy_path = Path(__file__).resolve().parents[2] / "web" / "scripts" / "legacy-api-routes.txt"
    legacy_lines = [line.strip() for line in legacy_path.read_text(encoding="utf-8").splitlines()]
    assert not [line for line in legacy_lines if line.startswith("GET ")]


def test_all_api_routes_are_documented():
    from research_multiplier.workbench import routes_api

    legacy_path = Path(__file__).resolve().parents[2] / "web" / "scripts" / "legacy-api-routes.txt"
    active_entries = [
        line.strip()
        for line in legacy_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert active_entries == []
    assert all(spec.operation_id is not None for spec in routes_api.GET_ROUTES.values())
    assert all(spec.operation_id is not None for spec in routes_api.POST_ROUTES.values())
