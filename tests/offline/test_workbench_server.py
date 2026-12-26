"""Workbench request checks that run before any database access (docs/interfaces.md section 4)."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import http.client
from importlib.resources import files
import json
import threading
from types import SimpleNamespace
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
from referencing import Registry, Resource

from research_multiplier.storage import paths
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workbench import server as workbench_server
from research_multiplier.workbench.server import WorkbenchServer
from research_multiplier.workflows import desktop_intake_confirm, release_updates, workbench_agent_work, workbench_project_canvas

pytestmark = pytest.mark.offline


@contextmanager
def _serve(instance):
    thread = threading.Thread(
        target=instance.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True,
    )
    thread.start()
    try:
        yield
    finally:
        instance.shutdown()
        thread.join(timeout=2)
        assert not thread.is_alive(), "Workbench fixture server did not stop"


@pytest.fixture
def server(tmp_path):
    with WorkbenchServer(tmp_path, port=0) as instance, _serve(instance):
        yield instance


@pytest.fixture
def agent_work_polling(server, monkeypatch):
    store = SimpleNamespace()
    monkeypatch.setattr(paths, "use_workspace", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(workbench_server, "Store", lambda: nullcontext(store))
    return server, store


@pytest.mark.parametrize("error", [
    OSError("Synthetic I/O fault."),
    DatabaseOperationError("scheduler", "08006", retryable=True),
])
def test_agent_work_poll_recovers_without_another_wake(agent_work_polling, monkeypatch, error):
    instance, store = agent_work_polling
    polls = []
    delays = []

    def query(role, statement, worker, seconds):
        assert role == "scheduler" and "rm.claim_agent_work" in statement
        polls.append((worker, seconds))
        if len(polls) == 1:
            raise error
        return [{"result": None}]

    store.query = query
    monkeypatch.setattr(instance.closing, "wait", lambda timeout: delays.append(timeout))
    instance._run_agent_work()

    assert delays == [0.25]
    assert len(polls) == 2 and polls[0] == polls[1]
    assert instance._agent_work_thread is None


def test_agent_work_poll_exhaustion_preserves_diagnosis_and_can_reopen(agent_work_polling, monkeypatch, caplog):
    instance, store = agent_work_polling
    polls = []
    delays = []

    def offline(role, statement, worker, seconds):
        polls.append(worker)
        raise OSError("Synthetic unavailable database address.")

    store.query = offline
    monkeypatch.setattr(instance.closing, "wait", lambda timeout: delays.append(timeout))
    instance._run_agent_work()

    assert delays == [0.25, 0.5, 1.0]
    assert len(polls) == 4 and len(set(polls)) == 1
    assert instance._agent_work_thread is None
    assert "paused after 3 retries (OSError)" in caplog.text
    assert "Synthetic unavailable database address" not in caplog.text

    store.query = lambda role, statement, worker, seconds: polls.append(worker) or [{"result": None}]
    instance._run_agent_work()
    assert len(polls) == 5 and polls[-1] != polls[0]


@pytest.mark.parametrize("error", [
    ValueError("Synthetic invalid configuration."),
    DatabaseOperationError("scheduler", "42501"),
])
def test_agent_work_poll_stops_on_permanent_errors(agent_work_polling, monkeypatch, error):
    instance, store = agent_work_polling

    def invalid(*args):
        raise error

    store.query = invalid
    monkeypatch.setattr(instance.closing, "wait", lambda timeout: pytest.fail("Retried a permanent error."))
    instance._run_agent_work()
    assert instance._agent_work_thread is None


def test_agent_work_shutdown_interrupts_retry_wait(agent_work_polling, monkeypatch):
    instance, store = agent_work_polling
    waiting = threading.Event()
    wait = instance.closing.wait
    polls = []

    def offline(*args):
        polls.append(1)
        raise OSError("Synthetic I/O fault.")

    def track_wait(timeout):
        waiting.set()
        return wait(timeout)

    store.query = offline
    monkeypatch.setattr(instance.closing, "wait", track_wait)
    monkeypatch.setattr(workbench_server, "_AGENT_WORK_RETRY_DELAYS", (60,), raising=False)
    worker = threading.Thread(target=instance._run_agent_work, daemon=True)
    worker.start()
    try:
        assert waiting.wait(2)
    finally:
        instance.server_close()
        worker.join(2)

    assert not worker.is_alive()
    assert len(polls) == 1


def test_agent_work_poll_does_not_repeat_external_attempt_after_lost_finish_receipt(
    agent_work_polling, monkeypatch,
):
    instance, store = agent_work_polling
    task = {"id": str(uuid4()), "generation": 1}
    digest = "e" * 64
    performed = []
    steps = []

    def query(role, statement, *values):
        assert role == "scheduler"
        if "rm.claim_agent_work" in statement:
            steps.append("claim")
            return [{"result": task if len(steps) == 1 else None}]
        assert "rm.finish_agent_work" in statement and values[3:] == (digest, None)
        steps.append("finish")
        raise DatabaseOperationError("scheduler", "08006", retryable=True)

    store.query = query
    monkeypatch.setattr(instance.agent_work, "_execute", lambda item: performed.append(item) or digest)
    monkeypatch.setattr(instance.closing, "wait", lambda timeout: False)
    instance._run_agent_work()

    assert steps == ["claim", "finish", "claim"]
    assert performed == [task]


def test_agent_work_human_database_errors_keep_the_public_mapping():
    def unavailable(*args):
        raise DatabaseOperationError("human", "08006", retryable=True)

    store = SimpleNamespace(query=unavailable)
    with pytest.raises(workbench_agent_work.AgentWorkError, match="agentWork.unavailable"):
        workbench_agent_work._query(store, "human", "SELECT fixture")


def request(server, method, path, *, body=None, headers=None, session=True, origin=True):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    sent = dict(headers or {})
    if session:
        sent.setdefault("X-RM-Session", server.session)
    if origin and method == "POST":
        sent.setdefault("Origin", server.origin)
    payload = None
    if body is not None:
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        sent.setdefault("Content-Type", "application/json")
    connection.request(method, path, body=payload, headers=sent)
    response = connection.getresponse()
    content = response.read()
    connection.close()
    return response, content


def test_confirmed_intake_map_reads_only_the_authenticated_workspace(server, tmp_path):
    route = "/api/project-canvas/intake"
    missing = {"intake": None}
    code, body = request(server, "GET", route)
    assert code.status == 200 and json.loads(body) == missing

    pin = {"path": "paper.pdf", "sha256": "a" * 64}
    question = "How are tokens labeled?"
    items = [
        {"id": "i1", "kind": "definition", "label": "Token",
         "source": {**pin, "page": 3, "quote": "A token has a label."}},
        {"id": "i2", "kind": "theorem", "label": "Unique label",
         "source": {**pin, "page": 4, "quote": "The label is unique."}},
    ]
    draft = {"title": "Token study", "question": question, "sources": [pin], "items": items,
             "links": [{"from": "i2", "to": "i1", "kind": "suggested_dependency"}]}
    desktop_intake_confirm.publish(server.workspace, draft)
    expected = {"intake": {"question": question, "items": [
        {**item, "source": {"file": pin["path"], "page": item["source"]["page"], "quote": item["source"]["quote"]}}
        for item in items
    ], "links": [{"dependent": "i2", "prerequisite": "i1"}]}}
    code, body = request(server, "GET", route)
    assert code.status == 200 and json.loads(body) == expected
    assert request(server, "GET", route, session=False)[0].status == 403
    assert request(server, "GET", route + "?workspace=another")[0].status == 400
    with WorkbenchServer(tmp_path / "another", port=0) as other, _serve(other):
        code, body = request(other, "GET", route)
        assert code.status == 200 and json.loads(body) == missing

    manifest = server.workspace / "inputs" / "project-intake.json"
    changed = json.loads(manifest.read_bytes())
    changed["draft"]["question"] = "An unconfirmed edit"
    manifest.write_text(json.dumps(changed))
    code, body = request(server, "GET", route)
    assert code.status == 200 and json.loads(body) == {**missing, "unavailable": True}


@contextmanager
def _profile_server(workspace, connections):
    with WorkbenchServer(workspace, port=0) as instance:
        instance.connections = SimpleNamespace(list=lambda: list(connections))
        with _serve(instance):
            yield instance


def test_team_agent_settings_are_scoped_to_the_local_project(tmp_path, monkeypatch):
    monkeypatch.setenv("RM_TRELLIN_HOME", str(tmp_path / "app"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    first = paths.initialize_workspace(tmp_path / "first")
    second = paths.initialize_workspace(tmp_path / "second")
    connection = {"id": str(uuid4()), "status": "connected", "fingerprint": "fixture"}
    connections = [connection]
    profile = {
        "id": str(uuid4()), "revision": 0, "connection_id": connection["id"], "name": "Paper reviewer",
        "description": "Check evidence", "avatar": "book", "instructions": "Review the stated assumptions.",
        "starters": ["Which assumptions matter?"],
    }
    route = "/api/team-agents"
    save = route + "/save"

    def inspect(instance, method, path, *, expected=200, **options):
        response, content = request(instance, method, path, **options)
        assert response.status == expected
        return json.loads(content)

    with _profile_server(first, connections) as instance:
        assert request(instance, "GET", route, session=False)[0].status == 403
        assert request(instance, "POST", save, body=profile, origin=False)[0].status == 403
        assert request(instance, "POST", save, body=profile, headers={"Origin": "https://foreign.test"})[0].status == 403
        assert inspect(instance, "GET", route) == {"agents": []}
        for invalid in ({"name": "   "}, {"starters": [""]}, {"avatar": "image.png"}, {"workspace_id": str(uuid4())}):
            assert inspect(instance, "POST", save, body={**profile, **invalid}, expected=400) == {
                "error": "team_agents.invalid",
            }
        assert inspect(instance, "POST", save, body={**profile, "connection_id": str(uuid4())}, expected=409) == {
            "error": "team_agents.connection_unavailable",
        }
        with ThreadPoolExecutor(max_workers=2) as requests:
            saved, repeated = [
                result["agent"] for result in requests.map(
                    lambda _: inspect(instance, "POST", save, body=profile), range(2)
                )
            ]
        assert saved == {**profile, "revision": 1}
        assert repeated == saved
        assert inspect(instance, "GET", route) == {"agents": [saved]}
        edited = {**saved, "name": "Method reviewer"}
        updated = inspect(instance, "POST", save, body=edited)["agent"]
        assert updated == {**edited, "revision": 2}
        assert inspect(instance, "POST", save, body=edited) == {"agent": updated}
        assert inspect(instance, "POST", save, body={**saved, "name": "Stale editor"}, expected=409) == {
            "error": "team_agents.conflict",
        }
        original_session = instance.session

    with _profile_server(second, connections) as instance:
        assert request(instance, "GET", route, headers={"X-RM-Session": original_session})[0].status == 403
        assert inspect(instance, "GET", route) == {"agents": []}
        assert inspect(instance, "POST", save, body=updated, expected=409) == {"error": "team_agents.conflict"}

    connections.clear()
    with _profile_server(first, connections) as instance:
        assert inspect(instance, "GET", route) == {"agents": [updated]}
        assert inspect(instance, "POST", save, body=edited) == {"agent": updated}
        assert inspect(instance, "POST", save, body={**updated, "name": "Unavailable"}, expected=409) == {
            "error": "team_agents.connection_unavailable",
        }
        replacement = {"id": str(uuid4()), "status": "untested", "fingerprint": "replacement"}
        connections.append(replacement)
        relink = {**updated, "connection_id": replacement["id"]}
        assert inspect(instance, "POST", save, body=relink) == {"agent": {**relink, "revision": 3}}


def test_squad_routes_bind_session_origin_workspace_and_read_only_offer(tmp_path, monkeypatch):
    monkeypatch.setenv("RM_TRELLIN_HOME", str(tmp_path / "app"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    workspace = paths.initialize_workspace(tmp_path / "project")
    offer = uuid4()
    workspace_id = paths.workspace_id(workspace)
    registry = [{"id": str(uuid4()), "status": "connected", "fingerprint": "a" * 64}]
    route = "/api/team-squads"
    save = route + "/save"
    agents = [{"id": str(uuid4()), "name": name, "revision": 1, "connection_id": registry[0]["id"]}
              for name in ("Executor", "Reviewer")]
    squad = {"id": str(uuid4()), "revision": 0, "template_id": "execute-and-review", "template_version": 1,
             "name": "Test team", "executor_id": agents[0]["id"], "reviewer_id": agents[1]["id"]}
    query = f"{route}?squad={squad['id']}&offer={offer}"

    def read_only(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    pins = []
    unsupported = uuid4()
    directions = {
        offer: {"title": "Test", "required_capabilities": ["work.read"]},
        unsupported: {"title": "Private direction", "required_capabilities": ["work.read", "file.read"]},
    }

    def read_offer(role, sql, *values):
        assert role == "human"
        if "to_regprocedure" in sql:
            return [{"installed": True}]
        assert sql == "SELECT * FROM rm.read_research_offers(%s,%s)" and values[0] == workspace_id
        identifier = values[1]
        return ([{"id": identifier, "direction": directions[identifier], "inputs": pins,
                  "created_at": datetime.now(timezone.utc)}] if identifier in directions else [])

    store = SimpleNamespace(workspace_id=workspace_id, local_user=lambda: {"id": uuid4()},
                            transaction=read_only, query=read_offer)
    monkeypatch.setattr(workbench_server, "Store", lambda: nullcontext(store))
    with _profile_server(workspace, registry) as instance:
        instance.team_agents = SimpleNamespace(list=lambda: agents)
        assert request(instance, "GET", route, session=False)[0].status == 403
        assert request(instance, "GET", query, headers={"Origin": "https://foreign.test"})[0].status == 403
        assert request(instance, "POST", save, body=squad, origin=False)[0].status == 403
        assert request(instance, "POST", save, body=squad, session=False)[0].status == 403
        assert request(instance, "POST", save, body=b"x" * 4097)[0].status == 400
        assert request(instance, "GET", query + "&squad=more")[0].status == 400
        assert json.loads(request(instance, "GET", route)[1])["squads"] == []
        assert json.loads(request(instance, "POST", save, body=squad)[1]) == {"squad": {**squad, "revision": 1}}

        response, content = request(instance, "GET", query)
        assert response.status == 200 and json.loads(content)["execution_authorized"] is False
        assert json.loads(content)["plan"]["offer"]["id"] == str(offer)
        response, content = request(instance, "GET", query.replace(str(offer), str(unsupported)))
        assert response.status == 409 and json.loads(content) == {"error": "agentWork.capabilityUnavailable"}
        pin = {"source_id": str(workspace_id), "reference_id": str(uuid4()), "sha256": "a" * 64}
        pins.append(pin)
        response, content = request(instance, "GET", query)
        assert response.status == 409 and json.loads(content) == {"error": "research_issue.input_unavailable"}
        observed = {"source_id": str(workspace_id), "revision": "r1", "status": "available",
                    "files": [{**pin, "status": "changed", "sha256": "b" * 64}]}
        instance.source_observer = SimpleNamespace(current_snapshot=lambda: observed)
        response, content = request(instance, "GET", query)
        assert response.status == 409 and json.loads(content) == {"error": "research_issue.input_changed"}
        observed["files"] = [{**pin, "status": "available"}]
        response, content = request(instance, "GET", query)
        assert response.status == 200 and json.loads(content)["plan"]["offer"]["inputs"] == [pin]
        response, content = request(instance, "GET", query.replace(str(offer), str(uuid4())))
        assert response.status == 404 and json.loads(content) == {"error": "research_issue.not_found"}
        store.local_user = lambda: None
        response, content = request(instance, "GET", query)
        assert response.status == 403 and json.loads(content) == {"error": "research_issue.identity_required"}

        def database_unavailable(*args, **kwargs):
            raise ValueError("Synthetic private database setting")

        store.transaction = database_unavailable
        response, content = request(instance, "GET", query)
        assert response.status == 503 and json.loads(content) == {"error": "team_squads.unavailable"}


def test_canvas_layout_and_links_persist_without_crossing_workspace_boundaries(tmp_path, monkeypatch):
    first_workspace = paths.initialize_workspace(tmp_path / "first")
    second_workspace = paths.initialize_workspace(tmp_path / "second")
    settings = tmp_path / "settings" / "canvas.sqlite3"
    first, second = sorted((str(uuid4()), str(uuid4())))
    foreign = str(uuid4())
    visible = {first, second}
    endpoint = "/api/project-canvas"
    move = {"action": "move", "id": first, "x": 174, "y": -23}
    link = {"action": "link", "source": second, "target": first}
    unlink = {**link, "action": "unlink"}
    empty = {"positions": {}, "links": []}

    def configure(instance, identifiers):
        monkeypatch.setattr(instance, "project_canvas",
                            workbench_project_canvas.ProjectCanvas(instance.workspace, settings_file=settings))
        monkeypatch.setattr(instance, "read", lambda workflow, *args: workflow(identifiers, *args))
        monkeypatch.setattr(instance, "write", lambda *args: pytest.fail("Canvas metadata changes the proof database"))

    def post(instance, body, status=200):
        response, payload = request(instance, "POST", endpoint, body=body)
        assert response.status == status, payload
        return json.loads(payload)

    def snapshot(instance):
        response, payload = request(instance, "GET", endpoint)
        assert response.status == 200, payload
        return json.loads(payload)

    monkeypatch.setattr(workbench_project_canvas.proof_graph, "visible_claim_ids",
                        lambda visible, identifiers: visible.intersection(identifiers))
    monkeypatch.setattr(workbench_project_canvas.proof_graph, "canvas_claim_index",
                        lambda visible: {"claims": [{"id": identifier} for identifier in sorted(visible)]})
    with _profile_server(first_workspace, ()) as instance:
        configure(instance, visible)
        assert request(instance, "GET", endpoint, session=False)[0].status == 403
        assert request(instance, "GET", endpoint + "/claims", session=False)[0].status == 403
        assert request(instance, "GET", endpoint + "?project=other")[0].status == 400
        response, payload = request(instance, "GET", endpoint + "/claims")
        assert response.status == 200
        assert json.loads(payload) == {"claims": [{"id": first}, {"id": second}]}
        assert request(instance, "POST", endpoint, body=move, session=False)[0].status == 403
        assert request(instance, "POST", endpoint, body=move, origin=False)[0].status == 403
        assert request(instance, "POST", endpoint, body=move, headers={"Origin": "https://foreign.test"})[0].status == 403
        assert snapshot(instance) == empty
        for body in ({**move, "x": True}, {**move, "y": float("nan")}, {**move, "y": 10**20},
                     {**move, "project": foreign}, {**link, "source": first}, {**link, "directed": 1}):
            assert post(instance, body, 400) == {"error": "project_canvas.invalid"}
        assert post(instance, {**link, "source": foreign}, 409) == {"error": "project_canvas.missing"}
        assert not settings.exists()

        other_position = {**move, "id": second, "x": 100}
        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(lambda body: post(instance, body), (move, other_position, link)))
        assert snapshot(instance) == {
            "positions": {first: {"x": 174, "y": -23}, second: {"x": 100, "y": -23}},
            "links": [{"source": second, "target": first, "directed": True}],
        }
        expected = {
            "positions": {first: {"x": 174, "y": -23}, second: {"x": 100, "y": -23}},
            "links": [{"source": first, "target": second, "directed": True}],
        }
        assert post(instance, {**link, "source": first, "target": second}) == expected
        undirected = {
            "positions": expected["positions"],
            "links": [{"source": first, "target": second, "directed": False}],
        }
        assert post(instance, {**link, "directed": False}) == undirected
        assert post(instance, {**link, "source": first, "target": second}) == expected

    with _profile_server(second_workspace, ()) as instance:
        configure(instance, {foreign})
        assert snapshot(instance) == empty
        assert post(instance, move, 409) == {"error": "project_canvas.missing"}
        assert post(instance, unlink) == empty

    visible.remove(second)
    with _profile_server(first_workspace, ()) as instance:
        configure(instance, visible)
        assert snapshot(instance) == expected
        unlinked = {**expected, "links": []}
        assert post(instance, unlink) == unlinked
        assert post(instance, unlink) == unlinked


def test_idea_visibility_uses_the_authenticated_read_path_and_preserves_project_ideas(tmp_path, monkeypatch):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    store = SimpleNamespace(workspace_id=paths.workspace_id(workspace), local_user=lambda: {"id": "fixture"})
    settings = tmp_path / "canvas.sqlite3"
    endpoint = "/api/project-canvas/ideas"
    visibility = endpoint + "?view=visibility"
    hide = {"action": "visibility", "visible": False}
    defaults = {"available": True, "visible": True, "hidden_ids": []}
    with _profile_server(workspace, ()) as instance:
        monkeypatch.setattr(instance, "project_canvas",
                            workbench_project_canvas.ProjectCanvas(workspace, settings_file=settings))
        monkeypatch.setattr(instance, "read", lambda workflow, *args: workflow(store, *args))
        monkeypatch.setattr(instance, "write", lambda *args: pytest.fail("Visibility changed the proof database"))

        def read(path):
            response, payload = request(instance, "GET", path)
            assert response.status == 200, payload
            return json.loads(payload)

        def post(document, status=200):
            response, payload = request(instance, "POST", endpoint, body=document)
            assert response.status == status, payload
            return json.loads(payload)

        assert request(instance, "GET", visibility, session=False)[0].status == 403
        assert request(instance, "GET", visibility + "&author=other")[0].status == 400
        assert request(instance, "POST", endpoint, body=hide, origin=False)[0].status == 403
        assert request(instance, "POST", endpoint, body=hide, session=False)[0].status == 403
        foreign = {"Origin": "https://foreign.test"}
        assert request(instance, "POST", endpoint, body=hide, headers=foreign)[0].status == 403
        assert read(visibility) == defaults
        for bad in ({"action": "visibility"}, {**hide, "visible": 1}, {**hide, "id": None},
                    {**hide, "id": ""}, {**hide, "id": "invalid"}, {**hide, "author": "other"},
                    {**hide, "workspace_id": str(uuid4())}):
            assert post(bad, 400) == {"error": "project_canvas.invalid"}
        assert not settings.exists()
        original = post({"action": "create", "title": "Example", "note": "Private fixture text"})["idea"]
        hidden = post({**hide, "id": original["id"]})
        assert hidden == {**defaults, "hidden_ids": [original["id"]]}
        assert post(hide) == read(visibility) == {**hidden, "visible": False}
        assert read(endpoint) == {"ideas": [original]}
        store.local_user = lambda: None
        assert read(visibility) == {**defaults, "available": False}
        assert post(hide, 503) == {"error": "project_canvas.unavailable"}
        assert read(endpoint) == {"ideas": [original]}


def test_canvas_foundations_is_private_and_reports_missing_schema(server, monkeypatch):
    endpoint = "/api/project-canvas/foundations"

    def query(role, statement):
        assert role == "human" and "rm.proof_graph_frozen_basis" in statement
        return []

    store = SimpleNamespace(query=query)
    monkeypatch.setattr(server, "read", lambda workflow: workflow(store))
    assert request(server, "GET", endpoint, session=False)[0].status == 403
    assert request(server, "GET", endpoint + "?project=other")[0].status == 400
    assert request(server, "POST", endpoint, body={})[0].status == 404
    response, payload = request(server, "GET", endpoint)
    assert response.status == 200
    assert json.loads(payload) == {"nodes": [], "edges": []}

    def missing(*args):
        raise DatabaseOperationError("human", "42883", "Internal database detail.")

    store.query = missing
    response, payload = request(server, "GET", endpoint)
    assert response.status == 409
    assert json.loads(payload) == {
        "error": "This project database needs the workbench schema. See the workbench guide.",
    }


def test_page_is_served_with_strict_security_headers(server):
    response, content = request(server, "GET", "/", session=False)
    assert response.status == 200
    assert b'<div id="root"></div>' in content
    policy = response.getheader("Content-Security-Policy")
    assert "default-src 'none'" in policy and "script-src 'self'" in policy
    # Same-origin images only, so the packaged favicon loads and nothing else does.
    assert "img-src 'self'" in policy and "img-src *" not in policy
    assert response.getheader("Cache-Control") == "no-store"
    assert response.getheader("X-Content-Type-Options") == "nosniff"
    assert response.getheader("X-Frame-Options") == "DENY"


def test_api_requires_the_session_token(server):
    response, _ = request(server, "GET", "/api/claims", session=False)
    assert response.status == 403
    response, _ = request(server, "GET", "/api/claims", headers={"X-RM-Session": "wrong"})
    assert response.status == 403


def test_foreign_host_and_origin_are_refused(server):
    response, _ = request(server, "GET", "/", session=False, headers={"Host": "evil.example"})
    assert response.status == 403
    response, _ = request(server, "GET", "/api/claims", headers={"Origin": "http://evil.example"})
    assert response.status == 403


def test_release_updates_are_local_and_separate_from_research(server, tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("An unauthorized or read-only settings request must not use the research DB or network.")

    settings = tmp_path / "local-config" / "release-updates.sqlite3"
    monkeypatch.setattr(server, "release_updates", release_updates.ReleaseUpdates(
        settings, installed_version=lambda: "1.0.18",
    ))
    monkeypatch.setattr(server, "read", unexpected)
    monkeypatch.setattr(server, "write", unexpected)
    monkeypatch.setattr(release_updates, "HTTPSConnection", unexpected)
    path = "/api/release-updates"
    body = {"action": "check"}
    assert request(server, "GET", path, session=False)[0].status == 403
    assert request(server, "POST", path, body=body, session=False)[0].status == 403
    assert request(server, "POST", path, body=body, origin=False)[0].status == 403
    assert request(server, "POST", path, body=body, headers={"Origin": "https://elsewhere.test"})[0].status == 403
    assert request(server, "GET", path + "?action=check")[0].status == 400
    assert request(server, "POST", path, body={**body, "workspace_id": "project"})[0].status == 400
    assert request(server, "POST", path, body={**body, "url": "https://elsewhere.test"})[0].status == 400
    response, content = request(server, "GET", path)
    assert response.status == 200 and json.loads(content)["installed_version"] == "1.0.18"
    assert request(server, "POST", path, body={"action": "auto_check"})[0].status == 200
    assert not settings.exists()
    response, content = request(server, "POST", path, body={"action": "automatic", "enabled": True})
    assert response.status == 200 and json.loads(content)["automatic"] is True
    assert settings.is_file()


def test_model_connections_are_session_bound_and_do_not_read_the_project(server, tmp_path, monkeypatch):
    from research_multiplier.models.connections import Registry

    registry = Registry(tmp_path / "connections.sqlite3")
    monkeypatch.setattr(server, "connections", registry)
    monkeypatch.setattr(server, "read", lambda *args: pytest.fail("Unexpected project access"))
    path = "/api/model-connections"
    body = {"model": "example-model", "provider": "codex-cli"}
    assert request(server, "GET", path, session=False)[0].status == 403
    assert request(server, "POST", path + "/add", body=body, session=False)[0].status == 403
    assert request(server, "POST", path + "/add", body=body, origin=False)[0].status == 403
    assert request(server, "POST", path + "/add", body=body, headers={"Origin": "https://foreign.test"})[0].status == 403
    assert json.loads(request(server, "GET", path)[1]) == {"connections": []}
    response, content = request(server, "POST", path + "/add", body=body)
    assert response.status == 200
    connection = json.loads(content)
    assert set(connection) == {"id", "provider", "model", "label", "status", "fingerprint"}
    assert json.loads(request(server, "GET", path)[1]) == {"connections": [connection]}
    assert request(server, "POST", path + "/remove", body={"id": connection["id"]})[0].status == 200
    assert json.loads(request(server, "GET", path)[1]) == {"connections": []}


def test_native_connections_are_discovered_and_selected_only_in_the_bound_session(server, tmp_path, monkeypatch):
    from research_multiplier.models import cli_executor, connections

    executable = tmp_path / "claude"
    executable.write_text("fixture")
    login = []

    def find_binary(provider, selected):
        if provider == "claude-code" and selected in {None, str(executable)}:
            return str(executable)

    def unexpected(*args, **kwargs):
        pytest.fail("An unauthorized or native connection request must not read a project or invoke inference.")

    monkeypatch.setattr(server, "connections", connections.Registry(tmp_path / "connections.sqlite3"))
    monkeypatch.setattr(server, "read", unexpected)
    monkeypatch.setattr(server, "write", unexpected)
    monkeypatch.setattr(connections, "_adapter", unexpected)
    monkeypatch.setattr(connections, "_binary", find_binary)
    monkeypatch.setattr(cli_executor, "require_native_login", lambda *args: login.append(args))

    discovery = "/api/model-connections/native"
    connect = "/api/model-connections/add-native"
    body = {"provider": "claude-code"}
    assert request(server, "GET", discovery, session=False)[0].status == 403
    assert request(server, "GET", discovery, headers={"Origin": "https://foreign.test"})[0].status == 403
    assert request(server, "GET", discovery + "?provider=claude-code")[0].status == 400
    assert request(server, "POST", connect, body=body, session=False)[0].status == 403
    assert request(server, "POST", connect, body=body, origin=False)[0].status == 403
    assert request(server, "POST", connect, body={**body, "binary": str(executable)})[0].status == 409
    assert not login

    response, content = request(server, "GET", discovery)
    assert response.status == 200
    assert json.loads(content) == {"providers": [{"provider": "claude-code", "status": "signed_in", "models": [
        {"id": "sonnet", "label": "Sonnet"}, {"id": "opus", "label": "Opus"},
        {"id": "haiku", "label": "Haiku"}, {"id": "fable", "label": "Fable"},
    ]}]}
    assert server.connections.list() == []

    response, content = request(server, "POST", connect, body={**body, "model": "opus"})
    assert response.status == 200
    saved = json.loads(content)
    assert saved["provider"] == "claude-code" and saved["model"] == "opus"
    assert server.connections.list() == [saved]
    assert login == [("claude-code", str(executable))] * 2


@pytest.mark.parametrize(("resource", "prefix", "is_detail"), [
    ("claims", "claims", False),
    ("agent-work", "agent_work", False),
    ("agent-work", "agent_work", True),
])
def test_versioned_workspace_reads_reject_unauthorized_and_invalid_requests(server, monkeypatch, capsys,
                                                                          resource, prefix, is_detail):
    workspace_id = str(uuid4())
    template = "/api/v1/workspaces/{workspace_id}/" + resource
    path = template.format(workspace_id=workspace_id)
    task_id = str(uuid4())
    if is_detail:
        template += "/{task_id}"
        path += "/" + task_id

    def unexpected_read(*args):
        pytest.fail("A malformed or unauthorized request must not read the project's records.")

    monkeypatch.setattr(server, "read", unexpected_read)
    requests = (
        (path, 401, "request.unauthenticated", {"session": False}),
        (path, 401, "request.unauthenticated", {"headers": {"X-RM-Session": "wrong"}}),
        (path, 403, "request.forbidden", {"headers": {"Host": "foreign.example"}}),
        (path, 403, "request.forbidden", {"headers": {"Origin": "http://foreign.example"}}),
        (path + "?limit=1", 400, f"{prefix}.invalid_query", {}),
        (path + "?", 400, f"{prefix}.invalid_query", {}),
        (path.replace(workspace_id, "bad-address"), 404, f"{prefix}.not_found", {}),
    )
    if is_detail:
        requests += ((path.replace(task_id, "bad-task"), 404, "agent_work.not_found", {}),)
    request_ids = set()
    for target, status, code, options in requests:
        response, content = request(server, "GET", target, **options)
        identifier = response.getheader("X-Request-Id")
        request_ids.add(UUID(identifier))
        assert response.status == status
        assert response.getheader("Cache-Control") == "no-store"
        assert json.loads(content)["error"]["code"] == code
        assert json.loads(content)["error"]["request_id"] == identifier
        record = json.loads(capsys.readouterr().err)
        assert record.pop("duration_ms") >= 0
        assert record == {
            "route": template, "status": status, "request_id": identifier,
        }
    assert len(request_ids) == len(requests)


@pytest.mark.parametrize(("error", "status", "code"), [
    (DatabaseOperationError("human", "08001", "private DSN fixture"), 503, "database.unavailable"),
    (ValueError("private DSN fixture"), 503, "database.unavailable"),
    (RuntimeError("private DSN fixture"), 500, "request.failed"),
])
def test_versioned_claims_errors_redact_diagnostics(server, monkeypatch, capsys, error, status, code):
    def unavailable(*args):
        raise error

    monkeypatch.setattr(server, "read", unavailable)
    path = "/api/v1/workspaces/d42ca2f7-9288-47af-b7e5-1150e6df5304/claims"
    response, content = request(server, "GET", path)
    assert response.status == status and b"private DSN fixture" not in content
    assert json.loads(content)["error"]["code"] == code
    assert "private DSN fixture" not in capsys.readouterr().err


@pytest.mark.parametrize(("installed", "archived"), [(True, False), (True, True), (False, False)])
def test_versioned_agent_work_matches_legacy_without_waking_worker(agent_work_polling, capsys, installed, archived):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    task_id, agent_id, origin = str(uuid4()), str(uuid4()), str(uuid4())
    date = "2026-01-01T00:00:00Z"
    sql_reads = []
    wakeups = []

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def query(role, statement):
        assert role == "human"
        sql_reads.append(statement)
        if "rm.read_agent_work_squad_origins(uuid[])" in statement:
            return [{"result": False}]
        if "to_regprocedure" in statement:
            return [{"installed": installed}]
        assert installed and "SELECT rm.list_agent_work()" in statement
        return [{"result": [{
            "id": task_id, "spec": {
                "mode": "draft", "title": "Fixture title", "agent_name": "Fixture agent", "agent_id": agent_id,
                "instructions": "Fixture instructions",
            },
            "state": "queued", "created_at": date, "updated_at": date, "attempt": None,
            **({"archived_workspace_id": origin} if archived else {}),
        }]}]

    store.transaction = transaction
    store.query = query
    server._wake_agent_work = lambda: wakeups.append(True)

    template = "/api/v1/workspaces/{workspace_id}/agent-work"
    path = template.format(workspace_id=store.workspace_id)
    response, payload = request(server, "GET", path)
    assert response.status == 200
    assert not wakeups
    identifier = response.getheader("X-Request-Id")
    assert UUID(identifier)
    assert response.getheader("Cache-Control") == "no-store"
    record = json.loads(capsys.readouterr().err)
    assert record.pop("duration_ms") >= 0
    assert record == {"route": template, "status": 200, "request_id": identifier}

    assert not any("read_agent_work_squad_origins" in statement for statement in sql_reads)
    previous, legacy = request(server, "GET", "/api/agent-work")
    assert previous.status == 200
    assert len(wakeups) == int(installed and not archived)
    snapshot = json.loads(payload)
    assert snapshot == {"items": json.loads(legacy)["tasks"], "next_cursor": None, "available": installed}
    assert [task["id"] for task in snapshot["items"]] == ([task_id] if installed else [])

    _agent_work_response_schema(template).validate(snapshot)

    reads = sql_reads.copy()
    response, payload = request(server, "GET", template.format(workspace_id=uuid4()))
    assert response.status == 404
    error = json.loads(payload)
    error_schema = json.loads(files("research_multiplier").joinpath("schemas/error.schema.json").read_text())
    Draft202012Validator(error_schema).validate(error)
    assert error["error"]["code"] == "agent_work.not_found"
    assert error["error"]["request_id"] == response.getheader("X-Request-Id")
    assert sql_reads == reads


def _agent_work_response_schema(template):
    schemas = files("research_multiplier").joinpath("schemas")
    openapi = json.loads(schemas.joinpath("workbench.openapi.json").read_text(encoding="utf-8"))
    fields = json.loads(schemas.joinpath("agent-work.schema.json").read_text(encoding="utf-8"))
    registry = Registry().with_resource(fields["$id"], Resource.from_contents(fields))
    schema = openapi["paths"][template]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    return Draft202012Validator(
        {"$id": "https://research-multiplier.dev/schemas/workbench.openapi.json", **schema},
        registry=registry, format_checker=FormatChecker(),
    )


def test_versioned_research_issue_preview_uses_only_current_workspace_and_note(
    agent_work_polling, monkeypatch, capsys,
):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    store.local_user = lambda: {"id": uuid4()}
    claim, revision = uuid4(), uuid4()
    node = f"goal:{claim}"
    reads = []

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def read_note(given_store, claim_id, node_id):
        assert given_store is store
        reads.append((claim_id, node_id))
        draft = {"revision": revision, "text": "  Synthetic question from the private draft.  "}
        return {"draft": draft if (claim_id, node_id) == (claim, node) else None}

    store.transaction = transaction
    monkeypatch.setattr(workbench_server.workbench_proof_drafts, "read", read_note)
    template = "/api/v1/workspaces/{workspace_id}/research-issues/preview"
    endpoint = template.format(workspace_id=store.workspace_id)
    fields = {
        "title": "  Synthetic direction  ", "deliverable": "A reproducible result.",
        "acceptance_criteria": "Record the boundary conditions.",
        "required_capabilities": ["verification.lean", "literature-review"],
    }
    source = {"claim_id": str(claim), "node_id": node, "draft_revision": str(revision)}
    document = {**fields, "proof_note": source}
    response, raw = request(server, "POST", endpoint, body=document)
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    request_id = response.getheader("X-Request-Id")
    assert UUID(request_id)
    expected = {"draft": {
        **fields, "title": "Synthetic direction", "claim_id": str(claim), "proof_note": source,
        "question": "Synthetic question from the private draft.",
        "required_capabilities": ["literature-review", "verification.lean"],
    }}
    assert json.loads(raw) == expected
    entry = json.loads(capsys.readouterr().err)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": template, "status": 200, "request_id": request_id}
    response, repeated = request(server, "POST", endpoint, body=document)
    assert response.status == 200 and json.loads(repeated) == expected
    response, inline = request(server, "POST", endpoint, body={**fields, "question": "An inline question."})
    assert response.status == 200
    assert json.loads(inline) == {"draft": {
        **expected["draft"], "question": "An inline question.", "claim_id": None, "proof_note": None,
    }}

    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    operation = openapi["paths"][template]["post"]
    input_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    output_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    Draft202012Validator(input_schema, format_checker=FormatChecker()).validate(document)
    Draft202012Validator(input_schema, format_checker=FormatChecker()).validate({**fields, "question": "Question."})
    Draft202012Validator({**output_schema, "components": openapi["components"]},
                          format_checker=FormatChecker()).validate(expected)

    for path, body, options, status, code in (
        (endpoint, document, {"session": False}, 401, "request.unauthenticated"),
        (endpoint, document, {"origin": False}, 403, "request.forbidden"),
        (endpoint + "?send=true", document, {}, 400, "research_issue.invalid"),
        (endpoint, {**document, "question": "Two sources."}, {}, 400, "research_issue.invalid"),
        (endpoint, {**document, "required_capabilities": ["bad capability"]}, {}, 400, "research_issue.invalid"),
        (endpoint, {**document, "required_capabilities": ["repeat", "repeat"]}, {}, 400, "research_issue.invalid"),
        (endpoint, {**document, "title": chr(0xD800)}, {}, 400, "research_issue.invalid"),
        (template.format(workspace_id=uuid4()), document, {}, 404, "research_issue.not_found"),
        (endpoint, {**document, "proof_note": {**source, "node_id": "wrong"}}, {}, 404, "research_issue.not_found"),
        (endpoint, {**document, "proof_note": {**source, "draft_revision": str(uuid4())}}, {}, 409,
         "research_issue.stale"),
    ):
        response, raw = request(server, "POST", path, body=body, **options)
        assert response.status == status
        error = json.loads(raw)["error"]
        assert error["code"] == code and error["request_id"] == response.getheader("X-Request-Id")
    assert reads == [(claim, node), (claim, node), (claim, "wrong"), (claim, node)]
    store.local_user = lambda: None
    response, raw = request(server, "POST", endpoint, body=document)
    assert response.status == 403 and json.loads(raw)["error"]["code"] == "research_issue.identity_required"
    log = capsys.readouterr().err
    assert "Synthetic" not in log and str(claim) not in log and str(store.workspace_id) not in log


def test_versioned_research_offers_validate_and_project_trusted_source(agent_work_polling, capsys):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    store.local_user = lambda: {"id": uuid4()}
    workspace, offer, reference = str(store.workspace_id), str(uuid4()), str(uuid4())
    template = "/api/v1/workspaces/{workspace_id}/research-issues"
    endpoint = template.format(workspace_id=workspace)
    digest = "a" * 64
    offers = {}
    reads = []
    transactions = []
    installed = True
    report = {
        "source_id": workspace, "revision": str(uuid4()), "status": "available",
        "files": [{"reference_id": reference, "status": "unchanged", "sha256": digest}],
    }

    def query(role, statement, *args):
        assert role == "human"
        if "to_regprocedure" in statement:
            return [{"installed": installed}]
        if "pg_advisory_xact_lock" in statement:
            return []
        if "rm.offer_research_issue" in statement:
            identifier, direction, inputs = args[1:]
            offers[identifier] = {
                "id": identifier, "direction": direction, "inputs": inputs,
                "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
            }
            return []
        assert "rm.read_research_offers" in statement
        identifier = args[1]
        return [offers[identifier]] if identifier in offers else list(offers.values()) if identifier is None else []

    def transaction(role, action, *, read_only=False):
        assert role == "human"
        transactions.append(read_only)
        return action()

    def verified_inputs(reference_ids):
        reads.append(reference_ids)
        return report

    store.query, store.transaction, store.json = query, transaction, lambda value: value
    observer = SimpleNamespace(verified_inputs=verified_inputs, current_snapshot=lambda: report)
    server.source_observer = observer
    document = {
        "direction": {"title": "Synthetic direction", "question": "Which input changed?", "deliverable": "A result.",
                      "acceptance_criteria": "Cite the fixture.", "required_capabilities": ["file.read"]},
        "inputs": [{"reference_id": reference, "sha256": digest}],
    }
    headers = {"Idempotency-Key": offer}
    for path, body, options, status, code in (
        (endpoint, document, {}, 400, "research_issue.invalid"),
        (endpoint, document, {"headers": {"Idempotency-Key": offer.upper()}}, 400, "research_issue.invalid"),
        (endpoint, {**document, "observations": report}, {"headers": headers}, 400, "research_issue.invalid"),
        (endpoint, document, {"headers": headers, "session": False}, 401, "request.unauthenticated"),
        (endpoint, document, {"headers": headers, "origin": False}, 403, "request.forbidden"),
        (template.format(workspace_id=uuid4()), document, {"headers": headers}, 404, "research_issue.not_found"),
    ):
        response, data = request(server, "POST", path, body=body, **options)
        assert (response.status, json.loads(data)["error"]["code"]) == (status, code)
    assert not reads and not offers

    response, raw = request(server, "POST", endpoint, body=document, headers=headers)
    assert response.status == 201
    saved = json.loads(raw)
    assert saved["issue"]["id"] == offer
    assert saved["issue"]["inputs"] == [{"source_id": workspace, **document["inputs"][0]}]
    report["files"][0].update(status="changed", sha256="b" * 64)
    response, replay = request(server, "POST", endpoint, body=document, headers=headers)
    assert response.status == 201 and json.loads(replay) == saved
    response, raw = request(server, "POST", endpoint, body={**document, "inputs": []}, headers=headers)
    assert response.status == 409 and json.loads(raw)["error"]["code"] == "idempotency.conflict"
    assert reads == [[reference]]

    response, raw = request(server, "GET", endpoint)
    assert response.status == 200
    projected = json.loads(raw)
    assert projected == {"items": [{**saved["issue"], "input_status": "needs_recheck"}], "next_cursor": None}
    observer.current_snapshot = lambda: None
    response, raw = request(server, "GET", endpoint)
    assert response.status == 200 and json.loads(raw)["items"][0]["input_status"] == "source_unavailable"
    response, raw = request(server, "GET", endpoint + "?page=2")
    assert response.status == 400 and json.loads(raw)["error"]["code"] == "research_issue.invalid_query"
    response, raw = request(server, "GET", template.format(workspace_id=uuid4()))
    assert response.status == 404 and json.loads(raw)["error"]["code"] == "research_issue.not_found"
    assert transactions.count(True) == 3
    transactions.clear()

    detail_path = endpoint + "/" + offer
    observer.current_snapshot = lambda: report
    response, raw = request(server, "GET", detail_path)
    detail = json.loads(raw)
    assert response.status == 200 and response.getheader("Cache-Control") == "no-store"
    assert detail == {"issue": projected["items"][0]}
    for url, options, status, code in (
        (detail_path, {"session": False}, 401, "request.unauthenticated"),
        (detail_path + "?page=1", {}, 400, "research_issue.invalid_query"),
        (endpoint + "/invalid", {}, 404, "research_issue.not_found"),
        (endpoint + "/" + str(uuid4()), {}, 404, "research_issue.not_found"),
        (template.format(workspace_id=uuid4()) + "/" + offer, {}, 404, "research_issue.not_found"),
    ):
        response, raw = request(server, "GET", url, **options)
        assert (response.status, json.loads(raw)["error"]["code"]) == (status, code)
    installed = False
    response, raw = request(server, "GET", detail_path)
    assert response.status == 503 and json.loads(raw)["error"]["code"] == "research_issue.storage_unavailable"
    assert transactions and all(transactions)
    assert len(offers) == 1 and reads == [[reference]]

    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    operation = "#/paths/~1api~1v1~1workspaces~1{workspace_id}~1research-issues"
    for pointer, value in (
        ("/post/requestBody", document),
        ("/post/responses/201", saved),
        ("/get/responses/200", projected),
    ):
        schema = {**openapi, "$ref": operation + pointer + "/content/application~1json/schema"}
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(value)
    detail_schema = {**openapi, "$ref": "#/components/schemas/ResearchOfferDetail"}
    Draft202012Validator(detail_schema, format_checker=FormatChecker()).validate(detail)
    log = capsys.readouterr().err
    assert any(json.loads(line)["route"] == template + "/{offer_id}" for line in log.splitlines())
    assert "Synthetic" not in log and all(token not in log for token in (workspace, offer, reference, digest))


def test_versioned_claim_graph_matches_legacy_and_checks_scope(agent_work_polling, monkeypatch, capsys):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    claim, lemma = uuid4(), str(uuid4())
    goal, checked = f"goal:{claim}", f"local-lemma:{lemma}"
    graph = {
        "claim": {"id": str(claim), "title": "Synthetic claim", "status": "open", "domain": "lean-core",
                  "statement": "Synthetic statement.", "statement_id": None},
        "focus_id": goal,
        "nodes": [{"id": goal, "kind": "goal", "status": "open"},
                  {"id": checked, "kind": "local_lemma", "status": "verified"}],
        "edges": [{"source": checked, "target": goal, "kind": "actual"}],
        "blockers": [],
        "ledger": {
            "lemmas": [{"lemma_id": lemma, "proposition": "True", "verification_attempt_id": None,
                        "recorded_at": None, "used_by": []}],
            "tried_routes": [], "counts": {"lemmas": 1, "tried_routes": 0},
        },
    }
    reads = []

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def snapshot(given_store, identifier):
        assert given_store is store
        reads.append(identifier)
        if identifier != claim:
            raise workbench_server.proof_graph.ClaimGraphNotFound("Internal detail about a missing claim.")
        return graph

    store.transaction = transaction
    monkeypatch.setattr(workbench_server.workbench_premises, "graph", snapshot)
    template = "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/graph"
    path = template.format(workspace_id=store.workspace_id, claim_id=claim)
    response, payload = request(server, "GET", path)
    assert response.status == 200
    identifier = response.getheader("X-Request-Id")
    assert UUID(identifier) and response.getheader("Cache-Control") == "no-store"
    entry = json.loads(capsys.readouterr().err)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": template, "status": 200, "request_id": identifier}
    legacy, previous = request(server, "GET", f"/api/graph?claim={claim}")
    assert legacy.status == 200 and json.loads(previous) == json.loads(payload) == graph
    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    schema = openapi["paths"][template]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(graph)

    for target, kwargs, status, code in (
        (path, {"session": False}, 401, "request.unauthenticated"),
        (path, {"headers": {"Origin": "https://example.org"}}, 403, "request.forbidden"),
        (path + "?view=untrusted", {}, 400, "claim_graph.invalid_query"),
        (template.format(workspace_id=uuid4(), claim_id=claim), {}, 404, "claim_graph.not_found"),
        (template.format(workspace_id=store.workspace_id, claim_id=claim.hex), {}, 404, "claim_graph.not_found"),
    ):
        response, payload = request(server, "GET", target, **kwargs)
        assert response.status == status
        error = json.loads(payload)["error"]
        assert error["code"] == code and error["request_id"] == response.getheader("X-Request-Id")
    assert reads == [claim, claim]

    absent = uuid4()
    response, payload = request(server, "GET", template.format(workspace_id=store.workspace_id, claim_id=absent))
    assert response.status == 404
    assert json.loads(payload)["error"]["code"] == "claim_graph.not_found"
    assert b"Internal detail" not in payload
    assert reads == [claim, claim, absent]
    assert "Synthetic" not in capsys.readouterr().err


def test_versioned_claim_activity_matches_legacy_and_checks_scope(agent_work_polling, monkeypatch, capsys):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    claim = uuid4()
    goal = f"goal:{claim}"
    template = "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/activity"
    path = template.format(workspace_id=store.workspace_id, claim_id=claim)
    expected = {
        "claim_id": str(claim),
        "activity": [{
            "id": f"worker:{uuid4()}", "kind": "worker", "state": "running",
            "text": "Synthetic proof is running.", "at": None, "node_id": goal, "fallback_node_id": goal,
        }],
    }
    reads = []

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def snapshot(given_store, requested_claim):
        assert given_store is store
        reads.append(requested_claim)
        if requested_claim != claim:
            raise workbench_server.workbench_activity.ClaimActivityNotFound("Synthetic missing claim.")
        return expected

    store.transaction = transaction
    monkeypatch.setattr(workbench_server.workbench_activity, "snapshot", snapshot)
    monkeypatch.setattr(workbench_server.workbench_guidance, "activity", lambda *_: {
        "guidance": [], "guidance_channels": [], "guidance_available": False,
        "guidance_reason": "", "guidance_blocker": None,
    })
    monkeypatch.setattr(workbench_server.workbench_proof_drafts, "installed", lambda _: False)
    monkeypatch.setattr(server, "_wake_agent_work", lambda: pytest.fail("Read woke an Agent."))

    response, payload = request(server, "GET", path)
    assert response.status == 200
    identifier = response.getheader("X-Request-Id")
    assert UUID(identifier)
    assert response.getheader("Cache-Control") == "no-store"
    entry = json.loads(capsys.readouterr().err)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": template, "status": 200, "request_id": identifier}
    legacy, legacy_payload = request(server, "GET", f"/api/activity?claim={claim}")
    assert legacy.status == 200
    assert json.loads(payload) == json.loads(legacy_payload)
    openapi = json.loads(files("research_multiplier").joinpath("schemas/workbench.openapi.json").read_text())
    schema = openapi["paths"][template]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(payload))

    for target, kwargs, status, code in (
        (path, {"session": False}, 401, "request.unauthenticated"),
        (path, {"headers": {"Origin": "https://example.org"}}, 403, "request.forbidden"),
        (path + "?cursor=3", {}, 400, "claim_activity.invalid_query"),
        (template.format(workspace_id=uuid4(), claim_id=claim), {}, 404, "claim_activity.not_found"),
        (template.format(workspace_id=store.workspace_id, claim_id="invalid"), {}, 404, "claim_activity.not_found"),
    ):
        response, payload = request(server, "GET", target, **kwargs)
        assert response.status == status
        error = json.loads(payload)["error"]
        assert error["code"] == code and error["request_id"] == response.getheader("X-Request-Id")
    assert reads == [claim, claim]

    absent = uuid4()
    response, payload = request(server, "GET", template.format(workspace_id=store.workspace_id, claim_id=absent))
    assert response.status == 404
    assert json.loads(payload)["error"]["code"] == "claim_activity.not_found"
    assert reads == [claim, claim, absent]
    assert "Synthetic" not in capsys.readouterr().err


@pytest.mark.parametrize(("case", "status", "code"), [
    ("found", 200, None),
    ("missing", 404, "agent_work.not_found"),
    ("older_schema", 409, "agent_work.upgrade_required"),
])
def test_versioned_agent_work_detail_matches_authorized_legacy_read(agent_work_polling, capsys, case, status, code):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    task_id = uuid4()
    date = "2026-01-01T00:00:00Z"
    reads = []
    item = {
        "id": str(task_id), "spec": {
            "mode": "draft", "title": "Fixture title", "agent_name": "Fixture agent", "agent_id": str(uuid4()),
            "instructions": "Fixture instructions", "criteria": "Fixture criteria",
        },
        "state": "queued", "created_at": date, "updated_at": date, "attempt": None, "review": None,
    }

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def query(role, statement, *values):
        assert role == "human"
        reads.append(statement)
        if "rm.read_agent_work_squad_origins(uuid[])" in statement:
            return [{"result": False}]
        if "to_regprocedure" in statement:
            return [{"installed": case != "older_schema"}]
        assert case != "older_schema"
        assert "SELECT rm.read_agent_work(" in statement and values == (task_id,)
        return [{"result": item if case == "found" else None}]

    def unexpected_wake():
        pytest.fail("Reading a task must never wake its worker.")

    store.transaction = transaction
    store.query = query
    server._wake_agent_work = unexpected_wake

    template = "/api/v1/workspaces/{workspace_id}/agent-work/{task_id}"
    path = template.format(workspace_id=store.workspace_id, task_id=task_id)
    response, payload = request(server, "GET", path)
    assert response.status == status
    result = json.loads(payload)
    identifier = response.getheader("X-Request-Id")
    assert UUID(identifier)
    assert response.getheader("Cache-Control") == "no-store"
    record = json.loads(capsys.readouterr().err)
    assert record.pop("duration_ms") >= 0
    assert record == {"route": template, "status": status, "request_id": identifier}
    assert not any("read_agent_work_squad_origins" in statement for statement in reads)
    if case == "found":
        _agent_work_response_schema(template).validate(result)
        legacy, content = request(server, "GET", f"/api/agent-work?task={task_id}")
        assert legacy.status == 200
        assert result == json.loads(content)
        assert result["task"]["instructions"] == item["spec"]["instructions"]
        assert result["task"]["criteria"] == item["spec"]["criteria"]
        assert result["task"]["delivery"] is None
    else:
        assert result["error"]["code"] == code
        assert result["error"]["request_id"] == identifier
        assert "Fixture" not in payload.decode()

    before = reads.copy()
    response, payload = request(server, "GET", template.format(workspace_id=uuid4(), task_id=task_id))
    assert response.status == 404
    assert json.loads(payload)["error"]["code"] == "agent_work.not_found"
    assert reads == before


@pytest.mark.parametrize(("failure", "status", "code"), [
    ("identity", 403, "agent_work.identity_required"),
    ("unavailable", 503, "database.unavailable"),
    ("deliveryUnavailable", 409, "agent_work.delivery_unavailable"),
])
def test_versioned_agent_work_detail_errors_redact_diagnostics(server, monkeypatch, capsys, failure, status, code):
    def unavailable(*args):
        raise workbench_agent_work.AgentWorkError(failure) from RuntimeError("private artifact details")

    monkeypatch.setattr(server, "read", unavailable)
    response, payload = request(server, "GET", f"/api/v1/workspaces/{uuid4()}/agent-work/{uuid4()}")
    assert response.status == status
    error = json.loads(payload)["error"]
    assert error["code"] == code
    assert error["request_id"] == response.getheader("X-Request-Id")
    assert "private artifact details" not in payload.decode()
    assert "private artifact details" not in capsys.readouterr().err


@pytest.mark.parametrize(("failure", "status", "code"), [
    ("agentWork.identity", 403, "agent_work.identity_required"),
    ("agentWork.unavailable", 503, "database.unavailable"),
])
def test_versioned_agent_work_reports_safe_list_errors(server, monkeypatch, capsys, failure, status, code):
    def unavailable(*args):
        raise workbench_agent_work.AgentWorkError(failure.split(".")[1])

    monkeypatch.setattr(server, "read", unavailable)
    path = f"/api/v1/workspaces/{uuid4()}/agent-work"
    response, payload = request(server, "GET", path)
    assert response.status == status
    error = json.loads(payload)["error"]
    assert error["code"] == code
    assert error["request_id"] == response.getheader("X-Request-Id")
    assert failure not in payload.decode() and failure not in capsys.readouterr().err


@pytest.mark.parametrize("path", [
    "/api/graph?claim=not-a-uuid",
    "/api/graph",
    "/api/impact?claim=0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60",
    "/api/inbox?limit=5",
    "/api/team?x=1",
    "/api/doctor?fresh=yes",
    "/api/proof-task?claim=not-a-uuid",
    "/api/claim-code?code=FLOW&code=ABC",
])
def test_invalid_queries_are_rejected_before_reading(server, path):
    response, content = request(server, "GET", path)
    assert response.status == 400
    assert "error" in json.loads(content)


def test_unknown_paths_are_not_found(server):
    response, _ = request(server, "GET", "/secret.txt")
    assert response.status == 404
    response, _ = request(server, "POST", "/api/unknown", body={})
    assert response.status == 404


@pytest.mark.parametrize("body", [
    {"evidence_id": "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60", "action": "maybe", "actor": "A", "reason": "r"},
    {"evidence_id": "not-a-uuid", "action": "approve", "actor": "A", "reason": "r"},
    {"evidence_id": "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60", "action": "approve", "actor": " ", "reason": "r"},
    {"evidence_id": "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60", "action": "approve", "actor": "A", "reason": "r",
     "extra": True},
])
def test_review_decisions_are_validated(server, body):
    response, _ = request(server, "POST", "/api/review", body=body)
    assert response.status == 400


def test_versioned_review_requires_local_session_and_idempotency_key(server, monkeypatch):
    path = "/api/v1/workspaces/d42ca2f7-9288-47af-b7e5-1150e6df5304/evidence/0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60/reviews"
    review = {"decision": "approve", "reason": "Review complete."}

    def unexpected_write(*args):
        pytest.fail("A malformed or unauthorized request must not write.")

    monkeypatch.setattr(server, "write", unexpected_write)
    for status, code, options in (
        (401, "request.unauthenticated", {"session": False}),
        (403, "request.forbidden", {"origin": False}),
        (400, "request.invalid", {}),
    ):
        response, content = request(server, "POST", path, body=review, **options)
        assert response.status == status
        error = json.loads(content)["error"]
        assert error["code"] == code
        assert error["request_id"] == response.getheader("X-Request-Id")


def test_workspace_event_stream_requires_a_session_and_valid_cursor(server):
    path = "/api/v1/workspaces/d42ca2f7-9288-47af-b7e5-1150e6df5304/events"
    response, payload = request(server, "GET", path, session=False)
    assert response.status == 401 and json.loads(payload)["error"]["code"] == "request.unauthenticated"
    for cursor in ("-1", "1e3", "9223372036854775808"):
        response, payload = request(server, "GET", path, headers={"Last-Event-ID": cursor})
        assert response.status == 400 and json.loads(payload)["error"]["code"] == "events.invalid_cursor"


def test_writes_need_json_a_session_and_the_local_origin(server):
    valid = {"evidence_id": "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60", "action": "approve", "actor": "A", "reason": "r"}
    response, _ = request(server, "POST", "/api/review", body=valid, origin=False)
    assert response.status == 403
    response, _ = request(server, "POST", "/api/review", body=valid, session=False)
    assert response.status == 403
    response, _ = request(server, "POST", "/api/review", body=b"{}", headers={"Content-Type": "text/plain"})
    assert response.status == 400


@pytest.mark.parametrize("action", ["start", "stop"])
def test_proof_task_writes_require_a_local_session(server, action):
    path = f"/api/proof-task/{action}"
    response, _ = request(server, "POST", path, body={}, session=False)
    assert response.status == 403
    response, _ = request(server, "POST", path, body={}, origin=False)
    assert response.status == 403


def test_claim_code_routes_require_session_and_exact_payload(server, monkeypatch):
    def refuse_bad_references(operation, document):
        return operation(None, document)

    monkeypatch.setattr(server, "write", refuse_bad_references)
    response, _ = request(server, "GET", "/api/claim-code?code=FLOW-02", session=False)
    assert response.status == 403
    response, _ = request(server, "POST", "/api/claim-code", body={"code": "NOT-A-PREFIX"}, origin=False)
    assert response.status == 403
    response, content = request(server, "POST", "/api/claim-code", body={"code": "NOT-A-PREFIX"})
    assert response.status == 400
    assert json.loads(content) == {"error": "claim_code.invalid"}


@pytest.mark.parametrize("connected_model, signed_width", [(False, 1), (True, 1), (False, 2)])
def test_proof_task_starts_only_the_committed_policy(server, monkeypatch, connected_model, signed_width):
    claim = "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60"
    policy = "b34a1bdf-8c98-497b-b33f-2be548ca9b7f"
    started, reached_policy, release = [], threading.Event(), threading.Event()
    document = {"claim_id": claim, "token": "a" * 64, "model_rounds": 0, "reason": "Reviewed"}
    if connected_model:
        document.update(model_rounds=1, public_model={"id": str(UUID(int=1)), "fingerprint": "b" * 64},
                        confirm_external=True)

    def write(action, supplied):
        assert action.__name__ == "start" and supplied == document
        started.append("committed")
        return {"policy_id": policy, "route_parallelism": signed_width}

    def advance(stage, limit, identifiers, parallel, *, lake_watch, public_model_policies):
        started.append((stage, limit, identifiers, parallel, public_model_policies))
        reached_policy.set()
        release.wait(5)
        return {"errors": [], "lean_runs": []}

    monkeypatch.setattr(server, "write", write)
    monkeypatch.setattr("research_multiplier.workbench.server.paths.use_workspace", lambda *_, **__: nullcontext())
    monkeypatch.setattr("research_multiplier.workbench.server.research_progress.advance_cycle", advance)
    try:
        response, content = request(server, "POST", "/api/proof-task/start", body=document)
        assert response.status == 200
        assert json.loads(content) == {"policy_id": policy}
        assert reached_policy.wait(5)
        assert started == ["committed", ("combined", 1, [policy], signed_width, connected_model)]
        response, content = request(server, "POST", "/api/proof-task/start", body=document)
        assert response.status == 409
        assert json.loads(content) == {"error": "proof_task.busy"}
    finally:
        release.set()


def test_malformed_guidance_is_rejected(server):
    response, _ = request(server, "POST", "/api/guidance", body={"text": "hello"})
    assert response.status == 400


@pytest.mark.parametrize("path", [
    "/api/project-intake", "/api/project-intake/confirm", "/api/theorems", "/api/theorems/confirm",
])
def test_project_entry_writes_require_the_local_session_and_a_json_object(server, path):
    response, _ = request(server, "POST", path, body={}, origin=False)
    assert response.status == 403
    response, _ = request(server, "POST", path, body={}, session=False)
    assert response.status == 403
    response, _ = request(server, "POST", path, body=[])
    assert response.status == 400


def test_parallel_intake_is_refused_before_starting_a_second_model_call(server):
    with server._intake_lock:
        response, content = request(server, "POST", "/api/project-intake", body={})
    assert response.status == 409
    assert json.loads(content) == {"error": "intake.busy"}


def test_local_model_inventory_requires_project_session(server, monkeypatch):
    from research_multiplier.workflows import workbench_intake

    monkeypatch.setattr(workbench_intake, "models", lambda: {"models": ["test-local:4b"]})
    route = "/api/project-intake/models"
    assert request(server, "GET", route, session=False)[0].status == 403
    assert request(server, "GET", route + "?endpoint=invalid")[0].status == 400
    response, content = request(server, "GET", route)
    assert response.status == 200
    assert json.loads(content) == {"models": ["test-local:4b"]}


def test_built_interface_is_served(server):
    built = [path for path in server.assets if path.startswith("/assets/")]
    assert built, "the built interface ships its script and styles"
    response, content = request(server, "GET", "/", session=False)
    assert response.status == 200
    assert b'<div id="root"></div>' in content
    assert "script-src 'self'" in response.getheader("Content-Security-Policy")
    assert b"<script>" not in content, "inline scripts would be blocked by the content security policy"
    for path in built:
        response, _ = request(server, "GET", path, session=False)
        assert response.status == 200
        assert response.getheader("Content-Type").startswith(("text/javascript", "text/css", "image/", "font/"))


def test_unknown_interface_files_are_not_found(server):
    response, _ = request(server, "GET", "/assets/missing.js", session=False)
    assert response.status == 404
    response, _ = request(server, "GET", "/assets/../server.py", session=False)
    assert response.status in {400, 404}


def test_missing_interface_assets_fail_closed(tmp_path, monkeypatch):
    empty_app = tmp_path / "empty-app"
    empty_app.mkdir()
    monkeypatch.setenv("RM_WORKBENCH_APP_DIR", str(empty_app))
    with pytest.raises(workbench_server._MissingAssets, match="workbench interface is missing"):
        WorkbenchServer(tmp_path, port=0)


def test_local_lemma_plan_requires_trusted_write_and_bounds_request(server, monkeypatch):
    calls = []

    def verify(document):
        calls.append(document)
        return {"verified": 1}

    monkeypatch.setattr(server, "verify_lemma_plan", verify)
    path = "/api/lemma-plans"
    document = {"plan": {"format_version": 1, "nodes": []}}
    assert request(server, "POST", path, body=document, session=False)[0].status == 403
    assert request(server, "POST", path, body=document, origin=False)[0].status == 403
    assert request(server, "POST", path, body=document, headers={"Origin": "http://elsewhere.test"})[0].status == 403
    assert request(server, "POST", path, body=document, headers={"Host": "elsewhere.test"})[0].status == 403
    assert request(server, "POST", path, body={"plan": "x" * 64_000})[0].status == 400
    assert not calls

    response, content = request(server, "POST", path, body=document)
    assert response.status == 200 and json.loads(content) == {"verified": 1}
    assert calls == [document]


def test_proof_draft_routes_require_session_origin_and_exact_target(server, monkeypatch):
    def unexpected(*_):
        pytest.fail("An invalid or cross-origin draft request must not access the project.")

    monkeypatch.setattr(server, "read", unexpected)
    monkeypatch.setattr(server, "write", unexpected)
    claim = "13f1a082-cd6b-436c-a601-61cef26eb943"
    route = "/api/proof-drafts"
    target = f"{route}?claim_id={claim}&node_id=goal:{claim}"
    fields = {"claim_id": claim, "node_id": f"goal:{claim}", "expected_revision": None}
    assert request(server, "GET", target, session=False)[0].status == 403
    assert request(server, "GET", target + "&node_id=wrong")[0].status == 400
    assert request(server, "POST", route, body={**fields, "text": "draft"}, origin=False)[0].status == 403
    assert request(server, "POST", route, body={**fields, "text": "draft"}, session=False)[0].status == 403
    assert request(server, "POST", route, body={**fields, "text": "draft", "audience": "codex"})[0].status == 400
    assert request(server, "POST", route + "/discard", body=fields)[0].status == 400


def test_goal_related_search_stays_on_the_authenticated_read_path(server, monkeypatch):
    from research_multiplier.workflows import workbench_goal_review

    reads = []

    def read(action, document):
        assert action is workbench_goal_review.related
        reads.append(document)
        return {"matches": []}

    def write(*_):
        pytest.fail("Searching a goal's local context must use a read transaction.")

    monkeypatch.setattr(server, "read", read)
    monkeypatch.setattr(server, "write", write)
    route = "/api/goal-review/related"
    body = {"goal_id": "13f1a082-cd6b-436c-a601-61cef26eb943", "query": "A synthetic local search"}
    assert request(server, "POST", route, body=body, session=False)[0].status == 403
    assert request(server, "POST", route, body=body, origin=False)[0].status == 403
    assert request(server, "POST", route, body=body, headers={"Origin": "https://foreign.test"})[0].status == 403
    assert request(server, "GET", route)[0].status == 404
    assert not reads
    response, content = request(server, "POST", route, body=body)
    assert response.status == 200
    assert response.getheader("Cache-Control") == "no-store"
    assert json.loads(content) == {"matches": []}
    assert reads == [body]


def test_intake_review_routes_enforce_session_origin_params_and_error_mapping(server, monkeypatch):
    from uuid import UUID
    from research_multiplier.storage.postgres import DatabaseOperationError
    from research_multiplier.workflows import workbench_intake

    intake_id = "13f1a082-cd6b-436c-a601-61cef26eb943"
    detail_route = f"/api/intake-review?intake={intake_id}"
    confirm_route = "/api/intake-review/confirm"
    reads, writes = [], []

    def read(action, identifier):
        assert action is workbench_intake.review_detail
        reads.append(identifier)
        return {"id": str(identifier), "status": "pending", "items": []}

    def write(action, document):
        assert action is workbench_intake.review_confirm
        writes.append(document)
        return {"id": intake_id, "goal_id": intake_id, "claim_id": None, "confirmed": True}

    monkeypatch.setattr(server, "read", read)
    monkeypatch.setattr(server, "write", write)

    assert request(server, "GET", detail_route, session=False)[0].status == 403
    assert request(server, "GET", "/api/intake-review")[0].status == 400
    assert request(server, "GET", "/api/intake-review?intake=not-a-uuid")[0].status == 400
    assert request(server, "POST", confirm_route, body={}, session=False)[0].status == 403
    assert request(server, "POST", confirm_route, body={}, origin=False)[0].status == 403
    assert request(server, "POST", confirm_route, body={}, headers={"Origin": "https://foreign.test"})[0].status == 403
    assert request(server, "GET", confirm_route)[0].status == 404
    assert not reads and not writes

    response, content = request(server, "GET", detail_route)
    assert response.status == 200
    assert response.getheader("Cache-Control") == "no-store"
    assert json.loads(content) == {"id": intake_id, "status": "pending", "items": []}
    assert reads == [UUID(intake_id)]

    confirm_body = {"id": intake_id, "sha256": "a" * 64, "reason": "Reviewed", "decisions": {}}
    response, content = request(server, "POST", confirm_route, body=confirm_body)
    assert response.status == 200
    assert json.loads(content) == {"id": intake_id, "goal_id": intake_id, "claim_id": None, "confirmed": True}
    assert writes == [confirm_body]

    for code, expected in (
        ("intakeReview.invalid", 400),
        ("intakeReview.identity", 403),
        ("intakeReview.missing", 404),
        ("intakeReview.stale", 409),
        ("intakeReview.unavailable", 503),
    ):
        monkeypatch.setattr(server, "write", lambda *_, error=code: (_ for _ in ()).throw(
            workbench_intake.IntakeReviewError(error)))
        response, content = request(server, "POST", confirm_route, body=confirm_body)
        assert response.status == expected and json.loads(content) == {"error": code}

    monkeypatch.setattr(server, "read", lambda *_: (_ for _ in ()).throw(
        DatabaseOperationError("human", "08006", "connection lost")))
    response, content = request(server, "GET", detail_route)
    assert response.status == 503 and json.loads(content) == {"error": "intakeReview.unavailable"}

    monkeypatch.setattr(server, "write", lambda *_: (_ for _ in ()).throw(
        DatabaseOperationError("human", "08006", "connection lost")))
    response, content = request(server, "POST", confirm_route, body=confirm_body)
    assert response.status == 503 and json.loads(content) == {"error": "intakeReview.unavailable"}



def test_intake_fidelity_is_an_explicit_private_post_with_sanitized_errors(server, monkeypatch):
    from research_multiplier.workflows import intake_fidelity

    route = "/api/intake-review/fidelity"
    document = {"id": str(uuid4()), "sha256": "a" * 64, "item_id": "i1",
                "model": "synthetic:latest", "definition_ids": []}
    calls = []
    scope = []
    outcome = {"kind": "suggestion", "item_id": "i1"}

    @contextmanager
    def workspace(location, *, strict):
        assert location == server.workspace and strict
        scope.append(location)
        try:
            yield
        finally:
            scope.pop()

    def review(read, body):
        assert read == server.read and scope == [server.workspace]
        calls.append(body)
        return outcome

    monkeypatch.setattr(paths, "use_workspace", workspace)
    monkeypatch.setattr(intake_fidelity, "review", review)
    monkeypatch.setattr(server, "write", lambda *_: pytest.fail("Fidelity must not record an approval."))

    assert request(server, "POST", route, body=document, session=False)[0].status == 403
    assert request(server, "POST", route, body=document, origin=False)[0].status == 403
    assert request(server, "POST", route, body=document, headers={"Origin": "https://foreign.test"})[0].status == 403
    assert request(server, "GET", route)[0].status == 404
    assert request(server, "POST", f"{route}?unexpected=1", body=document)[0].status == 404
    assert request(server, "POST", route, body=b" " * (intake_fidelity.MAX_REQUEST_BYTES + 1))[0].status == 400
    with server._intake_lock:
        response, content = request(server, "POST", route, body=document)
        assert response.status == 409 and json.loads(content) == {"error": "intakeFidelity.busy"}
    assert not calls

    response, content = request(server, "POST", route, body=document)
    assert response.status == 200 and json.loads(content) == outcome
    assert response.getheader("Cache-Control") == "no-store"
    assert not scope and calls == [document]

    for error, expected in (
        (intake_fidelity.FidelityError("intakeFidelity.invalid"), (400, "intakeFidelity.invalid")),
        (intake_fidelity.FidelityError("intakeFidelity.identity"), (403, "intakeFidelity.identity")),
        (intake_fidelity.FidelityError("intakeFidelity.stale"), (409, "intakeFidelity.stale")),
        (intake_fidelity.FidelityError("intakeFidelity.model_output"), (502, "intakeFidelity.model_output")),
        (DatabaseOperationError("human", "08006", "Synthetic database detail."),
         (503, "intakeFidelity.unavailable")),
    ):
        def fail(*args):
            raise error

        monkeypatch.setattr(intake_fidelity, "review", fail)
        response, content = request(server, "POST", route, body=document)
        assert (response.status, json.loads(content)["error"]) == expected
        assert not scope


def test_intake_grants_require_the_project_session(server, monkeypatch):
    # #355: listing, granting and withdrawing import permission go through the local session only.
    calls = []
    monkeypatch.setattr(server.public_intake, "grants", lambda store: {"grants": []})
    monkeypatch.setattr(server.public_intake, "grant", lambda store, body: calls.append(("grant", body)) or body)
    monkeypatch.setattr(server.public_intake, "revoke", lambda store, body: calls.append(("revoke", body)) or body)
    monkeypatch.setattr(server, "read", lambda action, *values: action(None, *values))
    route = "/api/project-intake/grants"
    assert request(server, "GET", route, session=False)[0].status == 403
    assert request(server, "GET", route + "?all=1")[0].status == 400
    response, content = request(server, "GET", route)
    assert response.status == 200 and json.loads(content) == {"grants": []}
    for path, action in (("/api/project-intake/grant", "grant"), ("/api/project-intake/revoke", "revoke")):
        assert request(server, "POST", path, body={"connection_id": "x"}, origin=False)[0].status == 403
        assert request(server, "POST", path, body={"connection_id": "x"}, session=False)[0].status == 403
        response, _ = request(server, "POST", path, body={"connection_id": "x"})
        assert response.status == 200
    assert calls == [("grant", {"connection_id": "x"}), ("revoke", {"connection_id": "x"})]
    assert request(server, "POST", "/api/project-intake/public-preview", body={})[0].status == 404


def test_shared_error_registry_preserves_method_and_db_mappings():
    from http import HTTPStatus
    from research_multiplier.models.connections import ConnectionError as ModelConnectionError
    from research_multiplier.storage.postgres import DatabaseOperationError
    from research_multiplier.workbench import errors
    from research_multiplier.workflows import workbench_proof_tasks

    assert errors.resolve_api_error(workbench_proof_tasks.ProofTaskError("proof_task.missing"), method="GET") == (
        HTTPStatus.NOT_FOUND, "proof_task.missing",
    )
    assert errors.resolve_api_error(workbench_proof_tasks.ProofTaskError("proof_task.invalid"), method="POST") == (
        HTTPStatus.BAD_REQUEST, "proof_task.invalid",
    )
    assert errors.resolve_api_error(workbench_proof_tasks.ProofTaskError("proof_task.busy"), method="POST") == (
        HTTPStatus.CONFLICT, "proof_task.busy",
    )
    assert errors.resolve_api_error(ModelConnectionError("unavailable"), method="GET") == (
        HTTPStatus.SERVICE_UNAVAILABLE, "connection.unavailable",
    )
    assert errors.resolve_api_error(ModelConnectionError("unavailable"), method="POST") == (
        HTTPStatus.CONFLICT, "connection.unavailable",
    )
    db_err = DatabaseOperationError("human", "23514", "conflict")
    assert errors.resolve_db_error(db_err, "/api/lemma-plans", method="POST") == (
        HTTPStatus.CONFLICT, "lemmaPlan.stale",
    )
    assert errors.resolve_db_error(db_err, "/api/intake-review?intake=x", method="GET") == (
        HTTPStatus.SERVICE_UNAVAILABLE, "intakeReview.unavailable",
    )
    assert errors.resolve_post_unexpected_error("/api/intake-review/confirm") == (
        HTTPStatus.INTERNAL_SERVER_ERROR, "intakeReview.unavailable",
    )


def test_model_budget_route_validates_amount_identity_and_unlimited(server, monkeypatch):
    recorded = []

    class FakeStore:
        def local_user(self):
            return {"id": str(uuid4()), "display_name": "Fixture researcher"}

        def query(self, role, sql, *params):
            if "set_project_model_limit" in sql:
                recorded.append((role, params))
                return [{"monthly_microusd": params[0], "actor_ref": params[1], "reason": params[2]}]
            if "project_model_limits" in sql:
                cap = recorded[-1][1][0] if recorded else None
                return [{"monthly_microusd": cap}] if recorded else []
            if "project_model_months" in sql:
                return [{"period": "2026-12-01", "reserved_microusd": 0}]
            return []

    monkeypatch.setattr(server, "write", lambda action, *values: action(FakeStore(), *values))
    route = "/api/model-budget"
    assert request(server, "POST", route, body={"limit_usd": "20"}, session=False)[0].status == 403
    assert request(server, "POST", route, body={"limit_usd": "20"}, origin=False)[0].status == 403
    assert request(server, "POST", route, body={"limit_usd": "-5"})[0].status == 400
    assert request(server, "POST", route, body={"limit_usd": "abc"})[0].status == 400
    assert request(server, "POST", route, body={"unlimited": True, "limit_usd": "10"})[0].status == 400

    response, content = request(server, "POST", route, body={"limit_usd": "25.5", "reason": "Monthly research cap"})
    assert response.status == 200
    payload = json.loads(content)
    assert payload["policy"]["limit_usd"] == "25.500000"
    assert payload["policy"]["monthly_usd"] == "25.500000"
    assert recorded[-1] == ("human", (25_500_000, "Fixture researcher", "Monthly research cap"))

    response, content = request(server, "POST", route, body={"unlimited": True})
    assert response.status == 200
    payload = json.loads(content)
    assert payload["policy"]["limit_usd"] is None
    assert recorded[-1][1][0] is None


def _bind_fake_workspace(tmp_path, monkeypatch, *, dsn="postgresql://human.test/db"):
    workspace = paths.initialize_workspace(tmp_path / "bound-project")
    workspace_id = paths.ensure_workspace_id(workspace)
    database_id = uuid4()
    paths.bind_database(workspace, database_id)
    monkeypatch.setenv("RM_HUMAN_DSN", dsn)
    return workspace, workspace_id, database_id


class _FakeConn:
    def __init__(self, *, closed=False, broken=False, autocommit=True, status=0):
        self.closed = closed
        self.broken = broken
        self.autocommit = autocommit
        self.info = SimpleNamespace(transaction_status=status)


def _fake_store_factory(created, *, fail_before_entry=None, fail_after_entry=None):
    class FakePooledStore:
        def __init__(self):
            workspace = paths.active_workspace()
            self.strict = paths.strict_workspace()
            self.workspace_id = paths.workspace_id(workspace)
            self.database = paths.database_id(workspace)
            self.connections = {}
            self.verified_roles = set()
            self.closed = False
            self.modes = []
            self.id = len(created) + 1
            created.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            self.closed = True
            for conn in self.connections.values():
                conn.closed = True

        def transaction(self, role, action, *, read_only=False):
            assert role == "human"
            if role not in self.connections:
                self.connections[role] = _FakeConn()
                self.verified_roles.add(role)
            self.modes.append(read_only)
            if fail_before_entry is not None and fail_before_entry(self):
                self.connections[role].broken = True
                raise DatabaseOperationError("human", "57P01", "terminated", retryable=True)
            result = action()
            if fail_after_entry is not None and fail_after_entry(self):
                self.connections[role].broken = True
                raise DatabaseOperationError("human", "08006", "dropped", retryable=True)
            return result

    return FakePooledStore


def test_store_pool_reuses_bounded_connections_and_closes_on_shutdown(tmp_path, monkeypatch):
    workspace, _wid, _did = _bind_fake_workspace(tmp_path, monkeypatch)
    created = []
    monkeypatch.setattr(workbench_server, "Store", _fake_store_factory(created))

    with WorkbenchServer(workspace, port=0, pool_size=3) as instance:
        first = instance.read(lambda store: store.id)
        second = instance.write(lambda store: store.id)
        third = instance.read(lambda store: store.id)
        assert first == second == third == 1
        assert len(created) == 1
        assert created[0].modes == [True, False, True]
        assert not created[0].closed

        # Concurrent burst exceeding pool_size stays bounded to <= 3 stores.
        barrier = threading.Barrier(3)
        def concurrent_read(store):
            try:
                barrier.wait(timeout=1.0)
            except threading.BrokenBarrierError:
                pass
            return store.id

        with ThreadPoolExecutor(max_workers=9) as pool:
            ids = list(pool.map(lambda _: instance.read(concurrent_read), range(12)))
        assert len(created) <= 3
        assert set(ids) <= {store.id for store in created}

        # open_store() stays dedicated/unpooled for SSE LISTEN.
        before_open = len(created)
        with instance.open_store() as dedicated:
            assert dedicated.id == before_open + 1
            assert not dedicated.closed
        assert dedicated.closed
        # Pooled read still reuses an existing pooled store, not the dedicated one.
        assert instance.read(lambda store: store.id) <= before_open

    assert all(store.closed for store in created)


def test_store_pool_discards_on_error_dirty_state_role_leak_and_binding_change(tmp_path, monkeypatch):
    workspace, _wid, _did = _bind_fake_workspace(tmp_path, monkeypatch)
    created = []
    monkeypatch.setattr(workbench_server, "Store", _fake_store_factory(created))

    with WorkbenchServer(workspace, port=0, pool_size=2) as instance:
        # Exception discards and closes the store.
        with pytest.raises(ValueError, match="boom"):
            instance.write(lambda _store: (_ for _ in ()).throw(ValueError("boom")))
        assert len(created) == 1 and created[0].closed

        # Next call opens a fresh clean store.
        clean_id = instance.read(lambda store: store.id)
        assert clean_id == 2 and not created[1].closed

        # Opening a non-human role disqualifies the store from re-pooling.
        def touch_scheduler(store):
            store.connections["scheduler"] = _FakeConn()
            return store.id

        assert instance.read(touch_scheduler) == 2
        assert created[1].closed

        # Non-IDLE transaction status disqualifies the store from re-pooling.
        def leave_in_tx(store):
            store.connections["human"].info.transaction_status = 2
            return store.id

        assert instance.read(leave_in_tx) == 3
        assert created[2].closed

        # Healthy store pooled, then RM_HUMAN_DSN changes -> evicted and replaced.
        assert instance.read(lambda store: store.id) == 4
        assert not created[3].closed
        monkeypatch.setenv("RM_HUMAN_DSN", "postgresql://other-human.test/db")
        assert instance.read(lambda store: store.id) == 5
        assert created[3].closed

    assert all(store.closed for store in created)


def test_store_pool_reconnects_broken_idle_and_never_replays_entered_writes(tmp_path, monkeypatch):
    workspace, _wid, _did = _bind_fake_workspace(tmp_path, monkeypatch)
    created = []
    calls = {"before": 0, "after": 0}

    def fail_once_before(store):
        # Fail on the second transaction of store #1 (simulating broken idle connection).
        if store.id == 1 and len(store.modes) == 2:
            calls["before"] += 1
            return True
        return False

    monkeypatch.setattr(workbench_server, "Store", _fake_store_factory(created, fail_before_entry=fail_once_before))
    with WorkbenchServer(workspace, port=0, pool_size=2) as instance:
        assert instance.read(lambda store: store.id) == 1
        # Broken idle store is discarded and retried once on a fresh store for write (pre-entry) and read.
        write_runs = []
        assert instance.write(lambda store: write_runs.append(store.id) or store.id) == 2
        assert write_runs == [2]
        assert created[0].closed and calls["before"] == 1

    # A write that already entered action MUST NOT be retried on retryable error.
    created_after = []
    monkeypatch.setattr(
        workbench_server,
        "Store",
        _fake_store_factory(created_after, fail_after_entry=lambda store: store.id == 1 and len(store.modes) == 2),
    )
    with WorkbenchServer(workspace, port=0, pool_size=2) as instance:
        assert instance.read(lambda store: store.id) == 1
        write_attempts = []
        with pytest.raises(DatabaseOperationError) as exc_info:
            instance.write(lambda store: write_attempts.append(store.id) or store.id)
        assert exc_info.value.retryable is True
        assert write_attempts == [1]
        assert created_after[0].closed


def test_store_pool_evicts_expired_idle_and_wakes_waiters_on_close(tmp_path, monkeypatch):
    workspace, _wid, _did = _bind_fake_workspace(tmp_path, monkeypatch)
    created = []
    monkeypatch.setattr(workbench_server, "Store", _fake_store_factory(created))
    now = [100.0]

    with WorkbenchServer(workspace, port=0, pool_size=1, pool_idle_seconds=5.0) as instance:
        instance._store_pool._clock = lambda: now[0]
        assert instance.read(lambda store: store.id) == 1
        now[0] = 104.0
        assert instance.read(lambda store: store.id) == 1
        now[0] = 110.5
        assert instance.read(lambda store: store.id) == 2
        assert created[0].closed

        # Verify pool busy timeout wakes cleanly when another checkout holds the only slot.
        instance._store_pool._clock = workbench_server.time.monotonic
        instance._store_pool._acquire_timeout = 0.05
        entered = threading.Event()
        release = threading.Event()

        def hold(_store):
            entered.set()
            release.wait(timeout=2.0)
            return "held"

        holder = threading.Thread(target=instance.read, args=(hold,), daemon=True)
        holder.start()
        assert entered.wait(timeout=1.0)
        with pytest.raises(DatabaseOperationError) as busy:
            instance.read(lambda _store: "second")
        assert busy.value.state == "53300" and busy.value.retryable is True
        release.set()
        holder.join(timeout=2.0)

        # Closing the server immediately wakes any thread waiting for a pool slot.
        instance._store_pool._acquire_timeout = 5.0
        entered2 = threading.Event()
        release2 = threading.Event()
        waiter_error = []

        def hold_until_close(_store):
            entered2.set()
            release2.wait(timeout=2.0)
            return "done"

        def wait_for_slot():
            try:
                instance.read(lambda _store: "waiter")
            except DatabaseOperationError as exc:
                waiter_error.append(exc)

        holder2 = threading.Thread(target=instance.read, args=(hold_until_close,), daemon=True)
        holder2.start()
        assert entered2.wait(timeout=1.0)
        waiter = threading.Thread(target=wait_for_slot, daemon=True)
        waiter.start()
        # Give waiter a moment to enter _condition.wait, then close the server.
        workbench_server.time.sleep(0.05)
        instance.server_close()
        waiter.join(timeout=1.0)
        assert not waiter.is_alive()
        assert len(waiter_error) == 1 and waiter_error[0].state == "57P01"
        release2.set()
        holder2.join(timeout=2.0)

    assert all(store.closed for store in created)


def test_versioned_work_results_pagination_isolation_and_logging(agent_work_polling, monkeypatch, capsys):
    from research_multiplier.workflows import workbench_results

    server, store = agent_work_polling
    store.workspace_id = uuid4()
    other_workspace = uuid4()
    first_task, second_task = str(uuid4()), str(uuid4())
    secret_title = "CONFIDENTIAL_RESULT_TITLE"
    items = [
        {"task_id": first_task, "title": secret_title, "delivered_at": "2026-12-23T01:00:00+00:00"},
        {"task_id": second_task, "title": "Second result", "delivered_at": "2026-12-23T00:00:00+00:00"},
    ]
    cursor_token = "cursor-page-2"

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def list_results(given_store, limit=None, cursor=None):
        assert given_store is store
        resolved_limit = 50 if limit is None else limit
        if cursor is None:
            page_items = items[:resolved_limit]
            has_more = len(items) > resolved_limit
            return {
                "available": True,
                "items": page_items,
                "counts": {"unplaced": 2, "supporting": 0},
                "page": {
                    "limit": resolved_limit,
                    "has_more": has_more,
                    "next_cursor": cursor_token if has_more else None,
                },
            }
        if cursor == cursor_token:
            return {
                "available": True,
                "items": items[1:],
                "counts": {"unplaced": 2, "supporting": 0},
                "page": {"limit": resolved_limit, "has_more": False, "next_cursor": None},
            }
        raise workbench_results.ResultsError("results.invalid_cursor")

    def result_detail(given_store, task_id):
        assert given_store is store
        if str(task_id) == first_task:
            return {"available": True, "item": items[0], "original_available": True}
        if str(task_id) == second_task:
            raise workbench_server.workbench_agent_work.AgentWorkError("deliveryUnavailable")
        return None

    store.transaction = transaction
    monkeypatch.setattr(workbench_results, "list_results", list_results)
    monkeypatch.setattr(workbench_results, "result_detail", result_detail)

    list_route = "/api/v1/workspaces/{workspace_id}/work-results"
    detail_route = "/api/v1/workspaces/{workspace_id}/work-results/{task_id}"
    base = list_route.format(workspace_id=store.workspace_id)

    response, payload = request(server, "GET", f"{base}?limit=1")
    assert response.status == 200
    req_id = response.getheader("X-Request-Id")
    assert UUID(req_id) and response.getheader("Cache-Control") == "no-store"
    page1 = json.loads(payload)
    assert page1["items"] == [items[0]]
    assert page1["page"] == {"limit": 1, "has_more": True, "next_cursor": cursor_token}
    err_log = capsys.readouterr().err
    assert secret_title not in err_log
    entry = json.loads(err_log)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": list_route, "status": 200, "request_id": req_id}

    # Reconnect continuation using the opaque cursor.
    response2, payload2 = request(server, "GET", f"{base}?limit=1&cursor={cursor_token}")
    assert response2.status == 200
    page2 = json.loads(payload2)
    assert page2["items"] == [items[1]]
    assert page2["page"] == {"limit": 1, "has_more": False, "next_cursor": None}

    # Invalid pagination parameters and bad cursor return structured 400 errors.
    for bad_query, code in [
        ("?limit=0", "work_results.invalid_limit"),
        ("?limit=101", "work_results.invalid_limit"),
        ("?extra=1", "work_results.invalid_limit"),
        ("?cursor=wrong-cursor", "work_results.invalid_cursor"),
    ]:
        bad_resp, bad_body = request(server, "GET", base + bad_query)
        assert bad_resp.status == 400
        assert UUID(bad_resp.getheader("X-Request-Id"))
        assert json.loads(bad_body)["error"]["code"] == code

    # Wrong workspace and unauthenticated checks.
    wrong_resp, wrong_body = request(server, "GET", list_route.format(workspace_id=other_workspace))
    assert wrong_resp.status == 404
    assert json.loads(wrong_body)["error"]["code"] == "work_results.not_found"
    unauth_resp, unauth_body = request(server, "GET", base, session=False)
    assert unauth_resp.status == 401
    assert json.loads(unauth_body)["error"]["code"] == "request.unauthenticated"

    # Detail route matches private detail, maps missing -> 404 and unavailable delivery -> 409.
    detail_resp, detail_body = request(server, "GET", f"{base}/{first_task}")
    assert detail_resp.status == 200
    assert json.loads(detail_body) == {"available": True, "item": items[0], "original_available": True}
    private_resp, private_body = request(server, "GET", f"/api/work-results/detail?task={first_task}")
    assert private_resp.status == 200 and json.loads(private_body) == json.loads(detail_body)

    missing_resp, missing_body = request(server, "GET", f"{base}/{uuid4()}")
    assert missing_resp.status == 404
    assert json.loads(missing_body)["error"]["code"] == "work_results.not_found"

    conflict_resp, conflict_body = request(server, "GET", f"{base}/{second_task}")
    assert conflict_resp.status == 409
    assert json.loads(conflict_body)["error"]["code"] == "work_results.delivery_unavailable"

    detail_entry = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert detail_entry["route"] == detail_route and detail_entry["status"] == 409

    # Older database schema returns available=false cleanly.
    monkeypatch.setattr(
        workbench_results,
        "list_results",
        lambda _store, limit=None, cursor=None: {
            "available": False,
            "items": [],
            "counts": {"unplaced": 0, "supporting": 0},
            "page": {"limit": limit or 50, "has_more": False, "next_cursor": None},
        },
    )
    old_resp, old_body = request(server, "GET", base)
    assert old_resp.status == 200 and json.loads(old_body)["available"] is False


def test_versioned_squad_runs_read_contract_and_isolation(agent_work_polling, monkeypatch, capsys):
    server, store = agent_work_polling
    store.workspace_id = uuid4()
    other_workspace = uuid4()
    run_id = str(uuid4())
    run_payload = {"id": run_id, "state": "completed", "stage": "report", "outcome": "accepted"}

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def list_runs(given_store, offer=None):
        assert given_store is store and offer is None
        return {"available": True, "runs": [run_payload]}

    def read_run(given_store, identifier):
        assert given_store is store
        if str(identifier) == run_id:
            return {"run": run_payload}
        raise workbench_server.workbench_agent_work.AgentWorkError("missing")

    store.transaction = transaction
    monkeypatch.setattr(workbench_server.workbench_squad_runs, "list_runs", list_runs)
    monkeypatch.setattr(workbench_server.workbench_squad_runs, "read_run", read_run)

    list_route = "/api/v1/workspaces/{workspace_id}/squad-runs"
    base = list_route.format(workspace_id=store.workspace_id)

    resp, body = request(server, "GET", base)
    assert resp.status == 200
    assert UUID(resp.getheader("X-Request-Id"))
    assert json.loads(body) == {"available": True, "items": [run_payload], "next_cursor": None}

    detail_resp, detail_body = request(server, "GET", f"{base}/{run_id}")
    assert detail_resp.status == 200
    assert json.loads(detail_body) == {"run": run_payload}

    query_resp, query_body = request(server, "GET", f"{base}?offer={uuid4()}")
    assert query_resp.status == 400
    assert json.loads(query_body)["error"]["code"] == "squad_runs.invalid_query"

    wrong_resp, wrong_body = request(server, "GET", list_route.format(workspace_id=other_workspace))
    assert wrong_resp.status == 404
    assert json.loads(wrong_body)["error"]["code"] == "squad_runs.not_found"

    missing_resp, missing_body = request(server, "GET", f"{base}/{uuid4()}")
    assert missing_resp.status == 404
    assert json.loads(missing_body)["error"]["code"] == "squad_runs.not_found"

    # Older database schema returns available=false with empty list.
    monkeypatch.setattr(
        workbench_server.workbench_squad_runs,
        "list_runs",
        lambda _store, offer=None: {"available": False, "runs": []},
    )
    old_resp, old_body = request(server, "GET", base)
    assert old_resp.status == 200
    assert json.loads(old_body) == {"available": False, "items": [], "next_cursor": None}
    assert capsys.readouterr().err.strip()


def test_versioned_evidence_pagination_isolation_and_logging(agent_work_polling, monkeypatch, capsys):
    from research_multiplier.workflows import workbench_results

    server, store = agent_work_polling
    store.workspace_id = uuid4()
    other_workspace = uuid4()
    first_id, second_id = str(uuid4()), str(uuid4())
    secret_statement = "CONFIDENTIAL_PROOF_STATEMENT"
    items = [
        {"evidence_id": first_id, "statement": secret_statement, "issued_at": "2026-12-23T01:00:00+00:00"},
        {"evidence_id": second_id, "statement": "Second receipt", "issued_at": "2026-12-23T00:00:00+00:00"},
    ]
    cursor_token = "ev-cursor-page-2"

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    def list_evidence(given_store, limit=None, cursor=None):
        assert given_store is store
        resolved_limit = 50 if limit is None else limit
        if cursor is None:
            page_items = items[:resolved_limit]
            has_more = len(items) > resolved_limit
            return {
                "available": True,
                "items": page_items,
                "counts": {"attached": 1, "historical": 0, "unplaced": 1},
                "page": {
                    "limit": resolved_limit,
                    "has_more": has_more,
                    "next_cursor": cursor_token if has_more else None,
                },
            }
        if cursor == cursor_token:
            return {
                "available": True,
                "items": items[1:],
                "counts": {"attached": 1, "historical": 0, "unplaced": 1},
                "page": {"limit": resolved_limit, "has_more": False, "next_cursor": None},
            }
        raise workbench_results.ResultsError("results.invalid_cursor")

    def evidence_detail(given_store, evidence_id):
        assert given_store is store
        if str(evidence_id) == first_id:
            return {
                "available": True,
                "receipt": items[0],
                "frozen_scope": {"claim_id": first_id},
                "check": {"status": "verified"},
                "source_fidelity": {"status": "not_recorded"},
                "literature": None,
            }
        return None

    store.transaction = transaction
    monkeypatch.setattr(workbench_results, "list_evidence", list_evidence)
    monkeypatch.setattr(workbench_results, "evidence_detail", evidence_detail)

    list_route = "/api/v1/workspaces/{workspace_id}/evidence"
    detail_route = "/api/v1/workspaces/{workspace_id}/evidence/{evidence_id}"
    base = list_route.format(workspace_id=store.workspace_id)

    response, payload = request(server, "GET", f"{base}?limit=1")
    assert response.status == 200
    req_id = response.getheader("X-Request-Id")
    assert UUID(req_id) and response.getheader("Cache-Control") == "no-store"
    page1 = json.loads(payload)
    assert page1["items"] == [items[0]]
    assert page1["page"] == {"limit": 1, "has_more": True, "next_cursor": cursor_token}
    err_log = capsys.readouterr().err
    assert secret_statement not in err_log
    entry = json.loads(err_log)
    assert entry.pop("duration_ms") >= 0
    assert entry == {"route": list_route, "status": 200, "request_id": req_id}

    # Reconnect continuation using opaque cursor.
    response2, payload2 = request(server, "GET", f"{base}?limit=1&cursor={cursor_token}")
    assert response2.status == 200
    page2 = json.loads(payload2)
    assert page2["items"] == [items[1]]
    assert page2["page"] == {"limit": 1, "has_more": False, "next_cursor": None}

    for bad_query, code in [
        ("?limit=0", "evidence.invalid_limit"),
        ("?limit=101", "evidence.invalid_limit"),
        ("?extra=1", "evidence.invalid_limit"),
        ("?cursor=wrong-cursor", "evidence.invalid_cursor"),
    ]:
        bad_resp, bad_body = request(server, "GET", base + bad_query)
        assert bad_resp.status == 400
        assert UUID(bad_resp.getheader("X-Request-Id"))
        assert json.loads(bad_body)["error"]["code"] == code

    wrong_resp, wrong_body = request(server, "GET", list_route.format(workspace_id=other_workspace))
    assert wrong_resp.status == 404
    assert json.loads(wrong_body)["error"]["code"] == "evidence.not_found"
    unauth_resp, unauth_body = request(server, "GET", base, session=False)
    assert unauth_resp.status == 401
    assert json.loads(unauth_body)["error"]["code"] == "request.unauthenticated"

    detail_resp, detail_body = request(server, "GET", f"{base}/{first_id}")
    assert detail_resp.status == 200
    private_resp, private_body = request(server, "GET", f"/api/work-results/evidence/detail?evidence={first_id}")
    assert private_resp.status == 200 and json.loads(private_body) == json.loads(detail_body)

    missing_resp, missing_body = request(server, "GET", f"{base}/{uuid4()}")
    assert missing_resp.status == 404
    assert json.loads(missing_body)["error"]["code"] == "evidence.not_found"
    detail_entry = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert detail_entry["route"] == detail_route and detail_entry["status"] == 404

    monkeypatch.setattr(
        workbench_results,
        "list_evidence",
        lambda _store, limit=None, cursor=None: {
            "available": False,
            "items": [],
            "counts": {"attached": 0, "historical": 0, "unplaced": 0},
            "page": {"limit": limit or 50, "has_more": False, "next_cursor": None},
        },
    )
    old_resp, old_body = request(server, "GET", base)
    assert old_resp.status == 200 and json.loads(old_body)["available"] is False


def test_versioned_section_reads_parity_isolation_and_logging(agent_work_polling, monkeypatch, capsys):
    from research_multiplier.workflows import workbench_sections

    server, store = agent_work_polling
    store.workspace_id = uuid4()
    other_workspace = uuid4()
    secret = "CONFIDENTIAL_SECTION_PAYLOAD"
    payloads = {
        "inbox": ("inbox", {"items": [{"question": secret}]}),
        "library": ("library", {"items": [], "note": secret}),
        "progress": ("progress", {"policies": [], "note": secret}),
        "team": ("team", {"jobs": [], "note": secret}),
        "decision-records": ("decision_records", {"records": [], "note": secret}),
    }

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    store.transaction = transaction
    for resource, (fn_name, body) in payloads.items():
        monkeypatch.setattr(workbench_sections, fn_name, lambda _store, _body=body: _body)
        capsys.readouterr()
        route = f"/api/v1/workspaces/{{workspace_id}}/{resource}"
        url = route.format(workspace_id=store.workspace_id)
        prefix = resource.replace("-", "_")

        v1_resp, v1_raw = request(server, "GET", url)
        legacy_resp, legacy_raw = request(server, "GET", f"/api/{resource}")
        assert v1_resp.status == 200 and legacy_resp.status == 200
        assert json.loads(v1_raw) == json.loads(legacy_raw) == body
        req_id = v1_resp.getheader("X-Request-Id")
        assert UUID(req_id) and v1_resp.getheader("Cache-Control") == "no-store"

        stderr = capsys.readouterr().err
        assert secret not in stderr
        entry = json.loads(stderr.strip().splitlines()[0])
        assert entry.pop("duration_ms") >= 0
        assert entry == {"route": route, "status": 200, "request_id": req_id}

        bad_resp, bad_raw = request(server, "GET", f"{url}?extra=1")
        assert bad_resp.status == 400
        assert json.loads(bad_raw)["error"]["code"] == f"{prefix}.invalid_query"

        wrong_resp, wrong_raw = request(server, "GET", route.format(workspace_id=other_workspace))
        assert wrong_resp.status == 404
        assert json.loads(wrong_raw)["error"]["code"] == f"{prefix}.not_found"

        unauth_resp, unauth_raw = request(server, "GET", url, session=False)
        assert unauth_resp.status == 401
        assert json.loads(unauth_raw)["error"]["code"] == "request.unauthenticated"


def test_project_canvas_dispatch_overview(agent_work_polling, monkeypatch):
    from research_multiplier.workflows import research_dispatch

    server, store = agent_work_polling
    store.workspace_id = uuid4()

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        return action()

    store.transaction = transaction

    # Uninstalled schema returns available=False cleanly without failing the map.
    monkeypatch.setattr(research_dispatch, "installed", lambda _store, role="human": False)
    resp, raw = request(server, "GET", "/api/project-canvas/dispatch")
    assert resp.status == 200
    assert json.loads(raw) == {"available": False, "runs": []}

    run_id = str(uuid4())
    claim_id = str(uuid4())
    sample = {
        "run": {"id": run_id, "claim_id": claim_id, "status": "active", "created_at": "2026-12-26T00:00:00+00:00"},
        "routes": [
            {"route_key": "r1", "title": "Direct route", "status": "refuted", "status_reason": "counterexample", "refutation_receipt_id": "rcpt-refute-1", "refutation_target": "goal"},
            {"route_key": "r2", "title": "Lemma route", "status": "active", "status_reason": None, "refutation_receipt_id": None, "refutation_target": None},
        ],
        "tasks": [
            {"id": "t1", "route_key": "r2", "goal_summary": "Key lemma", "status": "verified", "attempts": [{"generation": 1, "outcome": "recoverable_runtime_failure"}, {"generation": 2, "outcome": "delivery_ready_for_verification"}]},
            {"id": "t2", "route_key": "r2", "goal_summary": "Step A", "status": "ready", "attempts": []},
            {"id": "t3", "route_key": "r2", "goal_summary": "Step B", "status": "ready", "attempts": []},
        ],
        "shared_results": [{"id": "s1", "summary": "Key lemma", "receipt_id": "rcpt-lemma-1", "retracted": False}],
        "events": [
            {"seq": 1, "event_type": "route.refuted", "route_key": "r1", "receipt_id": "rcpt-refute-1", "reason": "counterexample"},
            {"seq": 2, "event_type": "task.verified", "route_key": "r2", "task_id": "t1", "receipt_id": "rcpt-lemma-1"},
            {"seq": 3, "event_type": "task.unlocked", "route_key": "r2", "task_id": "t2"},
            {"seq": 4, "event_type": "task.unlocked", "route_key": "r2", "task_id": "t3"},
        ],
        "tried_routes_ledger": {"tried_routes": [], "reusable_results": [], "counts": {"tried_routes": 1, "reusable_results": 1}},
        "replayed": {"open_blockers": [], "open_blocker_count": 0, "resolved_blocker_count": 0, "verified_task_ids": ["t1"], "unlocked_counts": {"t2": 1, "t3": 1}, "refuted_routes": {"r1": {"route_key": "r1", "receipt_id": "rcpt-refute-1", "reason": "counterexample"}}, "needs_recheck_task_ids": [], "unknown_outcome_task_ids": [], "event_count": 4},
    }
    monkeypatch.setattr(research_dispatch, "installed", lambda _store, role="human": True)
    monkeypatch.setattr(research_dispatch, "list_runs", lambda _store, role="human": [{"id": run_id, "created_at": "2026-12-26T00:00:00+00:00"}])
    monkeypatch.setattr(research_dispatch, "project_map_snapshot", lambda _store, _rid, role="human": sample)

    resp2, raw2 = request(server, "GET", "/api/project-canvas/dispatch")
    assert resp2.status == 200
    body = json.loads(raw2)
    assert body["available"] is True and len(body["runs"]) == 1
    assert body["runs"][0]["replayed"]["unlocked_counts"] == {"t2": 1, "t3": 1}
    assert body["runs"][0]["replayed"]["refuted_routes"]["r1"]["receipt_id"] == "rcpt-refute-1"
