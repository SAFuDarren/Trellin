# SPDX-License-Identifier: Apache-2.0
"""Private device display preferences pointing to exact researcher-owned proof drafts."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
import sqlite3
from typing import Literal, overload
from uuid import UUID

from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.storage.postgres import DatabaseOperationError

from . import proof_graph, workbench_proof_drafts


class NotePinError(ValueError):
    """A private workbench error key."""


_FIELDS = {"claim_id", "node_id", "revision"}
_BATCH_SIZE = 64


def _locator(document):
    if not isinstance(document, dict) or document.keys() != _FIELDS:
        raise NotePinError("proof_note_pins.invalid")
    claim, node, revision = (document[key] for key in ("claim_id", "node_id", "revision"))
    if (not isinstance(node, str) or not 1 <= len(node) <= 128 or "\0" in node
            or not isinstance(claim, str) or not isinstance(revision, str)):
        raise NotePinError("proof_note_pins.invalid")
    try:
        node.encode("utf-8")
        return str(UUID(claim)), node, str(UUID(revision))
    except ValueError:
        raise NotePinError("proof_note_pins.invalid") from None


def _scope(store):
    if not store.workspace_id or not workbench_proof_drafts.installed(store):
        return None
    try:
        user = store.local_user()
    except DatabaseOperationError:
        raise
    except ValueError:
        raise NotePinError("proof_note_pins.unavailable") from None
    return (str(store.workspace_id), str(user["id"])) if user else None


@overload
def _preferences(*, write: Literal[True]) -> AbstractContextManager[sqlite3.Connection]: ...


@overload
def _preferences(*, write: bool = False) -> AbstractContextManager[sqlite3.Connection | None]: ...


@contextmanager
def _preferences(*, write: bool = False) -> Iterator[sqlite3.Connection | None]:
    try:
        with private_database(settings_directory() / "proof-note-pins.sqlite3", write=write) as db:
            if write:
                if db is None:
                    raise NotePinError("proof_note_pins.unavailable")
                db.execute("""CREATE TABLE IF NOT EXISTS note_pins (
                    workspace TEXT NOT NULL, author TEXT NOT NULL, claim TEXT NOT NULL, node TEXT NOT NULL,
                    revision TEXT NOT NULL, PRIMARY KEY (workspace, author, claim, node))""")
                db.execute("""CREATE TABLE IF NOT EXISTS note_layers (
                    workspace TEXT NOT NULL, author TEXT NOT NULL, visible INTEGER NOT NULL,
                    PRIMARY KEY (workspace, author))""")
            elif db is not None:
                db.execute("BEGIN")
            yield db
    except (OSError, sqlite3.Error, LibraryError):
        raise NotePinError("proof_note_pins.unavailable") from None


def _entries(store, locators):
    """Resolve graph membership and revision metadata. The list projection never selects draft text."""
    result = []
    for start in range(0, len(locators), _BATCH_SIZE):
        batch = locators[start:start + _BATCH_SIZE]
        visible = proof_graph.visible_claim_ids(store, {key[0] for key in batch})
        graphs = proof_graph.snapshots(store, visible)
        nodes = {claim: {item["id"]: item for item in graph["nodes"]} for claim, graph in graphs.items()}
        allowed = [key for key in batch if key[1] in nodes.get(key[0], {})]
        matches = set()
        if allowed:
            rows = store.query("human", """
                SELECT pin.claim::text AS claim, pin.node FROM unnest(%s::uuid[], %s::text[], %s::uuid[])
                  AS pin(claim, node, revision)
                CROSS JOIN LATERAL rm.read_workbench_proof_draft(%s, pin.claim, pin.node) draft
                WHERE draft.revision = pin.revision
            """, *map(list, zip(*allowed)), store.workspace_id)
            matches = {(item["claim"], item["node"]) for item in rows}
        for claim, node, revision in batch:
            if claim in graphs:
                result.append({
                    "claim_id": claim, "node_id": node, "revision": revision, "claim_title": graphs[claim]["claim"]["title"],
                    "node_title": nodes[claim].get(node, {}).get("title"),
                    "status": "current" if (claim, node) in matches else "stale",
                })
    return result


def _snapshot(store, db, scope):
    visible, pins = None, []
    if has_table(db, "note_layers"):
        visible = db.execute("SELECT visible FROM note_layers WHERE workspace=? AND author=?", scope).fetchone()
    if has_table(db, "note_pins"):
        pins = db.execute("""
            SELECT claim, node, revision FROM note_pins WHERE workspace=? AND author=? ORDER BY claim, node
        """, scope).fetchall()
    return {"available": True, "visible": bool(visible and visible[0]), "pins": _entries(store, pins)}


def snapshot(store):
    scope = _scope(store)
    if scope is None:
        return {"available": False, "visible": False, "pins": []}
    with _preferences() as db:
        return _snapshot(store, db, scope)


def _current(store, locator):
    rows = _entries(store, [locator])
    if not rows:
        raise NotePinError("proof_note_pins.missing")
    if rows[0]["status"] != "current":
        raise NotePinError("proof_note_pins.stale")
    return rows[0]


def note(store, document):
    locator = _locator(document)
    scope = _scope(store)
    if scope is None:
        raise NotePinError("proof_note_pins.unavailable")
    with _preferences() as db:
        if db is None or not has_table(db, "note_pins") or not db.execute("""
            SELECT 1 FROM note_pins WHERE workspace=? AND author=? AND claim=? AND node=? AND revision=?
        """, (*scope, *locator)).fetchone():
            raise NotePinError("proof_note_pins.missing")
        entry = _current(store, locator)
        rows = store.query("human", """
            SELECT text FROM rm.read_workbench_proof_draft(%s,%s,%s) WHERE revision=%s
        """, store.workspace_id, *locator)
        if not rows:
            raise NotePinError("proof_note_pins.stale")
        del entry["status"]
        return {"note": {**entry, "text": rows[0]["text"]}}


def apply(store, document):
    if not isinstance(document, dict):
        raise NotePinError("proof_note_pins.invalid")
    action = document.get("action")
    if action == "visibility" and document.keys() == {"action", "visible"} and type(document["visible"]) is bool:
        locator = None
    elif action in ("pin", "unpin"):
        locator = _locator({key: value for key, value in document.items() if key != "action"})
    else:
        raise NotePinError("proof_note_pins.invalid")

    # Serialize device changes before reading the source revision in this request's read-only PG transaction.
    with _preferences(write=True) as db:
        scope = _scope(store)
        if scope is None:
            raise NotePinError("proof_note_pins.unavailable")
        if action == "visibility":
            db.execute("""INSERT INTO note_layers VALUES (?, ?, ?) ON CONFLICT (workspace, author)
                DO UPDATE SET visible=excluded.visible""", (*scope, document["visible"]))
        elif action == "pin":
            assert locator is not None
            _current(store, locator)
            db.execute("""INSERT INTO note_pins VALUES (?, ?, ?, ?, ?) ON CONFLICT (workspace, author, claim, node)
                DO UPDATE SET revision=excluded.revision""", (*scope, *locator))
        else:
            assert locator is not None
            claim, node, revision = locator
            if claim not in proof_graph.visible_claim_ids(store, [claim]):
                raise NotePinError("proof_note_pins.missing")
            prior = db.execute("""
                SELECT revision FROM note_pins WHERE workspace=? AND author=? AND claim=? AND node=?
            """, (*scope, claim, node)).fetchone()
            if not prior:
                raise NotePinError("proof_note_pins.missing")
            if prior[0] != revision:
                raise NotePinError("proof_note_pins.stale")
            db.execute("DELETE FROM note_pins WHERE workspace=? AND author=? AND claim=? AND node=? AND revision=?",
                       (*scope, *locator))
        return _snapshot(store, db, scope)
