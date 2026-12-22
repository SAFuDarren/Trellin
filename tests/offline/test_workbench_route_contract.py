# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the dispatch-to-OpenAPI guard used by gen:api."""

import importlib.util
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

pytestmark = pytest.mark.offline

# Installed-wheel jobs collect every test outside the checkout, without web/ on sys.path.
SCRIPT = Path(__file__).resolve().parents[2] / "web" / "scripts" / "check_api_routes.py"
SPEC = importlib.util.spec_from_file_location("check_api_routes", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def collect(tmp_path, *, api="", v1="", server=""):
    files = {"errors": 'BASE = "/api/example"', "routes_api": api, "routes_v1": v1, "server": server}
    for name, source in files.items():
        (tmp_path / f"{name}.py").write_text(dedent(source), encoding="utf-8")
    return guard.registered(tmp_path)


def test_checkout_contract_from_another_directory(tmp_path):
    subprocess.run([sys.executable, "-B", str(SCRIPT)], cwd=tmp_path, check=True)


def test_composed_routes_and_dispatch_tables_are_checked_without_imports(tmp_path):
    routes = collect(tmp_path, api='''
        from .errors import BASE
        raise AssertionError("must never execute application code")
        UNUSED = "/api/unused"
        TABLE = {BASE + "/one": snapshot, f"{BASE}/two": other}
        def dispatch_get(handler, route):
            for group in (read_group,):
                group(route)
        def read_group(route):
            if route.path in TABLE:
                pass
        def dispatch_post(handler):
            if handler.path in (BASE, BASE + ("/a" if flag else "/b")):
                pass
    ''', server='''
        class Handler:
            def do_DELETE(self):
                if self.path == "/api/example":
                    pass
    ''')
    assert routes == {
        "GET /api/example/one", "GET /api/example/two", "POST /api/example",
        "POST /api/example/a", "POST /api/example/b", "DELETE /api/example",
    }


@pytest.mark.parametrize("condition", ["route.path == BASE + suffix()", "route.path.startswith(BASE)"])
def test_unresolved_composition_does_not_silently_skip_a_route(tmp_path, condition):
    with pytest.raises(ValueError, match="resolve route"):
        collect(tmp_path, api=f'''
            def dispatch_get(handler, route):
                if {condition}:
                    pass
        ''')


def test_v1_dispatch_additions_include_dynamic_views_and_segment_lists(tmp_path):
    routes = collect(tmp_path, v1='''
        _CLARIFICATION_WRITES = {"edit": edit}
        def handle_get_v1(handler):
            if resource == "changes":
                pass
            snapshot = {"timeline": timeline, "full": full}.get(view)
            read(route_path=f"changes/{{change_id}}/{view}")
        def handle_post_v1(handler):
            if research[5:] in (["changes"], ["changes", "submit"]):
                pass
            if path[5:] == ["new", "preview"]:
                pass
            if path[5] == "clarifications":
                _v1_clarification(handler, path)
    ''')
    prefix = "/api/v1/workspaces/{workspace_id}/"
    assert routes == {
        f"GET {prefix}changes", f"GET {prefix}changes/{{change_id}}/timeline",
        f"GET {prefix}changes/{{change_id}}/full", f"POST {prefix}changes",
        f"POST {prefix}changes/submit", f"POST {prefix}new/preview",
        f"POST {prefix}clarifications/{{clarification_id}}/edit",
    }


def test_new_method_needs_documentation_and_old_exemptions_must_shrink():
    spec = {"paths": {"/api/example": {"get": {"responses": {"200": {}}}}}}
    legacy = {"GET /api/example", "POST /api/removed"}
    errors = list(guard.differences({"GET /api/example", "POST /api/example"}, spec, legacy))
    hint = ("POST /api/example", "workbench.openapi.json", "pnpm gen:api")
    assert any(all(part in msg for part in hint) for msg in errors)
    assert any("schema" in msg and "GET /api/example" in msg for msg in errors)
    assert sorted(msg for msg in errors if "stale" in msg) == [
        "Remove stale legacy entry: GET /api/example", "Remove stale legacy entry: POST /api/removed",
    ]


@pytest.mark.parametrize("status", ["200", "201", "204", "205"])
def test_success_responses_and_missing_handlers(status):
    response = {} if status in {"204", "205"} else {"content": {"application/json": {"schema": {"type": "object"}}}}
    spec = {"paths": {"/api/example": {"parameters": [], "post": {"responses": {status: response}}}}}
    assert not list(guard.differences({"POST /api/example"}, spec, set()))
    assert any("without dispatch: POST /api/example" in msg for msg in guard.differences(set(), spec, set()))


def test_success_schema_references_must_resolve():
    response = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Result"}}}}
    spec = {"components": {"responses": {"Success": response}}}
    operation = {"responses": {"200": {"$ref": "#/components/responses/Success"}}}
    assert not guard.success_schemas(operation, spec)
    spec["components"]["schemas"] = {"Result": {"type": "string"}}
    assert guard.success_schemas(operation, spec)
    operation["responses"]["201"] = {"content": {"application/json": {}}}
    assert not guard.success_schemas(operation, spec)
    assert not guard.success_schemas({"responses": {"400": response}}, spec)


def test_declarative_route_tables_and_operation_id_checks(tmp_path):
    collect(
        tmp_path,
        api='''
        from .errors import BASE
        raise AssertionError("must never execute application code")
        GET_ROUTES = {
            BASE + "/items": RouteSpec(list_items, "listItems"),
            BASE + "/legacy": RouteSpec(legacy_items),
        }
        POST_ROUTES = {
            BASE + "/items": RouteSpec(create_item, operation_id="createItem"),
        }
        ''',
    )
    assert guard.registered(tmp_path) == {
        "GET /api/example/items",
        "GET /api/example/legacy",
        "POST /api/example/items",
    }
    operations = guard.table_operations(tmp_path)
    assert operations == {
        "GET /api/example/items": "listItems",
        "GET /api/example/legacy": None,
        "POST /api/example/items": "createItem",
    }
    spec = {
        "paths": {
            "/api/example/items": {
                "get": {"operationId": "listItems"},
                "post": {"operationId": "wrongId"},
            }
        }
    }
    mismatches = list(guard.operation_mismatches(operations, spec))
    assert mismatches == [
        "Route table operationId mismatch for POST /api/example/items: routes_api='createItem', OpenAPI='wrongId'."
    ]
