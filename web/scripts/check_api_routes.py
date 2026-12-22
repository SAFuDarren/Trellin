# SPDX-License-Identifier: Apache-2.0
"""Compare workbench dispatch with OpenAPI without importing the application."""

import ast
import json
import sys
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = "/api/v1/workspaces/{workspace_id}/"
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
PATHS = {"path", "route.path", "handler.path", "self.path"}
FIX = "Add the operation and its success response schema to workbench.openapi.json, then run pnpm gen:api in web/."


def strings(node, names):
    """Expand only finite dispatch expressions, including table keys and composed paths."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name) and node.id in names:
        return strings(names[node.id], names)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
        items = node.keys if isinstance(node, ast.Dict) else node.elts
        return set().union(*(strings(item, names) for item in items))
    if isinstance(node, ast.IfExp):
        return strings(node.body, names) | strings(node.orelse, names)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return {a + b for a in strings(node.left, names) for b in strings(node.right, names)}
    if isinstance(node, ast.JoinedStr):
        return {"".join(parts) for parts in product(*(strings(part, names) for part in node.values))}
    if isinstance(node, ast.FormattedValue) and node.conversion == -1 and not node.format_spec:
        return strings(node.value, names)
    expr = ast.unparse(node) if node else "dictionary unpacking"
    raise ValueError(f"Cannot resolve route at line {getattr(node, 'lineno', '?')}: {expr}. "
                     "Use static paths or extend check_api_routes.py.")


def constants(*modules):
    return {
        name.id: stmt.value
        for module in modules
        for stmt in module.body if isinstance(stmt, ast.Assign)
        for name in stmt.targets if isinstance(name, ast.Name)
    }


def handlers(module, entry):
    """Follow module-local helpers, including dispatch groups held in tuples."""
    functions = {fn.name: fn for fn in module.body if isinstance(fn, ast.FunctionDef)}
    pending = [entry]
    while pending:
        fn = functions.pop(pending.pop(), None)
        if fn:
            yield fn
            pending.extend(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id in functions)


def direct_paths(fn, names):
    names = names | constants(fn)
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith":
            if ast.unparse(node.func.value) in PATHS and strings(node.args[0], names) - {"/api/", "/api/v1/"}:
                raise ValueError(f"Cannot resolve route prefix at line {node.lineno}. Extend check_api_routes.py.")
        if not isinstance(node, ast.Compare):
            continue
        left, right = ast.unparse(node.left), ast.unparse(node.comparators[0])
        if left in PATHS and right != "self.server.assets":
            yield from strings(node.comparators[0], names)
        elif right in PATHS and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            yield from strings(node.left, names)


def segment_paths(comparison, names):
    value = comparison.comparators[0]
    multiple = isinstance(comparison.ops[0], ast.In) and isinstance(value, (ast.Tuple, ast.List))
    choices = value.elts if multiple else [value]
    for segments in choices:
        if not isinstance(segments, (ast.List, ast.Tuple)):
            raise ValueError(f"Cannot resolve route segments at line {segments.lineno}. Extend check_api_routes.py.")
        yield from ("/".join(parts) for parts in product(*(strings(s, names) for s in segments.elts)))


def workspace_paths(fn, method, names):
    """Read v1 resource guards, detail templates, action tables and segment lists."""
    names = names | constants(fn)
    for node in ast.walk(fn):
        # A detail view is selected by {view_name: snapshot, ...}.get(view).
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            if isinstance(node.func.value, ast.Dict) and node.args and isinstance(node.args[0], ast.Name):
                names[node.args[0].id] = node.func.value
    for node in ast.walk(fn):
        if isinstance(node, ast.keyword) and node.arg == "route_path":
            yield from strings(node.value, names)
        if not isinstance(node, ast.If):
            continue
        guards = [(ast.unparse(c.left), c) for c in ast.walk(node.test) if isinstance(c, ast.Compare)]
        for key, comparison in guards:
            value = comparison.comparators[0]
            if key == "resource":
                yield from strings(value, names)
            if key.endswith("[5:]"):
                yield from segment_paths(comparison, names)
            if not key.endswith("[5]"):
                continue
            action_key = key.removesuffix("[5]") + "[7]"
            actions = [c.comparators[0] for index, c in guards if index == action_key]
            for resource in strings(value, names):
                if any(isinstance(n, ast.Name) and n.id == "_v1_clarification" for n in ast.walk(node)):
                    detail = resource + "/{clarification_id}"
                    if method == "GET":
                        yield detail
                    else:
                        yield from (f"{detail}/{a}" for a in strings(names["_CLARIFICATION_WRITES"], names))
                elif actions:
                    for action in actions:
                        yield from (f"{resource}/{{{resource}_id}}/{a}" for a in strings(action, names))
                elif not any(isinstance(n, ast.keyword) and n.arg == "route_path" for n in ast.walk(node)):
                    yield resource


def table_entries(module, verb, names):
    """Extract (route_key, operation_id) pairs from declarative GET_ROUTES / POST_ROUTES dicts."""
    table_name = f"{verb.upper()}_ROUTES"
    for stmt in module.body:
        if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Dict):
            continue
        if not any(isinstance(t, ast.Name) and t.id == table_name for t in stmt.targets):
            continue
        for key_node, val_node in zip(stmt.value.keys, stmt.value.values, strict=True):
            op_id = None
            if (
                isinstance(val_node, ast.Call)
                and isinstance(val_node.func, ast.Name)
                and val_node.func.id == "RouteSpec"
            ):
                if len(val_node.args) >= 2 and isinstance(val_node.args[1], ast.Constant):
                    op_id = val_node.args[1].value
                for kw in val_node.keywords:
                    if kw.arg == "operation_id" and isinstance(kw.value, ast.Constant):
                        op_id = kw.value.value
            for path in strings(key_node, names):
                yield f"{verb.upper()} {path}", op_id


def table_operations(workbench):
    def parse(name):
        path = workbench / f"{name}.py"
        return ast.parse(path.read_text(encoding="utf-8"), filename=path.name)

    api = parse("routes_api")
    names = constants(parse("errors"), api)
    operations = {}
    for verb in METHODS:
        for key, op_id in table_entries(api, verb, names):
            operations[key] = op_id
    return operations


def registered(workbench):
    def parse(name):
        path = workbench / f"{name}.py"
        return ast.parse(path.read_text(encoding="utf-8"), filename=path.name)

    api, v1, server = parse("routes_api"), parse("routes_v1"), parse("server")
    names, v1_names = constants(parse("errors"), api), constants(v1)
    routes = set()
    for verb in METHODS:
        method = verb.upper()
        for key, _ in table_entries(api, verb, names):
            routes.add(key)
        for fn in handlers(api, "dispatch_" + verb):
            routes.update(f"{method} {path}" for path in direct_paths(fn, names))
        for fn in handlers(v1, "handle_" + verb + "_v1"):
            routes.update(f"{method} {path}" for path in direct_paths(fn, v1_names))
            routes.update(f"{method} {WORKSPACE}{path}" for path in workspace_paths(fn, method, v1_names))
    for fn in ast.walk(server):
        if isinstance(fn, ast.FunctionDef) and fn.name.startswith("do_"):
            routes.update(f"{fn.name[3:]} {path}" for path in direct_paths(fn, names))
    return routes


def success_schemas(operation, spec):
    success = {code: r for code, r in operation.get("responses", {}).items() if code.startswith("2")}
    components = spec.get("components", {})
    for code, response in success.items():
        if code in {"204", "205"}:
            continue
        if "$ref" in response:
            name = response["$ref"].removeprefix("#/components/responses/")
            response = components.get("responses", {}).get(name, {})
        content = response.get("content", {})
        if not content:
            return False
        for media in content.values():
            schema = media.get("schema")
            if not isinstance(schema, dict) or not schema:
                return False
            ref = schema.get("$ref", "")
            if ref.startswith("#/components/schemas/") and ref.split("/")[-1] not in components.get("schemas", {}):
                return False
    return bool(success)


def differences(routes, spec, legacy):
    documented = set()
    for path, item in spec["paths"].items():
        for verb in sorted(METHODS.intersection(item)):
            key = f"{verb.upper()} {path}"
            documented.add(key)
            if not success_schemas(item[verb], spec):
                yield f"Missing success response schema: {key}. {FIX}"
    for key in sorted(routes - documented - legacy):
        yield f"Undocumented route: {key}. {FIX}"
    for key in sorted(documented - routes):
        yield f"OpenAPI operation without dispatch: {key}. Restore the handler or remove the operation."
    for key in sorted(legacy - (routes - documented)):
        yield f"Remove stale legacy entry: {key}"


def operation_mismatches(operations, spec):
    for key, declared in sorted(operations.items()):
        method, path = key.split(" ", 1)
        operation = spec.get("paths", {}).get(path, {}).get(method.lower())
        expected = operation.get("operationId") if isinstance(operation, dict) else None
        if declared != expected:
            yield (
                f"Route table operationId mismatch for {key}: "
                f"routes_api={declared!r}, OpenAPI={expected!r}."
            )


def check(root=ROOT):
    package = root / "research_multiplier"
    spec = json.loads((package / "schemas/workbench.openapi.json").read_text(encoding="utf-8"))
    lines = (root / "web/scripts/legacy-api-routes.txt").read_text(encoding="utf-8").splitlines()
    legacy = {line.strip() for line in lines if line.strip() and not line.startswith("#")}
    workbench = package / "workbench"
    return [
        *differences(registered(workbench), spec, legacy),
        *operation_mismatches(table_operations(workbench), spec),
    ]


if __name__ == "__main__":
    try:
        errors = check()
    except ValueError as error:
        sys.exit(str(error))
    if errors:
        sys.exit("\n".join(errors))
