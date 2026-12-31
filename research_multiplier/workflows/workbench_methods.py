"""Review research techniques and reasoning methods evidenced in local workspace records (#134)."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sqlite3

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError

MAX_REQUEST_BYTES = 32_000
_MAX_REVISION = 2**53 - 1
_PERIODS = {"7d", "30d", "90d", "all"}
_PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}
_SOURCE_KINDS = ("conversation", "note", "decision", "artifact")
_SOURCE_KIND_SET = set(_SOURCE_KINDS)
_ENGAGEMENTS = {"applied", "evaluated", "suggested_only", "ambiguous"}

_TECHNIQUE_DEFS = (
    (
        "counterexample_search",
        (
            re.compile(r"\bcounter[- ]?examples?\b", re.IGNORECASE),
            re.compile(r"\b(?:falsif(?:y|ied|ication)|refut(?:e|ed|ing)|disprov(?:e|ed|ing))\b", re.IGNORECASE),
            re.compile(r"(?:反例|证伪|推翻|构造反例)"),
        ),
    ),
    (
        "assumption_testing",
        (
            re.compile(
                r"\b(?:test(?:ed|ing)?|check(?:ed|ing)?|relax(?:ed|ing)?|drop(?:ped|ping)?|challeng(?:e|ed|ing))\s+"
                r"(?:the\s+|this\s+|an?\s+)?(?:assumption|hypothesis|premise)s?\b",
                re.IGNORECASE,
            ),
            re.compile(r"\b(?:ablation|sensitivity check|stress[- ]test(?:ed|ing)?)\b", re.IGNORECASE),
            re.compile(r"(?:检验假设|测试假设|放松前提|去掉假设|消融实验|前提检验)"),
        ),
    ),
    (
        "matched_comparison",
        (
            re.compile(
                r"\b(?:matched comparison|controlled comparison|control group|same budget|aligned baseline|apples?-to-apples?)\b",
                re.IGNORECASE,
            ),
            re.compile(r"(?:对照实验|同口径比较|匹配对照|控制变量|对齐基线)"),
        ),
    ),
    (
        "level_separation",
        (
            re.compile(
                r"\b(?:levels? of explanation|separat(?:e|ed|ing)\s+(?:the\s+)?(?:claim|mechanism|levels?)|"
                r"mechanistic vs\.?\s+phenomenological|abstraction level)\b",
                re.IGNORECASE,
            ),
            re.compile(r"(?:解释层级|区分层级|分开主张与机制|抽象层级)"),
        ),
    ),
    (
        "boundary_analysis",
        (
            re.compile(
                r"\b(?:boundary cases?|edge cases?|corner cases?|degenerate cases?|limiting cases?|extremal)\b",
                re.IGNORECASE,
            ),
            re.compile(r"(?:边界条件|边界情形|极端情形|退化情形|极限情形)"),
        ),
    ),
    (
        "problem_decomposition",
        (
            re.compile(
                r"\b(?:sub[- ]?lemmas?|decompos(?:e|ed|ing)|factor(?:ed|ing)?\s+the\s+proof|"
                r"intermediate lemmas?|split into cases)\b",
                re.IGNORECASE,
            ),
            re.compile(r"(?:子引理|拆解证明|拆分子问题|分情形讨论|中间引理)"),
        ),
    ),
)

_TECHNIQUES = tuple(key for key, _ in _TECHNIQUE_DEFS)
_TECHNIQUE_SET = set(_TECHNIQUES)

_AMBIGUOUS_CUES = (
    re.compile(
        r"\b(?:maybe|perhaps|not sure|might be|unclear|vaguely|passing mention|possibly|unsure)\b", re.IGNORECASE
    ),
    re.compile(r"(?:也许|可能只是|不确定|说不清|顺便提一下|不太确定)"),
)
_EVALUATE_CUES = (
    re.compile(
        r"\b(?:evaluat(?:e|ed|ing)|assess(?:ed|ing)?|review(?:ed|ing)?|reject(?:ed|ing)?|accept(?:ed|ing)?|"
        r"critiqu(?:e|ed|ing)|compar(?:e|ed|ing)|audit(?:ed|ing)?|return(?:ed|ing)?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:评估|审阅|审查|核查|对比|退回|批准|驳回|复核)"),
)
_APPLY_CUES = (
    re.compile(
        r"\b(?:tested|checked|constructed|built|ran|executed|applied|tried|verified|proved|found|showed|designed|isolated)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:构造了|测试了|验证了|执行了|应用了|设计了|跑了|检查了|找到了|证明了|拆解了)"),
)
_OUTCOME_CUES = (
    re.compile(
        r"\b(?:found|proved|verified|failed|rejected|confirmed|ruled out|narrowed|resolved|passed|"
        r"refuted|succeeded|held|broke|holds)\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:找到了|证出了|通过了|失败了|排除了|证实了|证伪了|确认了|成立|不成立|收敛)"),
)

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS method_review_settings (
        workspace_id TEXT PRIMARY KEY,
        period TEXT NOT NULL DEFAULT '90d' CHECK (period IN ('7d', '30d', '90d', 'all')),
        included_sources TEXT NOT NULL DEFAULT '["conversation","note","decision","artifact"]',
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS method_example_overrides (
        workspace_id TEXT NOT NULL,
        example_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        technique TEXT,
        engagement TEXT,
        summary TEXT,
        researcher_contribution TEXT,
        ai_contribution TEXT,
        outcome TEXT,
        outcome_supported INTEGER CHECK (outcome_supported IS NULL OR outcome_supported IN (0, 1)),
        researcher_note TEXT,
        removed INTEGER NOT NULL DEFAULT 0 CHECK (removed IN (0, 1)),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, example_id)
    );
    CREATE INDEX IF NOT EXISTS method_example_overrides_ws_idx
        ON method_example_overrides (workspace_id, updated_at DESC);
"""


class ResearchMethodError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "research-methods.sqlite3"


def _canvas_file():
    return settings_directory() / "project-canvas.sqlite3"


def _now_utc(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return _parse_iso(now)


def _now_iso(now=None):
    return _now_utc(now).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid timestamp")
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_iso(value):
    if value is None:
        return _now_iso()
    try:
        return _parse_iso(value).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return _now_iso()


def _text(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    value.encode("utf-8")
    allowed = "\t\r\n" if multiline else ""
    if any((ord(ch) < 32 or 127 <= ord(ch) < 160) and ch not in allowed for ch in value):
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _excerpt(text, limit=260):
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def _detect_techniques(text):
    if not text:
        return []
    found = []
    for key, patterns in _TECHNIQUE_DEFS:
        if any(pattern.search(text) for pattern in patterns):
            found.append(key)
    return found


def _has_any(text, patterns):
    return bool(text) and any(pattern.search(text) for pattern in patterns)


def _stable_example_id(source_kind, source_id, technique):
    digest = hashlib.sha256(f"{source_kind}:{source_id}:{technique}".encode()).hexdigest()[:16]
    return f"mth-{digest}"


def _extract_outcome_sentence(text):
    if not text:
        return ""
    for part in re.split(r"(?<=[.!?。！？])\s+|\n+", text.strip()):
        part = part.strip()
        if part and _has_any(part, _OUTCOME_CUES):
            return _excerpt(part, 200)
    return ""


def _parse_sources_list(raw):
    if not isinstance(raw, list) or not raw:
        raise ValueError
    result = []
    for item in raw:
        if not isinstance(item, str) or item not in _SOURCE_KIND_SET:
            raise ValueError
        if item not in result:
            result.append(item)
    return result


def _parse_revision(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= _MAX_REVISION:
        raise ValueError
    return value


def _example_href(source_kind, source_id, claim_id):
    if source_kind == "conversation":
        return f"#chat/{source_id}" if source_id else "#chat"
    if source_kind == "decision":
        return f"#claims/{claim_id}" if claim_id else "#review/decisions"
    if source_kind == "artifact":
        return f"#work/evidence/{source_id}" if source_id else "#work"
    if claim_id:
        return f"#claims/{claim_id}"
    return "#map"


class ResearchMethods:
    """Workspace-scoped review of research techniques and reasoning methods."""

    def __init__(self, workspace):
        self._workspace = workspace
        self._workspace_id = str(paths.workspace_id(workspace))

    @property
    def workspace_id(self):
        return self._workspace_id

    @contextmanager
    def _database(self):
        try:
            with private_database(_settings_file(), write=False) as db:
                if db is not None:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
                yield db
        except (OSError, sqlite3.Error, LibraryError):
            raise ResearchMethodError("research_methods.unavailable") from None

    @contextmanager
    def _write_database(self):
        try:
            with private_database(_settings_file(), write=True) as db:
                if db is None:
                    raise ResearchMethodError("research_methods.unavailable")
                db.row_factory = sqlite3.Row
                db.executescript(_SCHEMA)
                yield db
        except ResearchMethodError:
            raise
        except (OSError, sqlite3.Error, LibraryError):
            raise ResearchMethodError("research_methods.unavailable") from None

    def _load_settings_and_overrides(self):
        period = "90d"
        included_sources = list(_SOURCE_KINDS)
        overrides = {}
        with self._database() as db:
            if db is None:
                return period, included_sources, overrides
            if has_table(db, "method_review_settings"):
                row = db.execute(
                    """
                    SELECT period, included_sources
                    FROM method_review_settings
                    WHERE workspace_id = ?
                    """,
                    (self._workspace_id,),
                ).fetchone()
                if row is not None:
                    if row["period"] in _PERIODS:
                        period = row["period"]
                    try:
                        parsed = json.loads(row["included_sources"])
                        included_sources = _parse_sources_list(parsed)
                    except (ValueError, TypeError, json.JSONDecodeError):
                        included_sources = list(_SOURCE_KINDS)
            if has_table(db, "method_example_overrides"):
                rows = db.execute(
                    """
                    SELECT example_id, revision, technique, engagement, summary,
                           researcher_contribution, ai_contribution, outcome,
                           outcome_supported, researcher_note, removed, updated_at
                    FROM method_example_overrides
                    WHERE workspace_id = ?
                    """,
                    (self._workspace_id,),
                ).fetchall()
                for row in rows:
                    overrides[row["example_id"]] = dict(row)
        return period, included_sources, overrides

    def save_scope(self, document):
        if not isinstance(document, dict) or not set(document).issubset({"period", "included_sources"}):
            raise ResearchMethodError("research_methods.invalid")
        try:
            period = document.get("period", "90d")
            if not isinstance(period, str) or period not in _PERIODS:
                raise ValueError
            included_sources = _parse_sources_list(document.get("included_sources", list(_SOURCE_KINDS)))
        except ValueError:
            raise ResearchMethodError("research_methods.invalid") from None
        now = _now_iso()
        with self._write_database() as db:
            db.execute(
                """
                INSERT INTO method_review_settings (workspace_id, period, included_sources, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(workspace_id) DO UPDATE SET
                    period = excluded.period,
                    included_sources = excluded.included_sources,
                    updated_at = excluded.updated_at
                """,
                (self._workspace_id, period, json.dumps(included_sources), now),
            )
        return {
            "workspace_id": self._workspace_id,
            "period": period,
            "included_sources": included_sources,
            "updated_at": now,
        }

    def save_override(self, document):
        allowed = {
            "example_id",
            "revision",
            "technique",
            "engagement",
            "summary",
            "researcher_contribution",
            "ai_contribution",
            "outcome",
            "outcome_supported",
            "researcher_note",
        }
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise ResearchMethodError("research_methods.invalid")
        try:
            example_id = _text(document.get("example_id"), 80, required=True)
            if not re.fullmatch(r"[A-Za-z0-9._:-]{3,80}", example_id):
                raise ValueError
            expected_rev = _parse_revision(document.get("revision"))
            technique = document.get("technique")
            if technique is not None and (not isinstance(technique, str) or technique not in _TECHNIQUE_SET):
                raise ValueError
            engagement = document.get("engagement")
            if engagement is not None and (not isinstance(engagement, str) or engagement not in _ENGAGEMENTS):
                raise ValueError
            summary = (
                _text(document["summary"], 400, required=True, multiline=True)
                if "summary" in document and document["summary"] is not None
                else None
            )
            researcher_contribution = (
                _text(document["researcher_contribution"], 400, multiline=True)
                if "researcher_contribution" in document and document["researcher_contribution"] is not None
                else None
            )
            ai_contribution = (
                _text(document["ai_contribution"], 400, multiline=True)
                if "ai_contribution" in document and document["ai_contribution"] is not None
                else None
            )
            outcome = (
                _text(document["outcome"], 300, multiline=True)
                if "outcome" in document and document["outcome"] is not None
                else None
            )
            outcome_supported = document.get("outcome_supported")
            if outcome_supported is not None and not isinstance(outcome_supported, bool):
                raise ValueError
            researcher_note = (
                _text(document["researcher_note"], 500, multiline=True)
                if "researcher_note" in document and document["researcher_note"] is not None
                else None
            )
        except ValueError:
            raise ResearchMethodError("research_methods.invalid") from None

        now = _now_iso()
        with self._write_database() as db:
            existing = db.execute(
                """
                SELECT revision, technique, engagement, summary, researcher_contribution,
                       ai_contribution, outcome, outcome_supported, researcher_note, removed
                FROM method_example_overrides
                WHERE workspace_id = ? AND example_id = ?
                """,
                (self._workspace_id, example_id),
            ).fetchone()
            if existing is None:
                if expected_rev is not None:
                    raise ResearchMethodError("research_methods.conflict")
                revision = 1
                removed = 0
                db.execute(
                    """
                    INSERT INTO method_example_overrides (
                        workspace_id, example_id, revision, technique, engagement, summary,
                        researcher_contribution, ai_contribution, outcome, outcome_supported,
                        researcher_note, removed, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        self._workspace_id,
                        example_id,
                        revision,
                        technique,
                        engagement,
                        summary,
                        researcher_contribution,
                        ai_contribution,
                        outcome,
                        None if outcome_supported is None else int(outcome_supported),
                        researcher_note,
                        now,
                    ),
                )
            else:
                if expected_rev is not None and existing["revision"] != expected_rev:
                    raise ResearchMethodError("research_methods.conflict")
                revision = existing["revision"] + 1
                removed = existing["removed"]
                db.execute(
                    """
                    UPDATE method_example_overrides
                    SET revision = ?,
                        technique = COALESCE(?, technique),
                        engagement = COALESCE(?, engagement),
                        summary = COALESCE(?, summary),
                        researcher_contribution = COALESCE(?, researcher_contribution),
                        ai_contribution = COALESCE(?, ai_contribution),
                        outcome = COALESCE(?, outcome),
                        outcome_supported = COALESCE(?, outcome_supported),
                        researcher_note = COALESCE(?, researcher_note),
                        updated_at = ?
                    WHERE workspace_id = ? AND example_id = ?
                    """,
                    (
                        revision,
                        technique,
                        engagement,
                        summary,
                        researcher_contribution,
                        ai_contribution,
                        outcome,
                        None if outcome_supported is None else int(outcome_supported),
                        researcher_note,
                        now,
                        self._workspace_id,
                        example_id,
                    ),
                )
            row = db.execute(
                """
                SELECT example_id, revision, technique, engagement, summary,
                       researcher_contribution, ai_contribution, outcome,
                       outcome_supported, researcher_note, removed, updated_at
                FROM method_example_overrides
                WHERE workspace_id = ? AND example_id = ?
                """,
                (self._workspace_id, example_id),
            ).fetchone()
        return {"override": self._override_dict(row)}

    def set_removed(self, document):
        if not isinstance(document, dict) or not set(document).issubset({"example_id", "removed", "revision"}):
            raise ResearchMethodError("research_methods.invalid")
        try:
            example_id = _text(document.get("example_id"), 80, required=True)
            if not re.fullmatch(r"[A-Za-z0-9._:-]{3,80}", example_id):
                raise ValueError
            removed = document.get("removed")
            if not isinstance(removed, bool):
                raise ValueError
            expected_rev = _parse_revision(document.get("revision"))
        except ValueError:
            raise ResearchMethodError("research_methods.invalid") from None

        now = _now_iso()
        with self._write_database() as db:
            existing = db.execute(
                """
                SELECT revision
                FROM method_example_overrides
                WHERE workspace_id = ? AND example_id = ?
                """,
                (self._workspace_id, example_id),
            ).fetchone()
            if existing is None:
                if expected_rev is not None:
                    raise ResearchMethodError("research_methods.conflict")
                db.execute(
                    """
                    INSERT INTO method_example_overrides (
                        workspace_id, example_id, revision, removed, updated_at
                    ) VALUES (?, ?, 1, ?, ?)
                    """,
                    (self._workspace_id, example_id, int(removed), now),
                )
            else:
                if expected_rev is not None and existing["revision"] != expected_rev:
                    raise ResearchMethodError("research_methods.conflict")
                db.execute(
                    """
                    UPDATE method_example_overrides
                    SET revision = revision + 1, removed = ?, updated_at = ?
                    WHERE workspace_id = ? AND example_id = ?
                    """,
                    (int(removed), now, self._workspace_id, example_id),
                )
            row = db.execute(
                """
                SELECT example_id, revision, technique, engagement, summary,
                       researcher_contribution, ai_contribution, outcome,
                       outcome_supported, researcher_note, removed, updated_at
                FROM method_example_overrides
                WHERE workspace_id = ? AND example_id = ?
                """,
                (self._workspace_id, example_id),
            ).fetchone()
        return {"override": self._override_dict(row)}

    @staticmethod
    def _override_dict(row):
        return {
            "example_id": row["example_id"],
            "revision": row["revision"],
            "technique": row["technique"],
            "engagement": row["engagement"],
            "summary": row["summary"],
            "researcher_contribution": row["researcher_contribution"],
            "ai_contribution": row["ai_contribution"],
            "outcome": row["outcome"],
            "outcome_supported": None if row["outcome_supported"] is None else bool(row["outcome_supported"]),
            "researcher_note": row["researcher_note"],
            "removed": bool(row["removed"]),
            "updated_at": row["updated_at"],
        }

    def _read_active_claims(self, store):
        if store is None:
            return []
        try:
            (installed,) = store.query("human", "SELECT to_regclass('rm.claims') IS NOT NULL AS installed")
            if not installed["installed"]:
                return []
            rows = store.query(
                "human",
                """
                SELECT id::text AS id, title, status::text AS status
                FROM rm.claims
                WHERE status::text NOT IN ('archived', 'superseded')
                ORDER BY updated_at DESC NULLS LAST, id
                LIMIT 20
                """,
            )
            return [dict(row) for row in rows]
        except Exception:
            return []

    def _extract_conversations(self, store):
        if store is None:
            return [], 0
        try:
            (installed,) = store.query(
                "human",
                "SELECT to_regclass('rm.visible_conversation_turns') IS NOT NULL AS installed",
            )
            if not installed["installed"]:
                return [], 0
            rows = store.query(
                "human",
                """
                SELECT turn.id::text AS turn_id,
                       turn.thread_id::text AS thread_id,
                       t.title AS thread_title,
                       t.claim_id::text AS claim_id,
                       turn.position,
                       turn.text,
                       turn.reply,
                       turn.accepted_at,
                       turn.finished_at
                FROM rm.visible_conversation_turns turn
                JOIN rm.visible_conversation_threads t ON t.id = turn.thread_id
                ORDER BY turn.thread_id, turn.position ASC
                LIMIT 300
                """,
            )
        except Exception:
            return [], 0

        by_thread: dict[str, list[dict]] = {}
        for row in rows:
            by_thread.setdefault(str(row["thread_id"]), []).append(dict(row))

        examples = []
        for thread_id, turns in by_thread.items():
            # Track which techniques the researcher engages with at or after each position.
            researcher_positions: dict[str, list[int]] = {}
            for turn in turns:
                pos = int(turn.get("position") or 0)
                for tech in _detect_techniques(turn.get("text") or ""):
                    researcher_positions.setdefault(tech, []).append(pos)

            for turn in turns:
                turn_id = str(turn["turn_id"])
                pos = int(turn.get("position") or 0)
                text = (turn.get("text") or "").strip()
                reply = (turn.get("reply") or "").strip()
                thread_title = (turn.get("thread_title") or "Untitled conversation").strip()
                claim_id = str(turn["claim_id"]) if turn.get("claim_id") else None
                occurred_at = _format_iso(turn.get("finished_at") or turn.get("accepted_at"))

                researcher_techs = _detect_techniques(text)
                reply_techs = _detect_techniques(reply)

                for tech in researcher_techs:
                    ambiguous = (
                        _has_any(text, _AMBIGUOUS_CUES)
                        and not _has_any(text, _APPLY_CUES)
                        and not _has_any(text, _EVALUATE_CUES)
                    )
                    if ambiguous:
                        engagement = "ambiguous"
                    elif _has_any(text, _EVALUATE_CUES):
                        engagement = "evaluated"
                    else:
                        engagement = "applied"
                    outcome = _extract_outcome_sentence(text) or _extract_outcome_sentence(reply)
                    ai_contrib = _excerpt(reply, 200) if reply and tech in reply_techs else ""
                    examples.append(
                        {
                            "id": _stable_example_id("conversation", turn_id, tech),
                            "technique": tech,
                            "engagement": engagement,
                            "occurred_at": occurred_at,
                            "context_id": claim_id or f"thread:{thread_id}",
                            "context_label": thread_title,
                            "claim_id": claim_id,
                            "source_kind": "conversation",
                            "source_id": thread_id,
                            "source_href": _example_href("conversation", thread_id, claim_id),
                            "source_excerpt": _excerpt(text, 260),
                            "summary": _excerpt(text, 180),
                            "researcher_contribution": _excerpt(text, 220),
                            "ai_contribution": ai_contrib,
                            "outcome": outcome,
                            "outcome_supported": bool(outcome),
                        }
                    )

                for tech in reply_techs:
                    if tech in researcher_techs:
                        continue
                    later = [p for p in researcher_positions.get(tech, []) if p > pos]
                    if later:
                        # Researcher adopted or evaluated this technique in a later turn of the same thread.
                        continue
                    examples.append(
                        {
                            "id": _stable_example_id("conversation", f"{turn_id}:ai", tech),
                            "technique": tech,
                            "engagement": "suggested_only",
                            "occurred_at": occurred_at,
                            "context_id": claim_id or f"thread:{thread_id}",
                            "context_label": thread_title,
                            "claim_id": claim_id,
                            "source_kind": "conversation",
                            "source_id": thread_id,
                            "source_href": _example_href("conversation", thread_id, claim_id),
                            "source_excerpt": _excerpt(reply, 260),
                            "summary": _excerpt(reply, 180),
                            "researcher_contribution": "",
                            "ai_contribution": _excerpt(reply, 220),
                            "outcome": "",
                            "outcome_supported": False,
                        }
                    )
        return examples, len(rows)

    def _extract_notes(self):
        try:
            with private_database(_canvas_file(), write=False) as db:
                if db is None or not has_table(db, "canvas_ideas"):
                    return [], 0
                db.row_factory = sqlite3.Row
                rows = db.execute(
                    """
                    SELECT id, title, note, relation, anchor_claim_id, updated_at
                    FROM canvas_ideas
                    WHERE workspace_id = ? AND archived = 0
                    ORDER BY updated_at DESC
                    LIMIT 200
                    """,
                    (self._workspace_id,),
                ).fetchall()
        except (OSError, sqlite3.Error, LibraryError):
            return [], 0

        examples = []
        for row in rows:
            note_id = str(row["id"])
            title = (row["title"] or "").strip()
            body = (row["note"] or "").strip()
            combined = f"{title}. {body}".strip(". ")
            claim_id = str(row["anchor_claim_id"]) if row["anchor_claim_id"] else None
            occurred_at = _format_iso(row["updated_at"])
            for tech in _detect_techniques(combined):
                ambiguous = (
                    _has_any(combined, _AMBIGUOUS_CUES)
                    and not _has_any(combined, _APPLY_CUES)
                    and not _has_any(combined, _EVALUATE_CUES)
                )
                if ambiguous:
                    engagement = "ambiguous"
                elif _has_any(combined, _EVALUATE_CUES):
                    engagement = "evaluated"
                else:
                    engagement = "applied"
                outcome = _extract_outcome_sentence(body or title)
                examples.append(
                    {
                        "id": _stable_example_id("note", note_id, tech),
                        "technique": tech,
                        "engagement": engagement,
                        "occurred_at": occurred_at,
                        "context_id": claim_id or f"note:{note_id}",
                        "context_label": title or "Research note",
                        "claim_id": claim_id,
                        "source_kind": "note",
                        "source_id": note_id,
                        "source_href": _example_href("note", note_id, claim_id),
                        "source_excerpt": _excerpt(combined, 260),
                        "summary": _excerpt(combined, 180),
                        "researcher_contribution": _excerpt(combined, 220),
                        "ai_contribution": "",
                        "outcome": outcome,
                        "outcome_supported": bool(outcome),
                    }
                )
        return examples, len(rows)

    def _extract_decisions(self, store):
        if store is None:
            return [], 0
        try:
            (installed,) = store.query("human", "SELECT to_regclass('rm.decisions') IS NOT NULL AS installed")
            if not installed["installed"]:
                return [], 0
            rows = store.query(
                "human",
                """
                SELECT d.id::text AS id,
                       d.claim_id::text AS claim_id,
                       c.title AS claim_title,
                       d.action::text AS action,
                       d.decided_by::text AS decided_by,
                       d.reason,
                       d.decided_at
                FROM rm.decisions d
                JOIN rm.claims c ON c.id = d.claim_id
                WHERE d.reason IS NOT NULL AND btrim(d.reason) <> ''
                ORDER BY d.decided_at DESC
                LIMIT 200
                """,
            )
        except Exception:
            return [], 0

        examples = []
        for row in rows:
            dec_id = str(row["id"])
            reason = (row["reason"] or "").strip()
            action = (row["action"] or "").strip()
            decided_by = (row["decided_by"] or "human").strip()
            claim_id = str(row["claim_id"]) if row.get("claim_id") else None
            claim_title = (row.get("claim_title") or "Claim review").strip()
            occurred_at = _format_iso(row.get("decided_at"))
            for tech in _detect_techniques(reason):
                is_human = decided_by == "human"
                ambiguous = (
                    _has_any(reason, _AMBIGUOUS_CUES)
                    and not _has_any(reason, _EVALUATE_CUES)
                    and not _has_any(reason, _APPLY_CUES)
                )
                if not is_human:
                    engagement = "suggested_only"
                elif ambiguous:
                    engagement = "ambiguous"
                else:
                    engagement = "evaluated"
                outcome = f"{action}: {_excerpt(reason, 180)}" if action else _excerpt(reason, 180)
                examples.append(
                    {
                        "id": _stable_example_id("decision", dec_id, tech),
                        "technique": tech,
                        "engagement": engagement,
                        "occurred_at": occurred_at,
                        "context_id": claim_id or f"decision:{dec_id}",
                        "context_label": claim_title,
                        "claim_id": claim_id,
                        "source_kind": "decision",
                        "source_id": dec_id,
                        "source_href": _example_href("decision", dec_id, claim_id),
                        "source_excerpt": _excerpt(reason, 260),
                        "summary": _excerpt(reason, 180),
                        "researcher_contribution": _excerpt(reason, 220) if is_human else "",
                        "ai_contribution": "" if is_human else _excerpt(reason, 220),
                        "outcome": outcome,
                        "outcome_supported": True,
                    }
                )
        return examples, len(rows)

    def _extract_artifacts(self, store):
        if store is None:
            return [], 0
        try:
            (installed,) = store.query("human", "SELECT to_regclass('rm.evidence') IS NOT NULL AS installed")
            if not installed["installed"]:
                return [], 0
            rows = store.query(
                "human",
                """
                SELECT e.id::text AS id,
                       e.claim_id::text AS claim_id,
                       c.title AS claim_title,
                       e.kind::text AS kind,
                       e.verdict::text AS verdict,
                       e.verifier_name,
                       e.artifact_uri,
                       e.result,
                       e.issued_at
                FROM rm.evidence e
                JOIN rm.claims c ON c.id = e.claim_id
                ORDER BY e.issued_at DESC
                LIMIT 200
                """,
            )
        except Exception:
            return [], 0

        examples = []
        for row in rows:
            ev_id = str(row["id"])
            claim_id = str(row["claim_id"]) if row.get("claim_id") else None
            claim_title = (row.get("claim_title") or "Evidence artifact").strip()
            result_obj = row.get("result") if isinstance(row.get("result"), dict) else {}
            pieces = [
                str(result_obj.get(k) or "")
                for k in ("summary", "notes", "method", "description", "source_declaration", "candidate_theorem")
                if isinstance(result_obj.get(k), str)
            ]
            if row.get("artifact_uri"):
                pieces.append(str(row["artifact_uri"]))
            combined = " ".join(p.strip() for p in pieces if p.strip())
            occurred_at = _format_iso(row.get("issued_at"))
            verdict = (row.get("verdict") or "").strip()
            verifier = (row.get("verifier_name") or "").strip()
            for tech in _detect_techniques(combined):
                ambiguous = _has_any(combined, _AMBIGUOUS_CUES) and not verdict
                engagement = "ambiguous" if ambiguous else "applied"
                outcome = f"{verdict} ({verifier})" if verdict and verifier else verdict
                examples.append(
                    {
                        "id": _stable_example_id("artifact", ev_id, tech),
                        "technique": tech,
                        "engagement": engagement,
                        "occurred_at": occurred_at,
                        "context_id": claim_id or f"artifact:{ev_id}",
                        "context_label": claim_title,
                        "claim_id": claim_id,
                        "source_kind": "artifact",
                        "source_id": ev_id,
                        "source_href": _example_href("artifact", ev_id, claim_id),
                        "source_excerpt": _excerpt(combined, 260),
                        "summary": _excerpt(combined, 180),
                        "researcher_contribution": _excerpt(combined, 220),
                        "ai_contribution": f"Verified via {verifier}" if verifier else "",
                        "outcome": outcome,
                        "outcome_supported": bool(outcome),
                    }
                )
        return examples, len(rows)

    def review(self, store, *, period=None, included_sources=None, include_removed=False, now=None):
        saved_period, saved_sources, overrides = self._load_settings_and_overrides()
        active_period = saved_period if period is None else period
        if active_period not in _PERIODS:
            raise ResearchMethodError("research_methods.invalid")
        if included_sources is None:
            active_sources = saved_sources
        else:
            try:
                active_sources = _parse_sources_list(included_sources)
            except ValueError:
                raise ResearchMethodError("research_methods.invalid") from None

        now_dt = _now_utc(now)
        cutoff = now_dt - timedelta(days=_PERIOD_DAYS[active_period]) if active_period in _PERIOD_DAYS else None
        recent_cutoff = now_dt - timedelta(days=30)

        raw_examples = []
        scanned_counts = {"conversation": 0, "note": 0, "decision": 0, "artifact": 0}
        if "conversation" in active_sources:
            items, count = self._extract_conversations(store)
            raw_examples.extend(items)
            scanned_counts["conversation"] = count
        if "note" in active_sources:
            items, count = self._extract_notes()
            raw_examples.extend(items)
            scanned_counts["note"] = count
        if "decision" in active_sources:
            items, count = self._extract_decisions(store)
            raw_examples.extend(items)
            scanned_counts["decision"] = count
        if "artifact" in active_sources:
            items, count = self._extract_artifacts(store)
            raw_examples.extend(items)
            scanned_counts["artifact"] = count

        filtered = []
        removed_count = 0
        for item in raw_examples:
            occurred_dt = _parse_iso(item["occurred_at"])
            if cutoff is not None and occurred_dt < cutoff:
                continue
            ov = overrides.get(item["id"])
            merged = {
                **item,
                "revision": ov["revision"] if ov else 0,
                "corrected": False,
                "removed": False,
                "researcher_note": "",
            }
            if ov:
                if ov["technique"] is not None:
                    merged["technique"] = ov["technique"]
                    merged["corrected"] = True
                if ov["engagement"] is not None:
                    merged["engagement"] = ov["engagement"]
                    merged["corrected"] = True
                if ov["summary"] is not None:
                    merged["summary"] = ov["summary"]
                    merged["corrected"] = True
                if ov["researcher_contribution"] is not None:
                    merged["researcher_contribution"] = ov["researcher_contribution"]
                    merged["corrected"] = True
                if ov["ai_contribution"] is not None:
                    merged["ai_contribution"] = ov["ai_contribution"]
                    merged["corrected"] = True
                if ov["outcome"] is not None:
                    merged["outcome"] = ov["outcome"]
                    merged["corrected"] = True
                if ov["outcome_supported"] is not None:
                    merged["outcome_supported"] = bool(ov["outcome_supported"])
                    merged["corrected"] = True
                if ov["researcher_note"] is not None:
                    merged["researcher_note"] = ov["researcher_note"]
                    merged["corrected"] = True
                merged["removed"] = bool(ov["removed"])
            if merged["removed"]:
                removed_count += 1
                if not include_removed:
                    continue
            filtered.append(merged)

        filtered.sort(key=lambda entry: (entry["occurred_at"], entry["id"]), reverse=True)
        active_examples = [entry for entry in filtered if not entry["removed"]]

        by_technique: dict[str, list[dict]] = {}
        for entry in active_examples:
            by_technique.setdefault(entry["technique"], []).append(entry)

        summaries = []
        strengths = []
        for tech in _TECHNIQUES:
            entries = by_technique.get(tech, [])
            if not entries:
                continue
            applied_count = sum(1 for e in entries if e["engagement"] == "applied")
            evaluated_count = sum(1 for e in entries if e["engagement"] == "evaluated")
            suggested_only_count = sum(1 for e in entries if e["engagement"] == "suggested_only")
            ambiguous_count = sum(1 for e in entries if e["engagement"] == "ambiguous")
            grounded = [e for e in entries if e["engagement"] in ("applied", "evaluated")]
            contexts = sorted({e["context_id"] for e in grounded})
            all_contexts = sorted({e["context_id"] for e in entries})
            recent_uses = sum(1 for e in grounded if _parse_iso(e["occurred_at"]) >= recent_cutoff)
            last_used_at = entries[0]["occurred_at"]

            if len(grounded) >= 2 and (len(contexts) >= 2 or len(grounded) >= 3):
                status = "observed_strength"
            elif len(grounded) >= 1:
                status = "emerging"
            elif suggested_only_count >= 1:
                status = "suggested_only"
            else:
                status = "insufficient_evidence"

            summary_item = {
                "technique": tech,
                "status": status,
                "total_examples": len(entries),
                "applied_count": applied_count,
                "evaluated_count": evaluated_count,
                "suggested_only_count": suggested_only_count,
                "ambiguous_count": ambiguous_count,
                "distinct_contexts": len(contexts) if grounded else len(all_contexts),
                "recent_uses": recent_uses,
                "last_used_at": last_used_at,
                "example_ids": [e["id"] for e in entries],
            }
            summaries.append(summary_item)
            if status == "observed_strength":
                strengths.append(
                    {
                        "technique": tech,
                        "applied_or_evaluated_count": len(grounded),
                        "distinct_contexts": len(contexts),
                        "recent_uses": recent_uses,
                        "example_ids": [e["id"] for e in grounded],
                    }
                )

        summaries.sort(
            key=lambda s: (
                s["applied_count"] + s["evaluated_count"],
                s["distinct_contexts"],
                s["total_examples"],
                s["last_used_at"],
            ),
            reverse=True,
        )

        # Honest evidence limits
        evidence_limits = []
        excluded_sources = [src for src in _SOURCE_KINDS if src not in active_sources]
        if excluded_sources:
            evidence_limits.append(
                {
                    "code": "narrow_sources",
                    "excluded_sources": excluded_sources,
                    "count": len(excluded_sources),
                }
            )
        if not active_examples:
            evidence_limits.append({"code": "no_records", "excluded_sources": [], "count": 0})
        else:
            ai_only_total = sum(1 for e in active_examples if e["engagement"] == "suggested_only")
            ambiguous_total = sum(1 for e in active_examples if e["engagement"] == "ambiguous")
            grounded_total = sum(1 for e in active_examples if e["engagement"] in ("applied", "evaluated"))
            if ai_only_total:
                evidence_limits.append({"code": "ai_only_suggestions", "excluded_sources": [], "count": ai_only_total})
            if ambiguous_total:
                evidence_limits.append({"code": "ambiguous_examples", "excluded_sources": [], "count": ambiguous_total})
            if not strengths and grounded_total < 2:
                evidence_limits.append(
                    {"code": "insufficient_repeated_evidence", "excluded_sources": [], "count": grounded_total}
                )
        evidence_limits.append({"code": "privacy_boundary", "excluded_sources": [], "count": 0})

        # Practice opportunities grounded in current work
        active_claims = self._read_active_claims(store)
        practice_opportunities = []
        suggested_only_summaries = [s for s in summaries if s["status"] == "suggested_only"]
        for item in suggested_only_summaries[:2]:
            linked = [e for e in by_technique.get(item["technique"], []) if e["engagement"] == "suggested_only"]
            target_example = linked[0] if linked else None
            target_claim = active_claims[0] if active_claims else None
            target_label = (
                target_example["context_label"]
                if target_example is not None
                else (target_claim["title"] if target_claim else "")
            )
            target_href = (
                target_example["source_href"]
                if target_example is not None
                else (f"#claims/{target_claim['id']}" if target_claim else "#map")
            )
            practice_opportunities.append(
                {
                    "technique": item["technique"],
                    "basis": "ai_suggested_untested",
                    "target_label": target_label,
                    "target_href": target_href,
                    "supporting_example_ids": [e["id"] for e in linked],
                }
            )

        if not practice_opportunities and active_claims and (strengths or len(active_examples) >= 2):
            used_techs = {s["technique"] for s in summaries if s["applied_count"] + s["evaluated_count"] > 0}
            for candidate in _TECHNIQUES:
                if candidate not in used_techs:
                    target_claim = active_claims[0]
                    practice_opportunities.append(
                        {
                            "technique": candidate,
                            "basis": "underused_on_active_claim",
                            "target_label": target_claim["title"],
                            "target_href": f"#claims/{target_claim['id']}",
                            "supporting_example_ids": [],
                        }
                    )
                    break

        return {
            "workspace_id": self._workspace_id,
            "period": active_period,
            "included_sources": active_sources,
            "scanned_counts": scanned_counts,
            "removed_count": removed_count,
            "summaries": summaries,
            "strengths": strengths,
            "examples": filtered,
            "evidence_limits": evidence_limits,
            "practice_opportunities": practice_opportunities,
            "privacy_notice": "local_only_requires_approval",
        }
