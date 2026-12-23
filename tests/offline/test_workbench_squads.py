"""Private fixed-role previews use static local metadata and the author's exact Work receipt."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_agents, workbench_research_issues, workbench_squads
from research_multiplier.workflows.workbench_agent_work import AgentWorkError

pytestmark = pytest.mark.offline


@pytest.fixture
def team(tmp_path, monkeypatch):
    settings = tmp_path / "settings"
    monkeypatch.setattr(workbench_squads, "settings_directory", lambda: settings)
    monkeypatch.setattr(workbench_agents, "settings_directory", lambda: settings)
    workspace = paths.initialize_workspace(tmp_path / "project")
    squads = workbench_squads.TeamSquads(workspace)
    profiles = workbench_agents.AgentProfiles(workspace)
    connection = {"id": str(uuid4()), "status": "untested", "fingerprint": "a" * 64}
    registry = SimpleNamespace(list=lambda: [connection])
    agents = [profiles.save({
        "id": str(uuid4()), "revision": 0, "name": name, "description": "", "instructions": "private instructions",
        "starters": [], "avatar": "book", "connection_id": connection["id"],
    }, registry) for name in ("Executor", "Reviewer")]
    document = {"id": str(uuid4()), "revision": 0, "name": "Methods team",
                "template_id": "execute-and-review", "template_version": 1,
                "executor_id": agents[0]["id"], "reviewer_id": agents[1]["id"]}
    return SimpleNamespace(squads=squads, profiles=profiles, agents=agents, connection=connection,
                           registry=registry, document=document, workspace=workspace, settings=settings)


class AuthorStore:
    def __init__(self, workspace):
        self.workspace_id = paths.workspace_id(workspace)
        self.author = {"id": uuid4()}
        self.installed = True
        self.row = {"id": uuid4(), "created_at": datetime.now(timezone.utc),
                    "direction": {"title": "private title", "required_capabilities": ["research.draft"]},
                    "inputs": [{"source_id": str(self.workspace_id), "reference_id": str(uuid4()), "sha256": "c" * 64}]}
        self.queries = []

    def observations(self):
        return {"source_id": str(self.workspace_id), "status": "available", "revision": "test-revision",
                "files": [{**pin, "status": "unchanged"} for pin in self.row["inputs"]]}

    def local_user(self):
        return self.author

    def query(self, role, sql, *values):
        self.queries.append(sql)
        assert role == "human"
        if "to_regprocedure" in sql:
            return [{"installed": self.installed}]
        assert sql == "SELECT * FROM rm.read_research_offers(%s,%s)"
        workspace, offer = values
        assert workspace == self.workspace_id and isinstance(offer, UUID)
        return [self.row] if offer == self.row["id"] else []


def test_concurrent_save_replay_and_restart_are_workspace_bound(team, tmp_path):
    squads, document = team.squads, team.document
    assert squads.snapshot()["squads"] == []
    assert not (team.settings / "team-squads.sqlite3").exists()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = pool.map(lambda _: squads.save(document, team.profiles), range(2))
    assert first == replay == {**document, "revision": 1}

    second = squads.save({**first, "name": "Updated"}, team.profiles)
    assert second["revision"] == 2
    reopened = workbench_squads.TeamSquads(team.workspace)
    assert reopened.snapshot()["squads"] == [second]
    assert reopened.save({**first, "name": "Updated"}, team.profiles) == second
    with pytest.raises(workbench_squads.SquadError, match="team_squads.conflict"):
        reopened.save({**first, "name": "Another change"}, team.profiles)

    other = paths.initialize_workspace(tmp_path / "other")
    other_squads = workbench_squads.TeamSquads(other)
    assert other_squads.snapshot()["squads"] == []
    with pytest.raises(workbench_squads.SquadError, match="executor_missing"):
        other_squads.save(document, workbench_agents.AgentProfiles(other))
    assert team.profiles.list() == team.agents


def test_squad_validates_template_roles_and_bounds(team):
    for changes, error in [
        ({"reviewer_id": team.document["executor_id"]}, "distinct_roles_required"),
        ({"reviewer_id": str(uuid4())}, "reviewer_missing"),
        ({"executor_id": str(uuid4())}, "executor_missing"),
        ({"name": "x" * 81}, "invalid"), ({"name": " "}, "invalid"), ({"name": "\udfff"}, "invalid"),
        ({"template_version": True}, "invalid"), ({"template_version": 1.0}, "invalid"),
        ({"template_version": 2}, "invalid"), ({"template_id": []}, "invalid"),
        ({"revision": False}, "invalid"), ({"workspace_id": str(uuid4())}, "invalid"),
        ({"template_id": "another"}, "invalid"), ({"executor_id": "missing"}, "invalid"),
    ]:
        with pytest.raises(workbench_squads.SquadError, match=error):
            team.squads.save({**team.document, **changes}, team.profiles)
    assert team.squads.snapshot()["squads"] == []


def test_execute_and_review_v1_plan_fingerprint():
    workspace, squad, executor, reviewer, connection, offer = [str(UUID(int=i)) for i in range(1, 7)]
    saved = {"id": squad, "revision": 1, "name": "Methods team", "template_id": "execute-and-review",
             "template_version": 1, "executor_id": executor, "reviewer_id": reviewer}
    profiles = [{"id": identifier, "name": name, "revision": 1, "connection_id": connection}
                for identifier, name in [(executor, "Executor"), (reviewer, "Reviewer")]]
    connections = [{"id": connection, "status": "untested", "fingerprint": "a" * 64}]
    receipt = {"id": offer, "direction": {"required_capabilities": ["research.draft"]}, "inputs": []}
    plan = workbench_squads._resolve(workspace, saved, receipt, profiles, connections)["plan"]
    # Recorded from the shipped v1 resolver using the fixed synthetic metadata above.
    assert plan["id"] == "6f95dedb690c186010b4a40cf0c77af977149d5be18ab393c858894c6f2cb179"


@pytest.mark.parametrize("changes", [
    {"template_id": "another"}, {"template_version": 2}, {"template_version": True}, {"template_version": 1.0},
])
def test_resolution_requires_the_exact_shipped_template(team, monkeypatch, changes):
    squad = team.squads.save(team.document, team.profiles)
    store = AuthorStore(team.workspace)
    monkeypatch.setattr(team.squads, "_selected", lambda *_: {**squad, **changes})
    with pytest.raises(workbench_squads.SquadError) as failure:
        team.squads.preview(store, squad["id"], store.row["id"], team.profiles, team.registry, store.observations)
    assert str(failure.value) == "team_squads.template_unavailable"
    with pytest.raises(workbench_squads.SquadError) as failure:
        team.squads.resolve_offer(store, squad["id"], store.row, team.profiles, team.registry)
    assert str(failure.value) == "team_squads.template_unavailable"


def test_resolved_plan_pins_work_agents_connections_and_bounded_rework(team):
    saved = team.squads.save(team.document, team.profiles)
    store = AuthorStore(team.workspace)

    def preview():
        return workbench_squads.TeamSquads(team.workspace).preview(
            store, UUID(saved["id"]), store.row["id"], team.profiles, team.registry, store.observations,
        )

    initial = preview()
    assert preview() == initial
    assert initial["execution_authorized"] is False
    plan = initial["plan"]
    assert plan["id"] == fingerprint({key: value for key, value in plan.items() if key != "id"})
    assert plan["squad"] == saved
    assert plan["workspace_id"] == str(store.workspace_id)
    assert plan["offer"] == {"id": str(store.row["id"]), "inputs": store.row["inputs"],
                             "fingerprint": fingerprint({key: store.row[key] for key in ("direction", "inputs")})}
    assert "private" not in str(plan)
    templates = team.squads.snapshot()["templates"]
    assert [item["id"] for item in templates] == ["execute-and-review", "literature-research"]
    template = templates[0]
    assert plan["template"] == template
    template["stages"][0]["after"] = "changed"
    assert plan["template"]["stages"][0]["after"] == "approval"
    assert plan["template"] == team.squads.snapshot()["templates"][0]
    assert plan["template"]["max_rework"] == 1
    assert [(stage["id"], stage.get("role")) for stage in plan["template"]["stages"]] == [
        ("execute", "executor"), ("review", "reviewer"), ("rework", "executor"),
        ("review-rework", "reviewer"), ("report", None),
    ]
    for role, agent in zip(("executor", "reviewer"), team.agents):
        assert plan["roles"][role] == {"agent_id": agent["id"], "name": agent["name"], "revision": agent["revision"],
                                      "connection_id": team.connection["id"], "connection_fingerprint": "a" * 64}
    team.profiles.save({**team.agents[0], "instructions": "Changed guidance"}, team.registry)
    edited = preview()["plan"]
    assert edited["roles"]["executor"]["revision"] == 2 and edited["id"] != plan["id"]
    team.connection["fingerprint"] = "b" * 64
    changed = preview()["plan"]
    assert changed["id"] != edited["id"]
    team.connection["status"] = "failed"
    with pytest.raises(workbench_squads.SquadError, match="executor_connection_unavailable"):
        preview()
    assert store.row["direction"] == {"title": "private title", "required_capabilities": ["research.draft"]}


def test_fixed_squad_preview_checks_required_capabilities_on_each_offer(team):
    store = AuthorStore(team.workspace)
    squad = team.squads.save(team.document, team.profiles)
    for agent in team.agents:
        team.profiles.save({**agent, "name": "Shared model", "instructions": "file.read"}, team.registry)

    def preview():
        return team.squads.preview(store, UUID(squad["id"]), store.row["id"], team.profiles, team.registry,
                                   store.observations)

    plan = preview()
    assert plan["execution_authorized"] is False
    assert plan["plan"]["roles"]["executor"]["agent_id"] == squad["executor_id"]
    assert plan["plan"]["roles"]["reviewer"]["agent_id"] == squad["reviewer_id"]
    for capabilities, pins in [
        (["research.draft", "file.read"], store.row["inputs"]),
        (["input-content.read"], []),
    ]:
        store.row["id"] = uuid4()
        store.row["direction"]["required_capabilities"] = capabilities
        store.row["inputs"] = pins
        with pytest.raises(AgentWorkError) as error:
            preview()
        assert error.value.code == "agentWork.capabilityUnavailable"


def test_preview_requires_same_workspace_author_visible_work_and_both_roles(team):
    squad = UUID(team.document["id"])
    store = AuthorStore(team.workspace)
    offer = store.row["id"]

    def preview(store, squad_id, offer_id, profiles, registry):
        return team.squads.preview(store, squad_id, offer_id, profiles, registry, store.observations)

    with pytest.raises(workbench_squads.SquadError, match="not_found"):
        preview(store, squad, offer, team.profiles, team.registry)
    team.squads.save(team.document, team.profiles)
    with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match="not_found"):
        preview(store, squad, uuid4(), team.profiles, team.registry)
    with pytest.raises(workbench_squads.SquadError, match="reviewer_missing"):
        preview(store, squad, offer, SimpleNamespace(list=lambda: team.agents[:1]), team.registry)
    with pytest.raises(workbench_squads.SquadError, match="executor_connection_unavailable"):
        preview(store, squad, offer, team.profiles, SimpleNamespace(list=lambda: []))
    store.author = None
    with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match="identity_required"):
        preview(store, squad, offer, team.profiles, team.registry)
    store.author, store.installed = {"id": uuid4()}, False
    with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match="storage_unavailable"):
        preview(store, squad, offer, team.profiles, team.registry)
    store.workspace_id = uuid4()
    before = len(store.queries)
    with pytest.raises(workbench_squads.SquadError, match="not_found"):
        preview(store, squad, offer, team.profiles, team.registry)
    assert len(store.queries) == before

def test_preview_refuses_changed_missing_and_unobservable_pins_until_restored(team):
    store = AuthorStore(team.workspace)
    squad = team.squads.save(team.document, team.profiles)
    observation = store.observations()
    pin, = store.row["inputs"]
    original_pin = dict(pin)

    def preview():
        return team.squads.preview(store, UUID(squad["id"]), store.row["id"], team.profiles, team.registry,
                                   lambda: observation)

    original = preview()
    for observation, code in [
        ({**store.observations(), "files": [{**pin, "status": "changed", "sha256": "d" * 64}]}, "input_changed"),
        ({**store.observations(), "files": [{**pin, "status": "missing"}]}, "input_changed"),
        ({**store.observations(), "source_id": str(uuid4())}, "input_unavailable"),
        ({**store.observations(), "files": []}, "input_unavailable"),
        (None, "input_unavailable"),
    ]:
        with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match=code):
            preview()
    observation = store.observations()
    assert preview() == original
    assert original["plan"]["offer"]["inputs"] == store.row["inputs"] == [original_pin]
