"""Keep canvas positions and research links outside the proof record."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError, uuid_text
from research_multiplier.storage.postgres import DatabaseOperationError

from . import proof_graph


MAX_REQUEST_BYTES = 1_024
_MAX_COORDINATE = 1_000_000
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
        PRIMARY KEY (workspace_id, source, target)
    )
"""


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
                PRIMARY KEY (workspace_id, source, target)
            )
        """)
        database.execute("""
            INSERT INTO canvas_links_v2 (workspace_id, source, target, directed)
            SELECT workspace_id, source, target, 0 FROM canvas_links
        """)
        database.execute("DROP TABLE canvas_links")
        database.execute("ALTER TABLE canvas_links_v2 RENAME TO canvas_links")


def _operation(document):
    try:
        if not isinstance(document, dict):
            raise ValueError
        action = document.get("action")
        if action == "reset-layout" and document.keys() == {"action"}:
            return action, (), ()
        if action == "move" and document.keys() == {"action", "id", "x", "y"}:
            identifier, x, y = uuid_text(document["id"]), document["x"], document["y"]
            if all(type(value) in (int, float) and -_MAX_COORDINATE <= value <= _MAX_COORDINATE for value in (x, y)):
                return action, (identifier,), (x, y)
        if action in ("link", "unlink") and {"action", "source", "target"} <= document.keys() <= {
            "action", "source", "target", "directed",
        }:
            directed = document.get("directed", True)
            if type(directed) is not bool:
                raise ValueError
            source, target = uuid_text(document["source"]), uuid_text(document["target"])
            if source != target:
                if action == "link" and not directed:
                    source, target = sorted((source, target))
                return action, (source, target), (int(directed),) if action == "link" else ()
    except ValueError:
        pass
    raise ProjectCanvasError("project_canvas.invalid")


def _read(database, workspace):
    if not has_table(database, "canvas_positions"):
        return {"positions": {}, "links": []}
    positions = database.execute("""
        SELECT claim_id, x, y FROM canvas_positions WHERE workspace_id = ? ORDER BY claim_id
    """, (workspace,))
    if _has_column(database, "canvas_links", "directed"):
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
                directed, = coordinates
                database.execute("""
                    DELETE FROM canvas_links
                    WHERE workspace_id = ? AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
                """, (self._workspace, source, target, target, source))
                database.execute(
                    "INSERT INTO canvas_links (workspace_id, source, target, directed) VALUES (?, ?, ?, ?)",
                    (self._workspace, source, target, directed),
                )
            else:
                source, target = endpoints
                database.execute("""
                    DELETE FROM canvas_links
                    WHERE workspace_id = ? AND ((source = ? AND target = ?) OR (source = ? AND target = ?))
                """, (self._workspace, source, target, target, source))
            return _read(database, self._workspace)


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
