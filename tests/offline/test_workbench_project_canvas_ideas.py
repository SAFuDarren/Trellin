"""Verify typed Project Map links and workspace-scoped research ideas."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_project_canvas as canvas_workflow


pytestmark = pytest.mark.offline


def test_typed_links_persist_and_migrate_legacy_sqlite(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    workspace_id = str(paths.workspace_id(workspace))
    settings = tmp_path / "canvas.sqlite3"
    settings.touch(mode=0o600)
    first, second, third = str(uuid4()), str(uuid4()), str(uuid4())

    # Legacy v2 table without the relation column.
    with sqlite3.connect(settings) as db:
        db.execute("""
            CREATE TABLE canvas_positions (
                workspace_id TEXT NOT NULL, claim_id TEXT NOT NULL,
                x REAL NOT NULL, y REAL NOT NULL, PRIMARY KEY (workspace_id, claim_id)
            )
        """)
        db.execute("""
            CREATE TABLE canvas_links (
                workspace_id TEXT NOT NULL, source TEXT NOT NULL,
                target TEXT NOT NULL CHECK (target <> source),
                directed INTEGER NOT NULL DEFAULT 1 CHECK (directed IN (0, 1)),
                PRIMARY KEY (workspace_id, source, target)
            )
        """)
        db.execute("INSERT INTO canvas_links VALUES (?, ?, ?, 1)", (workspace_id, first, second))

    canvas = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    # Legacy link omits relation to preserve exact compatibility.
    assert canvas.snapshot() == {
        "positions": {},
        "links": [{"source": first, "target": second, "directed": True}],
    }

    # Setting a typed relation migrates the table cleanly and returns the relation.
    updated = canvas.apply(
        {"action": "link", "source": first, "target": third, "directed": True, "relation": "extends"},
        lambda ids: set(ids),
    )
    assert {"source": first, "target": third, "directed": True, "relation": "extends"} in updated["links"]
    assert {"source": first, "target": second, "directed": True} in updated["links"]

    # Invalid relation values are rejected cleanly.
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.invalid"):
        canvas.apply(
            {"action": "link", "source": first, "target": third, "relation": "unknown"},
            lambda ids: set(ids),
        )


def test_workspace_scoped_ideas_crud_validation_and_isolation(tmp_path):
    first_ws = paths.initialize_workspace(tmp_path / "ws-a")
    second_ws = paths.initialize_workspace(tmp_path / "ws-b")
    settings = tmp_path / "canvas.sqlite3"
    first_canvas = canvas_workflow.ProjectCanvas(first_ws, settings_file=settings)
    second_canvas = canvas_workflow.ProjectCanvas(second_ws, settings_file=settings)

    claim_a, claim_b, foreign = str(uuid4()), str(uuid4()), str(uuid4())
    visible = {claim_a, claim_b}

    assert first_canvas.ideas() == {"ideas": []}

    # Reject unknown claim anchors or related claims.
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.missing"):
        first_canvas.apply_idea(
            {"action": "create", "title": "Foreign anchor", "anchor_claim_id": foreign, "relation": "extension"},
            lambda ids: visible.intersection(ids),
        )

    # Create an extension idea anchored to claim_a with potential link to claim_b.
    created_reply = first_canvas.apply_idea(
        {
            "action": "create",
            "title": "Relax stationarity bound",
            "note": "Check if the mixing assumption can be weakened.",
            "relation": "extension",
            "anchor_claim_id": claim_a,
            "related_claim_ids": [claim_b, claim_a],  # duplicate anchor deduplicated out
        },
        lambda ids: visible.intersection(ids),
    )
    idea = created_reply["idea"]
    assert idea["title"] == "Relax stationarity bound"
    assert idea["relation"] == "extension"
    assert idea["anchor_claim_id"] == claim_a
    assert idea["related_claim_ids"] == [claim_b]
    assert second_canvas.ideas() == {"ideas": []}

    # Move the idea card.
    moved = first_canvas.apply_idea(
        {"action": "move", "id": idea["id"], "x": 420, "y": 180},
        lambda ids: visible.intersection(ids),
    )
    assert moved["ideas"][0]["x"] == 420.0 and moved["ideas"][0]["y"] == 180.0

    # Update relation to corollary and update note.
    updated = first_canvas.apply_idea(
        {"action": "update", "id": idea["id"], "relation": "corollary", "note": "Immediate corollary of claim A."},
        lambda ids: visible.intersection(ids),
    )
    assert updated["idea"]["relation"] == "corollary"
    assert updated["idea"]["note"] == "Immediate corollary of claim A."

    # Invalid inputs rejected.
    for bad in (
        {"action": "create", "title": "   "},
        {"action": "create", "title": "Bad relation", "relation": "bogus"},
        {"action": "move", "id": idea["id"], "x": True, "y": 0},
        {"action": "update", "id": idea["id"]},
    ):
        with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.invalid"):
            first_canvas.apply_idea(bad, lambda ids: visible.intersection(ids))

    # Delete removes only from this workspace.
    deleted = first_canvas.apply_idea({"action": "delete", "id": idea["id"]}, lambda ids: visible.intersection(ids))
    assert deleted == {"ideas": []}


def test_ideas_optimistic_revisions_archival_origin_links_and_legacy_migration(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "ws")
    workspace_id = str(paths.workspace_id(workspace))
    settings = tmp_path / "canvas.sqlite3"
    settings.touch(mode=0o600)
    legacy_id = str(uuid4())
    claim_id = str(uuid4())

    # Legacy canvas_ideas table without revision / archived / linked_offer_ids / proof_node_id.
    with sqlite3.connect(settings) as db:
        db.execute("""
            CREATE TABLE canvas_ideas (
                workspace_id TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '', relation TEXT NOT NULL DEFAULT 'note',
                anchor_claim_id TEXT, related_claim_ids TEXT NOT NULL DEFAULT '[]',
                x REAL, y REAL, updated_at TEXT NOT NULL, PRIMARY KEY (workspace_id, id)
            )
        """)
        db.execute(
            "INSERT INTO canvas_ideas VALUES (?, ?, 'Legacy idea', 'notes', 'extension', ?, '[]', NULL, NULL, '2026-01-01T00:00:00Z')",
            (workspace_id, legacy_id, claim_id),
        )

    canvas = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    loaded = canvas.ideas()["ideas"]
    assert len(loaded) == 1
    assert loaded[0]["revision"] == 1
    assert loaded[0]["archived"] is False
    assert loaded[0]["linked_offer_ids"] == []
    assert loaded[0]["proof_node_id"] is None

    store = SimpleNamespace(workspace_id=workspace_id, local_user=lambda: {"id": "author"})
    assert canvas_workflow.idea_visibility(store, canvas) == {"available": True, "visible": True, "hidden_ids": []}
    assert canvas_workflow.apply_idea(store, canvas, {
        "action": "visibility", "id": legacy_id, "visible": False,
    })["hidden_ids"] == [legacy_id]
    assert canvas.ideas()["ideas"] == loaded

    # Update with matching revision increments revision and accepts proof_node_id.
    first_update = canvas.apply_idea(
        {
            "action": "update",
            "id": legacy_id,
            "revision": 1,
            "title": "Revised idea",
            "proof_node_id": f"goal:{claim_id}",
        },
        lambda ids: set(ids),
    )["idea"]
    assert first_update["revision"] == 2
    assert first_update["proof_node_id"] == f"goal:{claim_id}"

    # Stale revision update or archive fails with conflict.
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.conflict"):
        canvas.apply_idea(
            {"action": "update", "id": legacy_id, "revision": 1, "title": "Stale edit"},
            lambda ids: set(ids),
        )
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.conflict"):
        canvas.apply_idea({"action": "archive", "id": legacy_id, "revision": 1}, lambda ids: set(ids))

    # Link two distinct offered Research Issues (deduped idempotently).
    offer_1, offer_2 = str(uuid4()), str(uuid4())
    linked_1 = canvas.apply_idea(
        {"action": "link-offer", "id": legacy_id, "offer_id": offer_1}, lambda ids: set(ids),
    )["idea"]
    linked_dup = canvas.apply_idea(
        {"action": "link-offer", "id": legacy_id, "offer_id": offer_1}, lambda ids: set(ids),
    )["idea"]
    assert linked_dup["revision"] == linked_1["revision"]
    linked_2 = canvas.apply_idea(
        {"action": "link-offer", "id": legacy_id, "offer_id": offer_2}, lambda ids: set(ids),
    )["idea"]
    assert linked_2["linked_offer_ids"] == [offer_1, offer_2]

    # Archiving hides from default list but retains linked origin offers and survives reopen.
    archived = canvas.apply_idea(
        {"action": "archive", "id": legacy_id, "revision": linked_2["revision"]}, lambda ids: set(ids),
    )
    assert archived["ideas"] == []
    assert archived["idea"]["archived"] is True
    assert archived["idea"]["linked_offer_ids"] == [offer_1, offer_2]

    reopened = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    assert reopened.ideas()["ideas"] == []
    assert canvas_workflow.idea_visibility(store, reopened)["hidden_ids"] == []
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.missing"):
        canvas_workflow.apply_idea(store, reopened, {"action": "visibility", "id": legacy_id, "visible": True})
    all_ideas = reopened.ideas(include_archived=True)["ideas"]
    assert len(all_ideas) == 1
    assert all_ideas[0]["archived"] is True
    assert all_ideas[0]["linked_offer_ids"] == [offer_1, offer_2]

    # Unarchiving brings it back with origin links intact.
    restored = reopened.apply_idea(
        {"action": "unarchive", "id": legacy_id, "revision": all_ideas[0]["revision"]}, lambda ids: set(ids),
    )
    assert len(restored["ideas"]) == 1
    assert restored["idea"]["archived"] is False
    assert restored["idea"]["linked_offer_ids"] == [offer_1, offer_2]
    assert canvas_workflow.idea_visibility(store, reopened)["hidden_ids"] == [legacy_id]


def test_idea_visibility_survives_concurrent_writes_and_reopen_without_changing_ideas(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    settings = tmp_path / "canvas.sqlite3"
    store = SimpleNamespace(workspace_id=paths.workspace_id(workspace), local_user=lambda: {"id": "author"})
    canvas = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    defaults = {"available": True, "visible": True, "hidden_ids": []}
    assert canvas_workflow.idea_visibility(store, canvas) == defaults
    assert not settings.exists()
    ids = [canvas_workflow.apply_idea(store, canvas, {"action": "create", "title": title})["idea"]["id"]
           for title in ("First idea", "Second idea")]
    original = canvas.ideas()
    hide = {"action": "visibility", "visible": False}
    changes = [hide, {**hide, "id": ids[0]}, {**hide, "id": ids[1]}, {**hide, "id": ids[0]}]
    barrier = Barrier(len(changes), timeout=5)

    def change(document):
        barrier.wait()
        return canvas_workflow.apply_idea(store, canvas, document)

    with ThreadPoolExecutor(max_workers=len(changes)) as workers:
        list(workers.map(change, changes))
    reopened = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    assert canvas_workflow.idea_visibility(store, reopened) == {
        "available": True, "visible": False, "hidden_ids": sorted(ids),
    }
    with sqlite3.connect(settings) as db:
        rows = db.execute("SELECT * FROM canvas_hidden_ideas").fetchall()
        assert set(rows) == {(str(store.workspace_id), "author", target) for target in ["", *ids]}
    show = {"action": "visibility", "visible": True}
    assert canvas_workflow.apply_idea(store, reopened, show) == {**defaults, "hidden_ids": sorted(ids)}
    assert canvas_workflow.apply_idea(store, reopened, {**show, "id": ids[0]}) == {**defaults, "hidden_ids": ids[1:]}
    assert reopened.ideas() == original
    assert reopened.snapshot() == {"positions": {}, "links": []}


def test_idea_visibility_is_bound_to_the_verified_author_and_project(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "first")
    other_workspace = paths.initialize_workspace(tmp_path / "second")
    settings = tmp_path / "canvas.sqlite3"
    canvas = canvas_workflow.ProjectCanvas(workspace, settings_file=settings)
    other = canvas_workflow.ProjectCanvas(other_workspace, settings_file=settings)
    store = SimpleNamespace(workspace_id=paths.workspace_id(workspace), local_user=lambda: {"id": "first"})
    colleague = SimpleNamespace(workspace_id=store.workspace_id, local_user=lambda: {"id": "second"})
    foreign = SimpleNamespace(workspace_id=paths.workspace_id(other_workspace), local_user=store.local_user)
    idea = canvas_workflow.apply_idea(store, canvas, {"action": "create", "title": "Shared project idea"})["idea"]
    hide = {"action": "visibility", "visible": False}
    hide_one = {**hide, "id": idea["id"]}
    defaults = {"available": True, "visible": True, "hidden_ids": []}
    canvas_workflow.apply_idea(store, canvas, hide)
    canvas_workflow.apply_idea(store, canvas, hide_one)
    assert canvas_workflow.idea_visibility(colleague, canvas) == defaults
    assert canvas_workflow.idea_visibility(foreign, other) == defaults
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.missing"):
        canvas_workflow.apply_idea(foreign, other, hide_one)

    def mismatched_marker():
        raise ValueError("Fixture identity mismatch")

    unbound = SimpleNamespace(workspace_id=store.workspace_id, local_user=lambda: None)
    mismatched = SimpleNamespace(workspace_id=store.workspace_id, local_user=mismatched_marker)
    for invalid in (foreign, unbound, mismatched):
        assert canvas_workflow.idea_visibility(invalid, canvas) == {**defaults, "available": False}
        with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.unavailable"):
            canvas_workflow.apply_idea(invalid, canvas, hide)
    assert canvas.ideas() == {"ideas": [idea]}
    assert canvas_workflow.apply_idea(colleague, canvas, hide_one) == {**defaults, "hidden_ids": [idea["id"]]}
    assert canvas_workflow.apply_idea(store, canvas, {"action": "delete", "id": idea["id"]}) == {"ideas": []}
    assert canvas_workflow.idea_visibility(store, canvas) == {**defaults, "visible": False}
    assert canvas_workflow.idea_visibility(colleague, canvas) == defaults
    with sqlite3.connect(settings) as db:
        assert db.execute("SELECT COUNT(*) FROM canvas_hidden_ideas WHERE target = ?", (idea["id"],)).fetchone() == (0,)
    with pytest.raises(canvas_workflow.ProjectCanvasError, match="project_canvas.missing"):
        canvas_workflow.apply_idea(store, canvas, hide_one)
