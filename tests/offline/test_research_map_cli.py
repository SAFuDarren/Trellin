# SPDX-License-Identifier: Apache-2.0
"""Exercise the local canvas commands through the CLI and workspace binding."""

from contextlib import contextmanager
import json
import sys
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.cli import main
from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_project_canvas


pytestmark = pytest.mark.offline
FIRST, SECOND, ARCHIVED = (str(UUID(int=value)) for value in (1, 2, 3))
EMPTY = {"positions": {}, "links": []}


class FixtureDatabaseError(Exception):
    sqlstate = "42883"


class FixtureConnection:
    def __init__(self, project):
        self.project = project
        self.read_only = False

    def execute(self, statement, values=()):
        if "rm.current_workspace_binding()" in statement:
            return SimpleNamespace(fetchone=lambda: self.project.binding)
        if "FROM pg_roles" in statement:
            assert values == ("rm_human",)
            return SimpleNamespace(fetchone=lambda: {
                "inherits_role": self.project.human,
                "privileged": False,
                "memberships": ["rm_human" if self.project.human else "rm_agent"],
            })
        if statement == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY":
            self.read_only = True
            return None
        assert self.read_only and statement.lstrip().startswith("SELECT")
        assert "effective.status NOT IN ('superseded', 'archived')" in statement
        rows = [claim for claim in self.project.claims if claim["status"] not in {"superseded", "archived"}]
        if "claim.id = ANY" in statement:
            return SimpleNamespace(fetchall=lambda: [row for row in rows if row["id"] in values[0]])
        assert "AS uses" in statement
        if not self.project.has_index:
            raise FixtureDatabaseError("Synthetic older schema lacks the dependency index.")
        return SimpleNamespace(fetchall=lambda: rows)

    @contextmanager
    def transaction(self):
        try:
            yield
        finally:
            self.read_only = False

    def close(self):
        pass


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("RM_DATA_ROOT", "RM_ARTIFACT_ROOT", "RM_LEAN_MATHLIB_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(workbench_project_canvas, "settings_directory", lambda: tmp_path / "config")
    projects = {}
    for key in ("first", "second"):
        folder = paths.initialize_workspace(tmp_path / key)
        database_id = uuid4()
        paths.bind_database(folder, database_id)
        projects[key] = SimpleNamespace(
            folder=folder, binding={"database_id": database_id, "workspace_id": paths.workspace_id(folder)},
            claims=[{"id": FIRST, "status": "open", "uses": []}],
            human=True, has_index=True,
        )
    first = projects["first"]
    first.claims += [{"id": SECOND, "status": "open", "uses": [FIRST]},
                     {"id": ARCHIVED, "status": "archived", "uses": []}]
    monkeypatch.setenv("RM_HUMAN_DSN", "first")
    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(
        connect=lambda selected, **options: FixtureConnection(projects[selected]),
        Error=FixtureDatabaseError, OperationalError=FixtureDatabaseError,
    ))
    monkeypatch.setitem(sys.modules, "psycopg.rows", SimpleNamespace(dict_row=object()))
    monkeypatch.setitem(sys.modules, "psycopg.types.json", SimpleNamespace(Jsonb=object()))
    return first, projects["second"]


def _cli(project, *command):
    return main(["--workspace", str(project.folder), "research", "map", *command])


def test_map_cli_shares_layout_with_workbench_and_isolates_workspace(projects, monkeypatch, capsys):
    first, second = projects
    first_canvas = workbench_project_canvas.ProjectCanvas(first.folder)
    second_canvas = workbench_project_canvas.ProjectCanvas(second.folder)
    assert _cli(first, "show") == 0
    assert json.loads(capsys.readouterr().out) == {**EMPTY, "claims": first.claims[:2]}
    first_canvas.apply({"action": "move", "id": SECOND, "x": 1, "y": 2}, lambda _: {SECOND})
    assert _cli(first, "move", FIRST, "120.5", "-80") == 0
    assert _cli(first, "link", SECOND, FIRST) == 0
    capsys.readouterr()
    assert first_canvas.snapshot()["links"] == [{"source": SECOND, "target": FIRST, "directed": True}]
    assert _cli(first, "link", FIRST, SECOND) == 0
    capsys.readouterr()
    saved = {
        "positions": {FIRST: {"x": 120.5, "y": -80}, SECOND: {"x": 1, "y": 2}},
        "links": [{"source": FIRST, "target": SECOND, "directed": True}],
    }
    assert first_canvas.snapshot() == saved
    assert _cli(first, "show") == 0
    assert json.loads(capsys.readouterr().out) == {**saved, "claims": first.claims[:2]}
    assert _cli(second, "show") == 2
    assert "different research database" in capsys.readouterr().err
    monkeypatch.setenv("RM_HUMAN_DSN", "second")
    assert _cli(second, "show") == 0
    assert json.loads(capsys.readouterr().out) == {**EMPTY, "claims": second.claims}
    assert _cli(second, "move", FIRST, "7", "8") == 0
    assert second_canvas.snapshot() == {**EMPTY, "positions": {FIRST: {"x": 7, "y": 8}}}
    assert first_canvas.snapshot() == saved


def test_map_cli_rejects_invalid_operations_and_allows_removing_an_old_link(projects, capsys):
    first, second = projects
    for command in ((), ("link", FIRST), ("move", FIRST, "1")):
        with pytest.raises(SystemExit) as error:
            _cli(first, *command)
        assert error.value.code == 2
    capsys.readouterr()
    for command in (("link", "malformed", FIRST), ("link", FIRST, FIRST), ("move", FIRST, "nan", "1"),
                    ("move", FIRST, "1000001", "1")):
        assert _cli(first, *command) == 2
        assert "project_canvas.invalid" in capsys.readouterr().err
    for command in (("link", FIRST, str(uuid4())), ("move", str(uuid4()), "0", "1"), ("link", FIRST, ARCHIVED)):
        assert _cli(first, *command) == 2
        assert "project_canvas.missing" in capsys.readouterr().err
    canvas = workbench_project_canvas.ProjectCanvas(first.folder)
    assert canvas.snapshot() == EMPTY
    first.human = False
    assert _cli(first, "move", FIRST, "1", "2") == 2
    assert "rm_human capability group" in capsys.readouterr().err
    first.human = True
    first.binding["workspace_id"] = second.binding["workspace_id"]
    assert _cli(first, "link", FIRST, SECOND) == 2
    assert "different research workspace" in capsys.readouterr().err
    first.binding["workspace_id"] = paths.workspace_id(first.folder)
    assert canvas.snapshot() == EMPTY
    assert _cli(first, "link", FIRST, SECOND) == 0
    first.claims[1]["status"] = "archived"
    assert _cli(first, "unlink", SECOND, FIRST) == 0
    assert canvas.snapshot() == EMPTY


def test_map_cli_keeps_local_settings_accessible_on_older_schema(projects, capsys):
    first, _ = projects
    first.has_index = False
    assert _cli(first, "link", FIRST, SECOND) == 0
    capsys.readouterr()
    assert _cli(first, "show") == 0
    assert json.loads(capsys.readouterr().out) == {
        "positions": {},
        "links": [{"source": FIRST, "target": SECOND, "directed": True}],
        "claims": None,
    }


def test_project_canvas_loads_and_migrates_legacy_undirected_links(projects):
    import sqlite3

    first, _ = projects
    workspace_id = str(paths.workspace_id(first.folder))
    third = str(UUID(int=4))
    settings_dir = workbench_project_canvas.settings_directory()
    settings_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_file = settings_dir / "project-canvas.sqlite3"
    db_file.touch(mode=0o600)
    with sqlite3.connect(db_file) as database:
        database.execute("""
            CREATE TABLE canvas_positions (
                workspace_id TEXT NOT NULL, claim_id TEXT NOT NULL,
                x REAL NOT NULL, y REAL NOT NULL, PRIMARY KEY (workspace_id, claim_id)
            )
        """)
        database.execute("""
            CREATE TABLE canvas_links (
                workspace_id TEXT NOT NULL, source TEXT NOT NULL,
                target TEXT NOT NULL CHECK (target > source), PRIMARY KEY (workspace_id, source, target)
            )
        """)
        database.execute("INSERT INTO canvas_links VALUES (?, ?, ?)", (workspace_id, FIRST, SECOND))
    canvas = workbench_project_canvas.ProjectCanvas(first.folder)
    assert canvas.snapshot() == {
        "positions": {},
        "links": [{"source": FIRST, "target": SECOND, "directed": False}],
    }
    updated = canvas.apply({"action": "link", "source": third, "target": SECOND}, lambda ids: set(ids))
    assert updated["links"] == [
        {"source": FIRST, "target": SECOND, "directed": False},
        {"source": third, "target": SECOND, "directed": True},
    ]
    assert canvas.apply({"action": "unlink", "source": SECOND, "target": FIRST}, lambda _: set())["links"] == [
        {"source": third, "target": SECOND, "directed": True},
    ]


def test_map_cli_reset_layout_clears_only_current_workspace_positions(projects, monkeypatch, capsys):
    first, second = projects
    first_canvas = workbench_project_canvas.ProjectCanvas(first.folder)
    second_canvas = workbench_project_canvas.ProjectCanvas(second.folder)
    assert _cli(first, "move", FIRST, "120", "80") == 0
    assert _cli(first, "link", FIRST, SECOND) == 0
    monkeypatch.setenv("RM_HUMAN_DSN", "second")
    assert _cli(second, "move", FIRST, "40", "60") == 0
    monkeypatch.setenv("RM_HUMAN_DSN", "first")
    capsys.readouterr()

    assert _cli(first, "reset-layout") == 0
    reset_output = json.loads(capsys.readouterr().out)
    assert reset_output == {
        "positions": {},
        "links": [{"source": FIRST, "target": SECOND, "directed": True}],
    }
    assert first_canvas.snapshot() == reset_output
    assert second_canvas.snapshot() == {
        "positions": {FIRST: {"x": 40.0, "y": 60.0}},
        "links": [],
    }
    with pytest.raises(workbench_project_canvas.ProjectCanvasError, match="project_canvas.invalid"):
        first_canvas.apply({"action": "reset-layout", "extra": True}, lambda _: set())
