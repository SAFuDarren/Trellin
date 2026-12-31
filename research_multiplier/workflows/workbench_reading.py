"""Paper reading workspace with PaperScroll triage, anchored remarks, and graph-linked ideas (#87)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import settings_directory

from .research_review import normalize_identifier

MAX_REQUEST_BYTES = 65_536
_STORAGE_FILE = "paper-reading.sqlite3"

SOURCE_TYPES = ("arxiv", "crossref", "local", "manual")
TRIAGE_STATES = ("unread", "deep_read", "skipped", "finished")
REMARK_KINDS = ("remark", "highlight", "discussion")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "over",
        "under",
        "using",
        "based",
        "paper",
        "study",
        "result",
        "results",
        "method",
        "proof",
        "claim",
        "model",
        "models",
    }
)


class ReadingError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code if code.startswith("reading.") else f"reading.{code}"
        super().__init__(self.code)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _text(value: Any, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or len(value) > limit:
        raise ReadingError("invalid")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ReadingError("invalid")
    return cleaned


def _uuid_str(value: Any, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str):
        raise ReadingError("invalid")
    try:
        return str(UUID(value))
    except ValueError:
        raise ReadingError("invalid") from None


def _safe_url(value: Any) -> str:
    if value is None or value == "":
        return ""
    text = _text(value, 1000)
    parsed = urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ReadingError("invalid_url")
    return text


def _canonical_key(title: str, source_id: str) -> str:
    raw_id = source_id.strip()
    if raw_id:
        try:
            normalized = normalize_identifier(raw_id)
            return re.sub(r"v\d+$", "", normalized, flags=re.IGNORECASE)
        except ValueError:
            # Strip arXiv version suffix like v1/v2 so preprints group together cleanly.
            lowered = re.sub(r"v\d+$", "", raw_id.lower())
            if lowered.startswith(("arxiv:", "doi:")):
                return lowered
    normalized_title = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", title.lower()).strip()
    digest = hashlib.sha256(normalized_title.encode("utf-8")).hexdigest()[:24]
    return f"title:{digest}"


def _keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", text.lower())
    return {tok for tok in tokens if tok not in _STOPWORDS}


def _compute_relevance(
    title: str,
    core_claim: str,
    method_summary: str,
    claims: list[dict[str, Any]] | None,
) -> tuple[int, list[str], str]:
    if not claims:
        return 0, [], ""
    paper_terms = _keywords(" ".join((title, core_claim, method_summary)))
    if not paper_terms:
        return 0, [], ""
    matched: list[tuple[int, str, str, list[str]]] = []
    for claim in claims:
        cid = str(claim.get("id") or "")
        ctitle = str(claim.get("title") or claim.get("statement") or "")
        if not cid or not ctitle:
            continue
        claim_terms = _keywords(ctitle)
        if not claim_terms:
            continue
        overlap = sorted(paper_terms & claim_terms)
        if not overlap:
            continue
        score = min(100, int(round(100 * len(overlap) / max(2, min(len(claim_terms), 6)))))
        matched.append((score, cid, ctitle, overlap[:4]))
    if not matched:
        return 0, [], ""
    matched.sort(key=lambda item: (-item[0], item[1]))
    top_score, _, top_title, top_terms = matched[0]
    ids = [item[1] for item in matched[:3]]
    reason = f"Matches project claim '{top_title[:80]}' ({', '.join(top_terms)})"
    return top_score, ids, reason


class PaperReadingWorkspace:
    """Workspace-local paper reading queue, anchored remarks, and graph-linked idea promotions."""

    def __init__(self, workspace: str | Path, *, settings_file: str | Path | None = None) -> None:
        self.workspace = Path(workspace)
        try:
            wid = paths.workspace_id(self.workspace)
            self._workspace_id = str(wid) if wid is not None else self.workspace.name
        except (OSError, ValueError):
            self._workspace_id = self.workspace.name
        self.db_path = Path(settings_file) if settings_file is not None else settings_directory() / _STORAGE_FILE

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.db_path.exists()
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        if fresh:
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS reading_sources (
                workspace_id TEXT NOT NULL,
                id TEXT NOT NULL,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                topics_json TEXT NOT NULL,
                digest_enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, id)
            );

            CREATE TABLE IF NOT EXISTS reading_papers (
                workspace_id TEXT NOT NULL,
                id TEXT NOT NULL,
                canonical_key TEXT NOT NULL,
                title TEXT NOT NULL,
                authors TEXT NOT NULL,
                source TEXT NOT NULL,
                source_id TEXT NOT NULL,
                version TEXT NOT NULL,
                published_at TEXT NOT NULL,
                landing_url TEXT NOT NULL,
                core_claim TEXT NOT NULL,
                method_summary TEXT NOT NULL,
                result_summary TEXT NOT NULL,
                duplicate_sources_json TEXT NOT NULL,
                relevance_score INTEGER NOT NULL DEFAULT 0,
                relevant_claim_ids_json TEXT NOT NULL,
                relevance_reason TEXT NOT NULL,
                triage_state TEXT NOT NULL DEFAULT 'unread',
                progress_percent INTEGER NOT NULL DEFAULT 0,
                last_position TEXT NOT NULL DEFAULT '',
                position_version TEXT NOT NULL DEFAULT '',
                linked_ideas_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, id),
                UNIQUE (workspace_id, canonical_key)
            );
            CREATE INDEX IF NOT EXISTS idx_reading_papers_triage
                ON reading_papers(workspace_id, triage_state, updated_at DESC);

            CREATE TABLE IF NOT EXISTS reading_remarks (
                workspace_id TEXT NOT NULL,
                id TEXT NOT NULL,
                paper_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                anchor TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, id)
            );
            CREATE INDEX IF NOT EXISTS idx_reading_remarks_paper
                ON reading_remarks(workspace_id, paper_id, created_at ASC);
            """
        )
        return conn

    def _serialize_paper(self, row: sqlite3.Row, remarks: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "canonical_key": str(row["canonical_key"]),
            "title": str(row["title"]),
            "authors": str(row["authors"]),
            "source": str(row["source"]),
            "source_id": str(row["source_id"]),
            "version": str(row["version"]),
            "published_at": str(row["published_at"]),
            "landing_url": str(row["landing_url"]),
            "core_claim": str(row["core_claim"]),
            "method_summary": str(row["method_summary"]),
            "result_summary": str(row["result_summary"]),
            "duplicate_sources": json.loads(row["duplicate_sources_json"]),
            "relevance_score": int(row["relevance_score"]),
            "relevant_claim_ids": json.loads(row["relevant_claim_ids_json"]),
            "relevance_reason": str(row["relevance_reason"]),
            "triage_state": str(row["triage_state"]),
            "progress_percent": int(row["progress_percent"]),
            "last_position": str(row["last_position"]),
            "position_version": str(row["position_version"]),
            "linked_ideas": json.loads(row["linked_ideas_json"]),
            "remarks": remarks,
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _build_suggestions(self, papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        suggestions: list[dict[str, Any]] = []
        # 1. Resume in-progress deep reads with a saved reading anchor.
        for paper in papers:
            if paper["triage_state"] == "deep_read" and 0 < paper["progress_percent"] < 100:
                anchor = paper["last_position"] or "Saved section"
                suggestions.append(
                    {
                        "id": f"revisit:{paper['id']}",
                        "kind": "revisit_passage",
                        "paper_id": paper["id"],
                        "paper_title": paper["title"],
                        "anchor": anchor,
                        "reason": f"Resume at {anchor} ({paper['progress_percent']}% read, {paper['version'] or 'current'}).",
                    }
                )
        # 2. Highest-relevance unread paper for next reading.
        unread = sorted(
            [p for p in papers if p["triage_state"] == "unread"],
            key=lambda item: (-item["relevance_score"], item["updated_at"]),
        )
        if unread:
            top = unread[0]
            reason = top["relevance_reason"] or f"Core claim: {top['core_claim'][:120]}"
            suggestions.append(
                {
                    "id": f"next:{top['id']}",
                    "kind": "read_next",
                    "paper_id": top["id"],
                    "paper_title": top["title"],
                    "anchor": top["source_id"] or top["source"],
                    "reason": reason,
                }
            )
        # 3. Open question from anchored remarks not yet promoted to an idea.
        for paper in papers:
            if paper["remarks"] and not paper["linked_ideas"]:
                latest_remark = paper["remarks"][-1]
                suggestions.append(
                    {
                        "id": f"question:{latest_remark['id']}",
                        "kind": "open_question",
                        "paper_id": paper["id"],
                        "paper_title": paper["title"],
                        "remark_id": latest_remark["id"],
                        "anchor": latest_remark["anchor"] or "Researcher remark",
                        "reason": f"Unpromoted remark at {latest_remark['anchor'] or 'notes'}: {latest_remark['text'][:120]}",
                    }
                )
                break
        return suggestions[:5]

    def snapshot(
        self,
        *,
        triage: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        if triage is not None and triage != "all" and triage not in TRIAGE_STATES:
            raise ReadingError("invalid")
        with self._connect() as conn:
            source_rows = conn.execute(
                "SELECT * FROM reading_sources WHERE workspace_id = ? ORDER BY name ASC",
                (self._workspace_id,),
            ).fetchall()
            paper_rows = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? ORDER BY relevance_score DESC, updated_at DESC",
                (self._workspace_id,),
            ).fetchall()
            remark_rows = conn.execute(
                "SELECT * FROM reading_remarks WHERE workspace_id = ? ORDER BY created_at ASC, rowid ASC",
                (self._workspace_id,),
            ).fetchall()

        remarks_by_paper: dict[str, list[dict[str, Any]]] = {}
        for row in remark_rows:
            pid = str(row["paper_id"])
            remarks_by_paper.setdefault(pid, []).append(
                {
                    "id": str(row["id"]),
                    "paper_id": pid,
                    "kind": str(row["kind"]),
                    "anchor": str(row["anchor"]),
                    "text": str(row["text"]),
                    "created_at": str(row["created_at"]),
                }
            )

        all_papers = [self._serialize_paper(row, remarks_by_paper.get(str(row["id"]), [])) for row in paper_rows]
        suggestions = self._build_suggestions(all_papers)

        filtered = all_papers
        if triage and triage != "all":
            filtered = [p for p in filtered if p["triage_state"] == triage]
        if query and query.strip():
            needle = query.strip().lower()
            filtered = [
                p
                for p in filtered
                if any(
                    needle in str(p[field]).lower()
                    for field in ("title", "authors", "source", "source_id", "core_claim", "method_summary")
                )
            ]

        counts = {state: sum(1 for p in all_papers if p["triage_state"] == state) for state in TRIAGE_STATES}
        sources = [
            {
                "id": str(row["id"]),
                "name": str(row["name"]),
                "source_type": str(row["source_type"]),
                "topics": json.loads(row["topics_json"]),
                "digest_enabled": bool(row["digest_enabled"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in source_rows
        ]
        return {
            "workspace_id": self._workspace_id,
            "sources": sources,
            "papers": filtered,
            "counts": counts,
            "suggestions": suggestions,
        }

    def save_source(self, document: Any) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ReadingError("invalid")
        allowed = {"id", "name", "source_type", "topics", "digest_enabled"}
        if not {"name", "source_type"} <= document.keys() <= allowed:
            raise ReadingError("invalid")
        source_id = _uuid_str(document.get("id"), allow_none=True) or str(uuid4())
        name = _text(document["name"], 120)
        source_type = document["source_type"]
        if not isinstance(source_type, str) or source_type not in SOURCE_TYPES:
            raise ReadingError("invalid")
        raw_topics = document.get("topics", [])
        if not isinstance(raw_topics, list) or len(raw_topics) > 20:
            raise ReadingError("invalid")
        topics = [_text(item, 80) for item in raw_topics]
        digest_enabled = document.get("digest_enabled", True)
        if type(digest_enabled) is not bool:
            raise ReadingError("invalid")
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reading_sources (workspace_id, id, name, source_type, topics_json, digest_enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, id) DO UPDATE SET
                    name = excluded.name,
                    source_type = excluded.source_type,
                    topics_json = excluded.topics_json,
                    digest_enabled = excluded.digest_enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    self._workspace_id,
                    source_id,
                    name,
                    source_type,
                    json.dumps(topics, ensure_ascii=False),
                    int(digest_enabled),
                    now,
                ),
            )
        return {
            "source": {
                "id": source_id,
                "name": name,
                "source_type": source_type,
                "topics": topics,
                "digest_enabled": digest_enabled,
                "updated_at": now,
            }
        }

    def ingest_paper(
        self,
        document: Any,
        *,
        claims: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ReadingError("invalid")
        allowed = {
            "title",
            "authors",
            "source",
            "source_id",
            "version",
            "published_at",
            "landing_url",
            "core_claim",
            "method_summary",
            "result_summary",
        }
        if not {"title", "source", "core_claim"} <= document.keys() <= allowed:
            raise ReadingError("invalid")
        title = _text(document["title"], 300)
        authors = _text(document.get("authors", ""), 300, allow_empty=True)
        source = _text(document["source"], 80)
        source_id = _text(document.get("source_id", ""), 160, allow_empty=True)
        version = _text(document.get("version", ""), 60, allow_empty=True)
        published_at = _text(document.get("published_at", ""), 40, allow_empty=True)
        landing_url = _safe_url(document.get("landing_url", ""))
        core_claim = _text(document["core_claim"], 2000)
        method_summary = _text(document.get("method_summary", ""), 2000, allow_empty=True)
        result_summary = _text(document.get("result_summary", ""), 2000, allow_empty=True)

        key = _canonical_key(title, source_id)
        score, claim_ids, reason = _compute_relevance(title, core_claim, method_summary, claims)
        now = _now_iso()
        source_entry = {"source": source, "source_id": source_id, "version": version}

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND canonical_key = ?",
                (self._workspace_id, key),
            ).fetchone()
            if existing is not None:
                duplicates = json.loads(existing["duplicate_sources_json"])
                if not isinstance(duplicates, list):
                    duplicates = []
                if source_entry not in duplicates:
                    duplicates.append(source_entry)
                next_score = max(int(existing["relevance_score"]), score)
                next_claims = (
                    claim_ids
                    if score >= int(existing["relevance_score"]) and claim_ids
                    else json.loads(existing["relevant_claim_ids_json"])
                )
                next_reason = (
                    reason
                    if score >= int(existing["relevance_score"]) and reason
                    else str(existing["relevance_reason"])
                )
                conn.execute(
                    """
                    UPDATE reading_papers
                    SET duplicate_sources_json = ?,
                        version = CASE WHEN ? <> '' THEN ? ELSE version END,
                        landing_url = CASE WHEN ? <> '' THEN ? ELSE landing_url END,
                        method_summary = CASE WHEN method_summary = '' AND ? <> '' THEN ? ELSE method_summary END,
                        result_summary = CASE WHEN result_summary = '' AND ? <> '' THEN ? ELSE result_summary END,
                        relevance_score = ?,
                        relevant_claim_ids_json = ?,
                        relevance_reason = ?,
                        updated_at = ?
                    WHERE workspace_id = ? AND id = ?
                    """,
                    (
                        json.dumps(duplicates, ensure_ascii=False),
                        version,
                        version,
                        landing_url,
                        landing_url,
                        method_summary,
                        method_summary,
                        result_summary,
                        result_summary,
                        next_score,
                        json.dumps(next_claims, ensure_ascii=False),
                        next_reason,
                        now,
                        self._workspace_id,
                        existing["id"],
                    ),
                )
                paper_id = str(existing["id"])
                deduplicated = True
            else:
                paper_id = str(uuid4())
                conn.execute(
                    """
                    INSERT INTO reading_papers (
                        workspace_id, id, canonical_key, title, authors, source, source_id, version,
                        published_at, landing_url, core_claim, method_summary, result_summary,
                        duplicate_sources_json, relevance_score, relevant_claim_ids_json,
                        relevance_reason, triage_state, progress_percent, last_position,
                        position_version, linked_ideas_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', 0, '', ?, '[]', ?, ?)
                    """,
                    (
                        self._workspace_id,
                        paper_id,
                        key,
                        title,
                        authors,
                        source,
                        source_id,
                        version,
                        published_at,
                        landing_url,
                        core_claim,
                        method_summary,
                        result_summary,
                        json.dumps([source_entry], ensure_ascii=False),
                        score,
                        json.dumps(claim_ids, ensure_ascii=False),
                        reason,
                        version,
                        now,
                        now,
                    ),
                )
                deduplicated = False
            row = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            remarks = [
                {
                    "id": str(r["id"]),
                    "paper_id": paper_id,
                    "kind": str(r["kind"]),
                    "anchor": str(r["anchor"]),
                    "text": str(r["text"]),
                    "created_at": str(r["created_at"]),
                }
                for r in conn.execute(
                    "SELECT * FROM reading_remarks WHERE workspace_id = ? AND paper_id = ? ORDER BY created_at ASC",
                    (self._workspace_id, paper_id),
                ).fetchall()
            ]
        assert row is not None
        return {"paper": self._serialize_paper(row, remarks), "deduplicated": deduplicated}

    def triage_paper(self, document: Any) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ReadingError("invalid")
        allowed = {"paper_id", "triage_state", "progress_percent", "last_position"}
        if not {"paper_id"} <= document.keys() <= allowed:
            raise ReadingError("invalid")
        paper_id = _uuid_str(document["paper_id"])
        assert paper_id is not None

        triage_state = document.get("triage_state")
        if triage_state is not None and (not isinstance(triage_state, str) or triage_state not in TRIAGE_STATES):
            raise ReadingError("invalid")
        progress = document.get("progress_percent")
        if progress is not None and (type(progress) is not int or not 0 <= progress <= 100):
            raise ReadingError("invalid")
        last_position = document.get("last_position")
        if last_position is not None:
            last_position = _text(last_position, 200, allow_empty=True)

        now = _now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            if existing is None:
                raise ReadingError("not_found")
            next_state = triage_state if triage_state is not None else str(existing["triage_state"])
            next_progress = progress if progress is not None else int(existing["progress_percent"])
            if next_state == "finished" and progress is None:
                next_progress = 100
            next_pos = last_position if last_position is not None else str(existing["last_position"])
            next_pos_ver = str(existing["version"]) if last_position is not None else str(existing["position_version"])
            conn.execute(
                """
                UPDATE reading_papers
                SET triage_state = ?, progress_percent = ?, last_position = ?,
                    position_version = ?, updated_at = ?
                WHERE workspace_id = ? AND id = ?
                """,
                (next_state, next_progress, next_pos, next_pos_ver, now, self._workspace_id, paper_id),
            )
            row = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            remarks = [
                {
                    "id": str(r["id"]),
                    "paper_id": paper_id,
                    "kind": str(r["kind"]),
                    "anchor": str(r["anchor"]),
                    "text": str(r["text"]),
                    "created_at": str(r["created_at"]),
                }
                for r in conn.execute(
                    "SELECT * FROM reading_remarks WHERE workspace_id = ? AND paper_id = ? ORDER BY created_at ASC",
                    (self._workspace_id, paper_id),
                ).fetchall()
            ]
        assert row is not None
        return {"paper": self._serialize_paper(row, remarks)}

    def add_remark(self, document: Any) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ReadingError("invalid")
        allowed = {"paper_id", "kind", "anchor", "text"}
        if not {"paper_id", "text"} <= document.keys() <= allowed:
            raise ReadingError("invalid")
        paper_id = _uuid_str(document["paper_id"])
        assert paper_id is not None
        kind = document.get("kind", "remark")
        if not isinstance(kind, str) or kind not in REMARK_KINDS:
            raise ReadingError("invalid")
        anchor = _text(document.get("anchor", ""), 160, allow_empty=True)
        text = _text(document["text"], 4000)
        remark_id = str(uuid4())
        now = _now_iso()

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            if existing is None:
                raise ReadingError("not_found")
            conn.execute(
                """
                INSERT INTO reading_remarks (workspace_id, id, paper_id, kind, anchor, text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (self._workspace_id, remark_id, paper_id, kind, anchor, text, now),
            )
            conn.execute(
                "UPDATE reading_papers SET updated_at = ? WHERE workspace_id = ? AND id = ?",
                (now, self._workspace_id, paper_id),
            )
            row = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            remarks = [
                {
                    "id": str(r["id"]),
                    "paper_id": paper_id,
                    "kind": str(r["kind"]),
                    "anchor": str(r["anchor"]),
                    "text": str(r["text"]),
                    "created_at": str(r["created_at"]),
                }
                for r in conn.execute(
                    "SELECT * FROM reading_remarks WHERE workspace_id = ? AND paper_id = ? ORDER BY created_at ASC",
                    (self._workspace_id, paper_id),
                ).fetchall()
            ]
        assert row is not None
        remark = next(item for item in remarks if item["id"] == remark_id)
        return {"remark": remark, "paper": self._serialize_paper(row, remarks)}

    def promote_to_idea(
        self,
        document: Any,
        *,
        project_canvas: Any = None,
        validate_claims: Any = None,
    ) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ReadingError("invalid")
        allowed = {"paper_id", "title", "note", "relation", "anchor_claim_id", "remark_ids"}
        if not {"paper_id", "title"} <= document.keys() <= allowed:
            raise ReadingError("invalid")
        paper_id = _uuid_str(document["paper_id"])
        assert paper_id is not None
        title = _text(document["title"], 200)
        note = _text(document.get("note", ""), 2500, allow_empty=True)
        relation = _text(document.get("relation", "note"), 40)
        anchor_claim_id = _uuid_str(document.get("anchor_claim_id"), allow_none=True)
        raw_remark_ids = document.get("remark_ids", [])
        if not isinstance(raw_remark_ids, list):
            raise ReadingError("invalid")
        remark_ids = {str(_uuid_str(rid)) for rid in raw_remark_ids}

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            if row is None:
                raise ReadingError("not_found")
            remark_rows = conn.execute(
                "SELECT * FROM reading_remarks WHERE workspace_id = ? AND paper_id = ? ORDER BY created_at ASC",
                (self._workspace_id, paper_id),
            ).fetchall()

        selected_remarks = [
            f"[{r['anchor'] or r['kind']}] {r['text']}"
            for r in remark_rows
            if not remark_ids or str(r["id"]) in remark_ids
        ]
        citation = f"{row['title']} ({row['source']}{(' ' + row['source_id']) if row['source_id'] else ''}{(' ' + row['version']) if row['version'] else ''})"
        parts = [
            f"Proposed idea from paper: {citation}",
            f"Paper claim: {row['core_claim']}",
        ]
        if note:
            parts.append(f"Researcher synthesis: {note}")
        if selected_remarks:
            parts.append("Anchored remarks:\n- " + "\n- ".join(selected_remarks[:5]))
        full_note = "\n\n".join(parts)[:3800]

        resolved_anchor = anchor_claim_id
        if resolved_anchor is None:
            rel_claims = json.loads(row["relevant_claim_ids_json"])
            if isinstance(rel_claims, list) and rel_claims:
                resolved_anchor = str(rel_claims[0])

        idea_record: dict[str, Any]
        if project_canvas is not None:
            payload: dict[str, Any] = {
                "action": "create",
                "title": title,
                "note": full_note,
                "relation": relation if relation in ("extension", "corollary", "related", "note") else "note",
            }
            if resolved_anchor:
                payload["anchor_claim_id"] = resolved_anchor
            validator = validate_claims or (lambda ids: set(ids))
            created = project_canvas.apply_idea(payload, validator)
            idea_record = created["idea"]
        else:
            idea_record = {
                "id": str(uuid4()),
                "title": title,
                "note": full_note,
                "relation": relation,
                "anchor_claim_id": resolved_anchor,
            }

        now = _now_iso()
        link_entry = {
            "idea_id": str(idea_record["id"]),
            "title": str(idea_record["title"]),
            "anchor_claim_id": idea_record.get("anchor_claim_id"),
            "created_at": now,
        }
        with self._connect() as conn:
            current = conn.execute(
                "SELECT linked_ideas_json FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            assert current is not None
            linked = json.loads(current["linked_ideas_json"])
            if not isinstance(linked, list):
                linked = []
            linked.append(link_entry)
            conn.execute(
                "UPDATE reading_papers SET linked_ideas_json = ?, updated_at = ? WHERE workspace_id = ? AND id = ?",
                (json.dumps(linked, ensure_ascii=False), now, self._workspace_id, paper_id),
            )
            updated_row = conn.execute(
                "SELECT * FROM reading_papers WHERE workspace_id = ? AND id = ?",
                (self._workspace_id, paper_id),
            ).fetchone()
            remarks = [
                {
                    "id": str(r["id"]),
                    "paper_id": paper_id,
                    "kind": str(r["kind"]),
                    "anchor": str(r["anchor"]),
                    "text": str(r["text"]),
                    "created_at": str(r["created_at"]),
                }
                for r in conn.execute(
                    "SELECT * FROM reading_remarks WHERE workspace_id = ? AND paper_id = ? ORDER BY created_at ASC",
                    (self._workspace_id, paper_id),
                ).fetchall()
            ]
        assert updated_row is not None
        return {"idea": idea_record, "paper": self._serialize_paper(updated_row, remarks)}
