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
