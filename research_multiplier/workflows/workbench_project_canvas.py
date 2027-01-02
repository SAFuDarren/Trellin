"""Keep canvas positions, typed research links, and lightweight ideas outside the proof record."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Literal, TypeGuard, overload
from uuid import uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError, uuid_text
from research_multiplier.storage.postgres import DatabaseOperationError

from . import proof_graph


MAX_REQUEST_BYTES = 1_024
MAX_IDEA_REQUEST_BYTES = 8_192
MAX_IDEAS_PER_WORKSPACE = 200
MAX_IDEA_TITLE_CHARS = 160
MAX_IDEA_NOTE_CHARS = 2_000
MAX_IDEA_RELATED_CLAIMS = 8
MAX_IDEA_LINKED_OFFERS = 32
MAX_IDEA_PROOF_NODE_CHARS = 160
_MAX_COORDINATE = 1_000_000
LINK_RELATIONS = ("related", "depends_on", "extends", "corollary", "potential_link")
IDEA_RELATIONS = ("extension", "corollary", "potential_link", "note")
_POSITION_TABLE = """
    CREATE TABLE IF NOT EXISTS canvas_positions (
        workspace_id TEXT NOT NULL,
        claim_id TEXT NOT NULL,
        x REAL NOT NULL,
        y REAL NOT NULL,
        PRIMARY KEY (workspace_id, claim_id)
    )
"""
_LINK_TABLE = """
    CREATE TABLE IF NOT EXISTS canvas_links (
        workspace_id TEXT NOT NULL,
        source TEXT NOT NULL,
        target TEXT NOT NULL CHECK (target <> source),
        directed INTEGER NOT NULL DEFAULT 1 CHECK (directed IN (0, 1)),
        relation TEXT,
        PRIMARY KEY (workspace_id, source, target)
    )
"""
_IDEA_TABLE = """
    CREATE TABLE IF NOT EXISTS canvas_ideas (
        workspace_id TEXT NOT NULL,
        id TEXT NOT NULL,
        title TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        relation TEXT NOT NULL DEFAULT 'note',
        anchor_claim_id TEXT,
        related_claim_ids TEXT NOT NULL DEFAULT '[]',
        x REAL,
        y REAL,
        updated_at TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1,
        archived INTEGER NOT NULL DEFAULT 0,
        linked_offer_ids TEXT NOT NULL DEFAULT '[]',
        proof_node_id TEXT,
        PRIMARY KEY (workspace_id, id)
    )
"""
_IDEA_EXTRA_COLUMNS = (
    ("revision", "INTEGER NOT NULL DEFAULT 1"),
    ("archived", "INTEGER NOT NULL DEFAULT 0"),
    ("linked_offer_ids", "TEXT NOT NULL DEFAULT '[]'"),
    ("proof_node_id", "TEXT"),
)
# Only hidden targets need a row. An empty target denotes the layer and can never be an idea UUID.
_IDEA_LAYER = ""
_HIDDEN_IDEAS_TABLE = """
    CREATE TABLE IF NOT EXISTS canvas_hidden_ideas (
        workspace_id TEXT NOT NULL,
        author_id TEXT NOT NULL,
        target TEXT NOT NULL,
        PRIMARY KEY (workspace_id, author_id, target)
    )
"""


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _valid_coord(value: Any) -> TypeGuard[int | float]:
    return type(value) in (int, float) and -_MAX_COORDINATE <= value <= _MAX_COORDINATE


class ProjectCanvasError(ValueError):
    pass


def _has_column(database, table, column):
    if database is None or not has_table(database, table):
        return False
    return any(row[1] == column for row in database.execute(f"PRAGMA table_info({table})"))


def _ensure_schema(database):
    database.execute(_POSITION_TABLE)
    if not has_table(database, "canvas_links"):
        database.execute(_LINK_TABLE)
    elif not _has_column(database, "canvas_links", "directed"):
        # Preserve legacy undirected display links while allowing directed source -> target edges.
        database.execute("DROP TABLE IF EXISTS canvas_links_v2")
        database.execute("""
            CREATE TABLE canvas_links_v2 (
                workspace_id TEXT NOT NULL,
                source TEXT NOT NULL,
                target TEXT NOT NULL CHECK (target <> source),
                directed INTEGER NOT NULL DEFAULT 1 CHECK (directed IN (0, 1)),
                relation TEXT,
                PRIMARY KEY (workspace_id, source, target)
            )
        """)
        database.execute("""
            INSERT INTO canvas_links_v2 (workspace_id, source, target, directed, relation)
            SELECT workspace_id, source, target, 0, NULL FROM canvas_links
        """)
        database.execute("DROP TABLE canvas_links")
        database.execute("ALTER TABLE canvas_links_v2 RENAME TO canvas_links")
    elif not _has_column(database, "canvas_links", "relation"):
        database.execute("ALTER TABLE canvas_links ADD COLUMN relation TEXT")
    database.execute(_IDEA_TABLE)
    for column, definition in _IDEA_EXTRA_COLUMNS:
        if not _has_column(database, "canvas_ideas", column):
            database.execute(f"ALTER TABLE canvas_ideas ADD COLUMN {column} {definition}")
    database.execute(_HIDDEN_IDEAS_TABLE)


def _operation(document) -> tuple[str, tuple[str, ...], tuple[Any, ...]]:
    try:
        if not isinstance(document, dict):
            raise ValueError
        action = document.get("action")
        if action == "reset-layout" and document.keys() == {"action"}:
            return action, (), ()
        if action == "move" and document.keys() == {"action", "id", "x", "y"}:
            identifier, x, y = uuid_text(document["id"]), document["x"], document["y"]
            if _valid_coord(x) and _valid_coord(y):
                return action, (identifier,), (x, y)
        if action in ("link", "unlink") and {"action", "source", "target"} <= document.keys() <= {
            "action", "source", "target", "directed", "relation",
        }:
            directed = document.get("directed", True)
            if type(directed) is not bool:
                raise ValueError
            relation = document.get("relation")
            if relation is not None and (action != "link" or relation not in LINK_RELATIONS):
                raise ValueError
            source, target = uuid_text(document["source"]), uuid_text(document["target"])
            if source != target:
                if action == "link" and not directed:
                    source, target = sorted((source, target))
                return action, (source, target), (int(directed), relation) if action == "link" else ()
    except ValueError:
        pass
    raise ProjectCanvasError("project_canvas.invalid")


def _read(database, workspace):
    if not has_table(database, "canvas_positions"):
        return {"positions": {}, "links": []}
    positions = database.execute("""
        SELECT claim_id, x, y FROM canvas_positions WHERE workspace_id = ? ORDER BY claim_id
    """, (workspace,))
    if _has_column(database, "canvas_links", "relation"):
        links = database.execute("""
            SELECT source, target, directed, relation FROM canvas_links WHERE workspace_id = ? ORDER BY source, target
        """, (workspace,))
        link_rows = [
            {"source": source, "target": target, "directed": bool(directed),
             **({"relation": relation} if relation is not None else {})}
            for source, target, directed, relation in links
        ]
    elif _has_column(database, "canvas_links", "directed"):
        links = database.execute("""
            SELECT source, target, directed FROM canvas_links WHERE workspace_id = ? ORDER BY source, target
        """, (workspace,))
        link_rows = [{"source": source, "target": target, "directed": bool(directed)}
                     for source, target, directed in links]
    elif has_table(database, "canvas_links"):
        links = database.execute("""
            SELECT source, target FROM canvas_links WHERE workspace_id = ? ORDER BY source, target
        """, (workspace,))
        link_rows = [{"source": source, "target": target, "directed": False} for source, target in links]
    else:
        link_rows = []
    return {
        "positions": {identifier: {"x": x, "y": y} for identifier, x, y in positions},
        "links": link_rows,
    }


def _parse_string_list(raw):
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else []
        if not isinstance(parsed, list):
            return []
        return [item for item in parsed if isinstance(item, str)]
    except ValueError:
        return []


def _idea_row(row):
    (
        identifier, title, note, relation, anchor, related_raw, x, y, updated_at,
        revision, archived, linked_offers_raw, proof_node_id,
    ) = row
    return {
        "id": identifier,
        "title": title,
        "note": note,
        "relation": relation if relation in IDEA_RELATIONS else "note",
        "anchor_claim_id": anchor,
        "related_claim_ids": _parse_string_list(related_raw),
        "x": x,
        "y": y,
        "updated_at": updated_at,
        "revision": int(revision) if revision is not None else 1,
        "archived": bool(archived),
        "linked_offer_ids": _parse_string_list(linked_offers_raw),
        "proof_node_id": proof_node_id,
    }


def _idea_select_columns(database):
    has_rev = _has_column(database, "canvas_ideas", "revision")
    has_arch = _has_column(database, "canvas_ideas", "archived")
    has_offers = _has_column(database, "canvas_ideas", "linked_offer_ids")
    has_node = _has_column(database, "canvas_ideas", "proof_node_id")
    return (
        "id, title, note, relation, anchor_claim_id, related_claim_ids, x, y, updated_at, "
        + ("revision" if has_rev else "1 AS revision") + ", "
        + ("archived" if has_arch else "0 AS archived") + ", "
        + ("linked_offer_ids" if has_offers else "'[]' AS linked_offer_ids") + ", "
        + ("proof_node_id" if has_node else "NULL AS proof_node_id")
    ), has_arch


def _read_ideas(database, workspace, *, include_archived=False):
    if not has_table(database, "canvas_ideas"):
        return []
    columns, has_arch = _idea_select_columns(database)
    where = "workspace_id = ?" if (include_archived or not has_arch) else "workspace_id = ? AND archived = 0"
    rows = database.execute(f"""
        SELECT {columns}
        FROM canvas_ideas
        WHERE {where}
        ORDER BY updated_at DESC, id ASC
    """, (workspace,))
    return [_idea_row(row) for row in rows]


def _visibility_target(document):
    if (not isinstance(document, dict) or document.get("action") != "visibility"
            or document.keys() not in ({"action", "visible"}, {"action", "id", "visible"})
            or type(document["visible"]) is not bool):
        raise ProjectCanvasError("project_canvas.invalid")
    try:
        return uuid_text(document["id"]) if "id" in document else _IDEA_LAYER
    except ValueError:
        raise ProjectCanvasError("project_canvas.invalid") from None


def _validate_revision(document):
    if "revision" not in document:
        return None
    rev = document["revision"]
    if type(rev) is not int or rev < 1:
        raise ProjectCanvasError("project_canvas.invalid")
    return rev


def _validate_idea_fields(document, *, require_title):
    fields = {}
    if "title" in document:
        raw_title = document["title"]
        if not isinstance(raw_title, str):
            raise ProjectCanvasError("project_canvas.invalid")
        title = raw_title.strip()
        if not title or len(title) > MAX_IDEA_TITLE_CHARS or "\0" in title:
            raise ProjectCanvasError("project_canvas.invalid")
        fields["title"] = title
    elif require_title:
        raise ProjectCanvasError("project_canvas.invalid")

    if "note" in document:
        raw_note = document["note"]
        if not isinstance(raw_note, str) or len(raw_note) > MAX_IDEA_NOTE_CHARS or "\0" in raw_note:
            raise ProjectCanvasError("project_canvas.invalid")
        fields["note"] = raw_note

    if "relation" in document:
        relation = document["relation"]
        if relation not in IDEA_RELATIONS:
            raise ProjectCanvasError("project_canvas.invalid")
        fields["relation"] = relation

    if "anchor_claim_id" in document:
        anchor = document["anchor_claim_id"]
        if anchor is None or anchor == "":
            fields["anchor_claim_id"] = None
        else:
            try:
                fields["anchor_claim_id"] = uuid_text(anchor)
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None

    if "proof_node_id" in document:
        node = document["proof_node_id"]
        if node is None or node == "":
            fields["proof_node_id"] = None
        elif isinstance(node, str) and 1 <= len(node.strip()) <= MAX_IDEA_PROOF_NODE_CHARS and node.isprintable():
            fields["proof_node_id"] = node.strip()
        else:
            raise ProjectCanvasError("project_canvas.invalid")

    if "related_claim_ids" in document:
        raw_related = document["related_claim_ids"]
        if not isinstance(raw_related, list) or len(raw_related) > MAX_IDEA_RELATED_CLAIMS:
            raise ProjectCanvasError("project_canvas.invalid")
        normalized = []
        seen = set()
        for entry in raw_related:
            try:
                claim_id = uuid_text(entry)
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            if claim_id not in seen:
                seen.add(claim_id)
                normalized.append(claim_id)
        fields["related_claim_ids"] = normalized

    if "x" in document or "y" in document:
        x, y = document.get("x"), document.get("y")
        if x is None and y is None:
            fields["x"], fields["y"] = None, None
        elif _valid_coord(x) and _valid_coord(y):
            fields["x"], fields["y"] = float(x), float(y)
        else:
            raise ProjectCanvasError("project_canvas.invalid")

    return fields


class ProjectCanvas:
    """Store display-only metadata on this device under the launcher's workspace ID."""

    def __init__(self, workspace, *, settings_file=None):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self._workspace = str(identifier) if identifier is not None else None
        self._file = Path(settings_file) if settings_file is not None else None

    @overload
    def _database(self, *, write: Literal[True]) -> AbstractContextManager[sqlite3.Connection]: ...

    @overload
    def _database(self, *, write: bool = False) -> AbstractContextManager[sqlite3.Connection | None]: ...

    @contextmanager
    def _database(self, *, write: bool = False) -> Iterator[sqlite3.Connection | None]:
        if self._workspace is None:
            raise ProjectCanvasError("project_canvas.unavailable")
        try:
            file = self._file if self._file is not None else settings_directory() / "project-canvas.sqlite3"
            with private_database(file, write=write) as database:
                if write:
                    if database is None:
                        raise ProjectCanvasError("project_canvas.unavailable")
                    _ensure_schema(database)
                elif database is not None:
                    database.execute("BEGIN")
                yield database
        except (OSError, sqlite3.Error, LibraryError):
            raise ProjectCanvasError("project_canvas.unavailable") from None

    def snapshot(self):
        with self._database() as database:
            return _read(database, self._workspace)

    def apply(self, document, eligible_claim_ids):
        action, endpoints, coordinates = _operation(document)
        if action not in {"unlink", "reset-layout"} and not set(endpoints).issubset(eligible_claim_ids(endpoints)):
            raise ProjectCanvasError("project_canvas.missing")
        with self._database(write=True) as database:
            if action == "reset-layout":
                database.execute("DELETE FROM canvas_positions WHERE workspace_id = ?", (self._workspace,))
            elif action == "move":
                database.execute("""
                    INSERT INTO canvas_positions (workspace_id, claim_id, x, y) VALUES (?, ?, ?, ?)
                    ON CONFLICT (workspace_id, claim_id) DO UPDATE SET x = excluded.x, y = excluded.y
                """, (self._workspace, *endpoints, *coordinates))
            elif action == "link":
                source, target = endpoints
                directed, relation = coordinates
                database.execute("""
                    DELETE FROM canvas_links
                    WHERE workspace_id = ? AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
                """, (self._workspace, source, target, target, source))
                database.execute(
                    "INSERT INTO canvas_links (workspace_id, source, target, directed, relation) VALUES (?, ?, ?, ?, ?)",
                    (self._workspace, source, target, directed, relation),
                )
            else:
                source, target = endpoints
                database.execute("""
                    DELETE FROM canvas_links
                    WHERE workspace_id = ? AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
                """, (self._workspace, source, target, target, source))
            return _read(database, self._workspace)

    def ideas(self, *, include_archived=False):
        with self._database() as database:
            return {"ideas": _read_ideas(database, self._workspace, include_archived=include_archived)}

    def idea_visibility(self, store, document=None):
        """Resolve the researcher on the bound server connection. Preferences never contain idea text."""
        target = _visibility_target(document) if document is not None else None
        try:
            bound = store.workspace_id and str(store.workspace_id) == self._workspace
            user = store.local_user() if bound else None
        except DatabaseOperationError:
            raise
        except ValueError:
            # A mismatched identity marker cannot grant access to anyone's preferences.
            user = None
        if not user or not user.get("id"):
            if document is not None:
                raise ProjectCanvasError("project_canvas.unavailable")
            return {"available": False, "visible": True, "hidden_ids": []}

        scope = (self._workspace, str(user["id"]))
        with self._database(write=document is not None) as database:
            if database is None or not has_table(database, "canvas_hidden_ideas"):
                return {"available": True, "visible": True, "hidden_ids": []}
            if document is not None:
                if target != _IDEA_LAYER and not database.execute("""
                    SELECT 1 FROM canvas_ideas WHERE workspace_id = ? AND id = ? AND archived = 0
                """, (self._workspace, target)).fetchone():
                    raise ProjectCanvasError("project_canvas.missing")
                if document["visible"]:
                    database.execute("""
                        DELETE FROM canvas_hidden_ideas WHERE workspace_id = ? AND author_id = ? AND target = ?
                    """, (*scope, target))
                else:
                    database.execute("""
                        INSERT INTO canvas_hidden_ideas (workspace_id, author_id, target)
                        VALUES (?, ?, ?) ON CONFLICT DO NOTHING
                    """, (*scope, target))
            # Keep archived preferences for restoration, but only return active IDs.
            rows = database.execute("""
                SELECT target FROM canvas_hidden_ideas WHERE workspace_id = ? AND author_id = ?
                AND (target = ? OR target IN (SELECT id FROM canvas_ideas WHERE workspace_id = ? AND archived = 0))
                ORDER BY target
            """, (*scope, _IDEA_LAYER, self._workspace))
            hidden = [identifier for identifier, in rows]
            return {
                "available": True,
                "visible": _IDEA_LAYER not in hidden,
                "hidden_ids": [identifier for identifier in hidden if identifier != _IDEA_LAYER],
            }

    def _fetch_idea(self, database, idea_id):
        columns, _ = _idea_select_columns(database)
        row = database.execute(
            f"SELECT {columns} FROM canvas_ideas WHERE workspace_id = ? AND id = ?",
            (self._workspace, idea_id),
        ).fetchone()
        if row is None:
            raise ProjectCanvasError("project_canvas.missing")
        return _idea_row(row)

    def apply_idea(self, document, eligible_claim_ids):
        if not isinstance(document, dict):
            raise ProjectCanvasError("project_canvas.invalid")
        action = document.get("action")
        if action == "create":
            allowed = {
                "action", "title", "note", "relation", "anchor_claim_id", "related_claim_ids",
                "proof_node_id", "x", "y",
            }
            if document.keys() - allowed:
                raise ProjectCanvasError("project_canvas.invalid")
            fields = _validate_idea_fields(document, require_title=True)
            anchor = fields.get("anchor_claim_id")
            related = [cid for cid in fields.get("related_claim_ids", []) if cid != anchor]
            referenced = ({anchor} if anchor else set()) | set(related)
            if referenced and not referenced.issubset(eligible_claim_ids(referenced)):
                raise ProjectCanvasError("project_canvas.missing")
            idea_id = str(uuid4())
            now = _utc_now()
            with self._database(write=True) as database:
                count = database.execute(
                    "SELECT COUNT(*) FROM canvas_ideas WHERE workspace_id = ? AND archived = 0", (self._workspace,),
                ).fetchone()[0]
                if count >= MAX_IDEAS_PER_WORKSPACE:
                    raise ProjectCanvasError("project_canvas.invalid")
                database.execute("""
                    INSERT INTO canvas_ideas (
                        workspace_id, id, title, note, relation, anchor_claim_id, related_claim_ids,
                        x, y, updated_at, revision, archived, linked_offer_ids, proof_node_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, '[]', ?)
                """, (
                    self._workspace, idea_id, fields["title"], fields.get("note", ""),
                    fields.get("relation", "note"), anchor, json.dumps(related),
                    fields.get("x"), fields.get("y"), now, fields.get("proof_node_id"),
                ))
                items = _read_ideas(database, self._workspace)
            created = next(item for item in items if item["id"] == idea_id)
            return {"ideas": items, "idea": created}

        if action == "update":
            allowed = {
                "action", "id", "revision", "title", "note", "relation", "anchor_claim_id",
                "related_claim_ids", "proof_node_id", "x", "y",
            }
            if "id" not in document or document.keys() - allowed:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            expected_revision = _validate_revision(document)
            fields = _validate_idea_fields(document, require_title=False)
            if not fields:
                raise ProjectCanvasError("project_canvas.invalid")
            referenced = set()
            if fields.get("anchor_claim_id"):
                referenced.add(fields["anchor_claim_id"])
            referenced.update(fields.get("related_claim_ids", []))
            if referenced and not referenced.issubset(eligible_claim_ids(referenced)):
                raise ProjectCanvasError("project_canvas.missing")
            now = _utc_now()
            with self._database(write=True) as database:
                current = self._fetch_idea(database, idea_id)
                if expected_revision is not None and current["revision"] != expected_revision:
                    raise ProjectCanvasError("project_canvas.conflict")
                next_anchor = fields["anchor_claim_id"] if "anchor_claim_id" in fields else current["anchor_claim_id"]
                raw_related = fields["related_claim_ids"] if "related_claim_ids" in fields else current["related_claim_ids"]
                next_related = [cid for cid in raw_related if cid != next_anchor]
                next_node = fields["proof_node_id"] if "proof_node_id" in fields else current["proof_node_id"]
                database.execute("""
                    UPDATE canvas_ideas
                    SET title = ?, note = ?, relation = ?, anchor_claim_id = ?, related_claim_ids = ?,
                        proof_node_id = ?, x = ?, y = ?, updated_at = ?, revision = revision + 1
                    WHERE workspace_id = ? AND id = ?
                """, (
                    fields.get("title", current["title"]),
                    fields.get("note", current["note"]),
                    fields.get("relation", current["relation"]),
                    next_anchor,
                    json.dumps(next_related),
                    next_node,
                    fields["x"] if "x" in fields else current["x"],
                    fields["y"] if "y" in fields else current["y"],
                    now,
                    self._workspace,
                    idea_id,
                ))
                updated = self._fetch_idea(database, idea_id)
                items = _read_ideas(database, self._workspace)
            return {"ideas": items, "idea": updated}

        if action in ("archive", "unarchive"):
            if "id" not in document or document.keys() - {"action", "id", "revision"}:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            expected_revision = _validate_revision(document)
            archived_value = 1 if action == "archive" else 0
            now = _utc_now()
            with self._database(write=True) as database:
                current = self._fetch_idea(database, idea_id)
                if expected_revision is not None and current["revision"] != expected_revision:
                    raise ProjectCanvasError("project_canvas.conflict")
                database.execute("""
                    UPDATE canvas_ideas
                    SET archived = ?, updated_at = ?, revision = revision + 1
                    WHERE workspace_id = ? AND id = ?
                """, (archived_value, now, self._workspace, idea_id))
                updated = self._fetch_idea(database, idea_id)
                items = _read_ideas(database, self._workspace)
            return {"ideas": items, "idea": updated}

        if action == "link-offer":
            if document.keys() != {"action", "id", "offer_id"}:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
                offer_id = uuid_text(document["offer_id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            now = _utc_now()
            with self._database(write=True) as database:
                current = self._fetch_idea(database, idea_id)
                offers = list(current["linked_offer_ids"])
                if offer_id not in offers:
                    if len(offers) >= MAX_IDEA_LINKED_OFFERS:
                        raise ProjectCanvasError("project_canvas.invalid")
                    offers.append(offer_id)
                    database.execute("""
                        UPDATE canvas_ideas
                        SET linked_offer_ids = ?, updated_at = ?, revision = revision + 1
                        WHERE workspace_id = ? AND id = ?
                    """, (json.dumps(offers), now, self._workspace, idea_id))
                updated = self._fetch_idea(database, idea_id)
                items = _read_ideas(database, self._workspace)
            return {"ideas": items, "idea": updated}

        if action == "move":
            if document.keys() != {"action", "id", "x", "y"}:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            x, y = document["x"], document["y"]
            if not (_valid_coord(x) and _valid_coord(y)):
                raise ProjectCanvasError("project_canvas.invalid")
            with self._database(write=True) as database:
                cursor = database.execute(
                    "UPDATE canvas_ideas SET x = ?, y = ? WHERE workspace_id = ? AND id = ?",
                    (float(x), float(y), self._workspace, idea_id),
                )
                if cursor.rowcount == 0:
                    raise ProjectCanvasError("project_canvas.missing")
                items = _read_ideas(database, self._workspace)
            return {"ideas": items}

        if action == "delete":
            if document.keys() != {"action", "id"}:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
            with self._database(write=True) as database:
                database.execute(
                    "DELETE FROM canvas_ideas WHERE workspace_id = ? AND id = ?",
                    (self._workspace, idea_id),
                )
                database.execute(
                    "DELETE FROM canvas_hidden_ideas WHERE workspace_id = ? AND target = ?",
                    (self._workspace, idea_id),
                )
                items = _read_ideas(database, self._workspace)
            return {"ideas": items}

        raise ProjectCanvasError("project_canvas.invalid")


def show(store, canvas):
    """Read the local layout and the current recorded dependencies."""
    try:
        index = store.transaction("human", lambda: proof_graph.canvas_claim_index(store), read_only=True)
    except DatabaseOperationError as error:
        if error.state not in {"42883", "42P01", "42703"}:
            raise
        # An older project can still have saved layout even without the claim index.
        index = {"claims": None}
    return {**canvas.snapshot(), **index}


def apply(store, canvas, document):
    return canvas.apply(document, lambda identifiers: proof_graph.visible_claim_ids(store, identifiers))


def idea_visibility(store, canvas):
    return canvas.idea_visibility(store)


def apply_idea(store, canvas, document):
    if isinstance(document, dict) and document.get("action") == "visibility":
        return canvas.idea_visibility(store, document)
    return canvas.apply_idea(document, lambda identifiers: proof_graph.visible_claim_ids(store, identifiers))
