"""Keep canvas positions, typed research links, and lightweight ideas outside the proof record."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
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
        PRIMARY KEY (workspace_id, id)
    )
"""


def _utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _valid_coord(value):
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


def _operation(document):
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


def _idea_row(row):
    identifier, title, note, relation, anchor, related_raw, x, y, updated_at = row
    try:
        related = json.loads(related_raw) if isinstance(related_raw, str) else []
        if not isinstance(related, list):
            related = []
    except ValueError:
        related = []
    return {
        "id": identifier,
        "title": title,
        "note": note,
        "relation": relation if relation in IDEA_RELATIONS else "note",
        "anchor_claim_id": anchor,
        "related_claim_ids": [item for item in related if isinstance(item, str)],
        "x": x,
        "y": y,
        "updated_at": updated_at,
    }


def _read_ideas(database, workspace):
    if not has_table(database, "canvas_ideas"):
        return []
    rows = database.execute("""
        SELECT id, title, note, relation, anchor_claim_id, related_claim_ids, x, y, updated_at
        FROM canvas_ideas
        WHERE workspace_id = ?
        ORDER BY updated_at DESC, id ASC
    """, (workspace,))
    return [_idea_row(row) for row in rows]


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

    @contextmanager
    def _database(self, *, write=False):
        if self._workspace is None:
            raise ProjectCanvasError("project_canvas.unavailable")
        try:
            file = self._file if self._file is not None else settings_directory() / "project-canvas.sqlite3"
            with private_database(file, write=write) as database:
                if write:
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

    def ideas(self):
        with self._database() as database:
            return {"ideas": _read_ideas(database, self._workspace)}

    def apply_idea(self, document, eligible_claim_ids):
        if not isinstance(document, dict):
            raise ProjectCanvasError("project_canvas.invalid")
        action = document.get("action")
        if action == "create":
            allowed = {"action", "title", "note", "relation", "anchor_claim_id", "related_claim_ids", "x", "y"}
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
                    "SELECT COUNT(*) FROM canvas_ideas WHERE workspace_id = ?", (self._workspace,),
                ).fetchone()[0]
                if count >= MAX_IDEAS_PER_WORKSPACE:
                    raise ProjectCanvasError("project_canvas.invalid")
                database.execute("""
                    INSERT INTO canvas_ideas (
                        workspace_id, id, title, note, relation, anchor_claim_id, related_claim_ids, x, y, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    self._workspace, idea_id, fields["title"], fields.get("note", ""),
                    fields.get("relation", "note"), anchor, json.dumps(related),
                    fields.get("x"), fields.get("y"), now,
                ))
                items = _read_ideas(database, self._workspace)
            created = next(item for item in items if item["id"] == idea_id)
            return {"ideas": items, "idea": created}

        if action == "update":
            allowed = {"action", "id", "title", "note", "relation", "anchor_claim_id", "related_claim_ids", "x", "y"}
            if "id" not in document or document.keys() - allowed:
                raise ProjectCanvasError("project_canvas.invalid")
            try:
                idea_id = uuid_text(document["id"])
            except ValueError:
                raise ProjectCanvasError("project_canvas.invalid") from None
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
                existing = database.execute("""
                    SELECT id, title, note, relation, anchor_claim_id, related_claim_ids, x, y, updated_at
                    FROM canvas_ideas WHERE workspace_id = ? AND id = ?
                """, (self._workspace, idea_id)).fetchone()
                if existing is None:
                    raise ProjectCanvasError("project_canvas.missing")
                current = _idea_row(existing)
                next_anchor = fields["anchor_claim_id"] if "anchor_claim_id" in fields else current["anchor_claim_id"]
                raw_related = fields["related_claim_ids"] if "related_claim_ids" in fields else current["related_claim_ids"]
                next_related = [cid for cid in raw_related if cid != next_anchor]
                database.execute("""
                    UPDATE canvas_ideas
                    SET title = ?, note = ?, relation = ?, anchor_claim_id = ?, related_claim_ids = ?,
                        x = ?, y = ?, updated_at = ?
                    WHERE workspace_id = ? AND id = ?
                """, (
                    fields.get("title", current["title"]),
                    fields.get("note", current["note"]),
                    fields.get("relation", current["relation"]),
                    next_anchor,
                    json.dumps(next_related),
                    fields["x"] if "x" in fields else current["x"],
                    fields["y"] if "y" in fields else current["y"],
                    now,
                    self._workspace,
                    idea_id,
                ))
                items = _read_ideas(database, self._workspace)
            updated = next(item for item in items if item["id"] == idea_id)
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


def apply_idea(store, canvas, document):
    return canvas.apply_idea(document, lambda identifiers: proof_graph.visible_claim_ids(store, identifiers))
