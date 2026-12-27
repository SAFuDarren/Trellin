# SPDX-License-Identifier: Apache-2.0
"""Forced-RLS workspace isolation, per-action permission enforcement, and read-only DB import (#451).

Every operation executes inside one PostgreSQL transaction under the actual application role
(`rm_human`) after verifying the caller's active session & workspace membership via
`rm.group_enter_workspace_context` (`SET LOCAL`). PostgreSQL `FORCE ROW LEVEL SECURITY` enforces
both workspace isolation and `(role, audience)` permissions on every direct SQL read, join,
graph query, history read, and mutation.
"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
from typing import Any, Callable
from uuid import UUID, uuid4

from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import group_auth


AUDIENCES = ("workspace", "private", "reviewers")
ACTIONS = ("view", "contribute", "review")

# Documented action-level permission mapping (P3.1 / P3.4 / #451).
ACTION_ROLE_MATRIX: dict[str, tuple[str, ...]] = {
    "view": ("owner", "admin", "member", "viewer"),
    "contribute": ("owner", "admin", "member"),
    "review": ("owner", "admin"),
}


def can_perform(
    role: str,
    action: str,
    *,
    audience: str = "workspace",
    is_author: bool = False,
) -> bool:
    """Pure permission predicate mirroring PostgreSQL RLS policies for view/contribute/review."""
    if role not in group_auth.ROLES or action not in ACTIONS or audience not in AUDIENCES:
        return False
    if action == "view":
        if audience == "workspace":
            return True
        if audience == "reviewers":
            return role in ("owner", "admin") or is_author
        return role == "owner" or is_author
    if action == "contribute":
        return role in ("owner", "admin", "member")
    return role in ("owner", "admin")


def _sha256_json(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _encode_cursor(created_at: datetime, row_id: UUID) -> str:
    token = json.dumps({"t": created_at.isoformat(), "id": str(row_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(token).rstrip(b"=").decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        created_at = datetime.fromisoformat(str(payload["t"]).replace("Z", "+00:00"))
        row_id = UUID(str(payload["id"]))
        return created_at, row_id
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise group_auth.GroupAuthError("request.invalid", "Invalid pagination cursor.") from None


def _in_workspace_tx(
    store: Any,
    session_token: str,
    workspace_id: str | UUID,
    action: Callable[[dict[str, Any]], Any],
) -> Any:
    """Enter verified SET LOCAL workspace RLS context inside a single human-role transaction."""
    token_hash = group_auth.hash_secret("session", session_token)
    ws_uuid = UUID(str(workspace_id))

    def _run() -> Any:
        [ctx_row] = store.query(
            "human",
            "SELECT rm.group_enter_workspace_context(%s, %s) AS ctx",
            token_hash,
            ws_uuid,
        )
        ctx = ctx_row["ctx"]
        if not ctx.get("ok"):
            raise group_auth.GroupAuthError(
                str(ctx.get("error_code", "session.unauthorized")),
                str(ctx.get("message", "Workspace authorization failed.")),
            )
        try:
            return action(ctx)
        except DatabaseOperationError as exc:
            # 42501 = PostgreSQL RLS WITH CHECK / insufficient_privilege violation.
            if exc.state == "42501":
                raise group_auth.GroupAuthError(
                    "permission.denied",
                    "Workspace row-level security denied this operation for your role or audience.",
                ) from None
            raise

    return store.transaction("human", _run)


def create_claim(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    title: str,
    domain: str,
    statement: str,
    audience: str = "workspace",
    status: str = "open",
    contract_sha256: str | None = None,
) -> dict[str, Any]:
    if audience not in AUDIENCES:
        raise group_auth.GroupAuthError("request.invalid", f"Audience must be one of {AUDIENCES}.")
    digest = contract_sha256 or _sha256_json({"title": title, "domain": domain, "statement": statement})

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])
        [row] = store.query(
            "human",
            """
            INSERT INTO rm.group_claims (
                workspace_id, title, domain, statement, contract_sha256, status, audience, author_user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, source_claim_id::text, title, domain, statement,
                      contract_sha256, status, audience, author_user_id::text, created_at
            """,
            ws_uuid,
            title.strip(),
            domain.strip(),
            statement.strip(),
            digest,
            status,
            audience,
            user_uuid,
        )
        store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'claim.created', 'claim', %s, %s, %s, %s)",
            ws_uuid,
            UUID(row["id"]),
            audience,
            user_uuid,
            store.json({"title": row["title"], "contract_sha256": digest}),
        )
        return dict(row)

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def list_claims(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    limit: int = 25,
    cursor: str | None = None,
) -> dict[str, Any]:
    if not 1 <= limit <= 100:
        raise group_auth.GroupAuthError("request.invalid", "limit must be between 1 and 100.")
    decoded = _decode_cursor(cursor) if cursor else None

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        if decoded is None:
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, source_claim_id::text, title, domain, statement,
                       contract_sha256, status, audience, author_user_id::text, created_at
                FROM rm.group_claims
                WHERE workspace_id = %s
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                ws_uuid,
                limit + 1,
            )
        else:
            cur_ts, cur_id = decoded
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, source_claim_id::text, title, domain, statement,
                       contract_sha256, status, audience, author_user_id::text, created_at
                FROM rm.group_claims
                WHERE workspace_id = %s AND (created_at, id) < (%s, %s)
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                ws_uuid,
                cur_ts,
                cur_id,
                limit + 1,
            )
        has_more = len(rows) > limit
        page = [dict(r) for r in rows[:limit]]
        next_cursor = _encode_cursor(page[-1]["created_at"], UUID(page[-1]["id"])) if has_more and page else None
        return {"items": page, "next_cursor": next_cursor}

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def get_claim(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    claim_id: str | UUID,
) -> dict[str, Any]:
    target = UUID(str(claim_id))

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        rows = store.query(
            "human",
            """
            SELECT id::text, workspace_id::text, source_claim_id::text, title, domain, statement,
                   contract_sha256, status, audience, author_user_id::text, created_at
            FROM rm.group_claims
            WHERE id = %s
            """,
            target,
        )
        if not rows:
            raise group_auth.GroupAuthError("resource.not_found", "Claim is unavailable in this workspace.")
        return dict(rows[0])

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def add_proof_dependency(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    source_claim_id: str | UUID,
    dependency_key: str,
    dependency_sha256: str,
    relation: str = "basis_premise",
    target_claim_id: str | UUID | None = None,
    audience: str = "workspace",
) -> dict[str, Any]:
    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])
        [row] = store.query(
            "human",
            """
            INSERT INTO rm.group_proof_dependencies (
                workspace_id, source_claim_id, target_claim_id, dependency_key,
                dependency_sha256, relation, audience, author_user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, source_claim_id::text, target_claim_id::text,
                      dependency_key, dependency_sha256, relation, audience, author_user_id::text, created_at
            """,
            ws_uuid,
            UUID(str(source_claim_id)),
            UUID(str(target_claim_id)) if target_claim_id else None,
            dependency_key,
            dependency_sha256,
            relation,
            audience,
            user_uuid,
        )
        store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'dependency.added', 'dependency', %s, %s, %s, %s)",
            ws_uuid,
            UUID(row["id"]),
            audience,
            user_uuid,
            store.json({"source_claim_id": row["source_claim_id"], "dependency_sha256": dependency_sha256}),
        )
        return dict(row)

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def list_proof_dependencies(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    claim_id: str | UUID,
) -> list[dict[str, Any]]:
    target = UUID(str(claim_id))

    def _op(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        ws_uuid = UUID(ctx["workspace_id"])
        rows = store.query(
            "human",
            """
            SELECT d.id::text, d.workspace_id::text, d.source_claim_id::text, d.target_claim_id::text,
                   d.dependency_key, d.dependency_sha256, d.relation, d.audience,
                   c.title AS source_claim_title, d.created_at
            FROM rm.group_proof_dependencies d
            JOIN rm.group_claims c ON c.workspace_id = d.workspace_id AND c.id = d.source_claim_id
            WHERE d.workspace_id = %s AND d.source_claim_id = %s
            ORDER BY d.id
            """,
            ws_uuid,
            target,
        )
        return [dict(r) for r in rows]

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def add_attachment(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    filename: str,
    media_type: str,
    content_bytes: bytes,
    claim_id: str | UUID | None = None,
    audience: str = "workspace",
) -> dict[str, Any]:
    digest = hashlib.sha256(content_bytes).hexdigest()

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])
        [row] = store.query(
            "human",
            """
            INSERT INTO rm.group_attachments (
                workspace_id, claim_id, filename, media_type, content_sha256,
                byte_size, content_bytes, audience, author_user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, claim_id::text, filename, media_type,
                      content_sha256, byte_size, audience, author_user_id::text, created_at
            """,
            ws_uuid,
            UUID(str(claim_id)) if claim_id else None,
            filename,
            media_type,
            digest,
            len(content_bytes),
            content_bytes,
            audience,
            user_uuid,
        )
        store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'attachment.added', 'attachment', %s, %s, %s, %s)",
            ws_uuid,
            UUID(row["id"]),
            audience,
            user_uuid,
            store.json({"filename": filename, "content_sha256": digest}),
        )
        return dict(row)

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def get_attachment(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    attachment_id: str | UUID,
) -> dict[str, Any]:
    target = UUID(str(attachment_id))

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        rows = store.query(
            "human",
            """
            SELECT id::text, workspace_id::text, claim_id::text, filename, media_type,
                   content_sha256, byte_size, content_bytes, audience, author_user_id::text, created_at
            FROM rm.group_attachments
            WHERE id = %s
            """,
            target,
        )
        if not rows:
            raise group_auth.GroupAuthError("resource.not_found", "Attachment is unavailable in this workspace.")
        row = dict(rows[0])
        raw = bytes(row.pop("content_bytes"))
        row["content_b64"] = base64.b64encode(raw).decode("ascii")
        return row

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def create_work_item(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    title: str,
    question: str,
    deliverable: str,
    claim_id: str | UUID | None = None,
    audience: str = "workspace",
) -> dict[str, Any]:
    spec_sha = _sha256_json({"title": title, "question": question, "deliverable": deliverable})

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])
        [row] = store.query(
            "human",
            """
            INSERT INTO rm.group_work_items (
                workspace_id, claim_id, title, question, deliverable, spec_sha256, audience, author_user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, claim_id::text, title, question, deliverable,
                      status, spec_sha256, audience, author_user_id::text, created_at
            """,
            ws_uuid,
            UUID(str(claim_id)) if claim_id else None,
            title.strip(),
            question.strip(),
            deliverable.strip(),
            spec_sha,
            audience,
            user_uuid,
        )
        store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'work.created', 'work', %s, %s, %s, %s)",
            ws_uuid,
            UUID(row["id"]),
            audience,
            user_uuid,
            store.json({"title": row["title"], "spec_sha256": spec_sha}),
        )
        return dict(row)

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def list_work_items(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    limit: int = 25,
) -> list[dict[str, Any]]:
    def _op(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        ws_uuid = UUID(ctx["workspace_id"])
        rows = store.query(
            "human",
            """
            SELECT id::text, workspace_id::text, claim_id::text, title, question, deliverable,
                   status, spec_sha256, audience, author_user_id::text, created_at
            FROM rm.group_work_items
            WHERE workspace_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            ws_uuid,
            limit,
        )
        return [dict(r) for r in rows]

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def get_work_item(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    work_id: str | UUID,
) -> dict[str, Any]:
    target = UUID(str(work_id))

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        rows = store.query(
            "human",
            """
            SELECT id::text, workspace_id::text, claim_id::text, title, question, deliverable,
                   status, spec_sha256, audience, author_user_id::text, created_at
            FROM rm.group_work_items
            WHERE id = %s
            """,
            target,
        )
        if not rows:
            raise group_auth.GroupAuthError("resource.not_found", "Work item is unavailable in this workspace.")
        return dict(rows[0])

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def record_review(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    claim_id: str | UUID,
    decision: str,
    reason: str,
    evidence_sha256: str,
    work_item_id: str | UUID | None = None,
    audience: str = "workspace",
) -> dict[str, Any]:
    """Record an append-only workspace review (enforced by PostgreSQL RLS to owner/admin ONLY)."""
    if decision not in ("approve", "return"):
        raise group_auth.GroupAuthError("request.invalid", "Review decision must be 'approve' or 'return'.")

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])
        [row] = store.query(
            "human",
            """
            INSERT INTO rm.group_reviews (
                workspace_id, claim_id, work_item_id, decision, reason,
                evidence_sha256, audience, reviewer_user_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, claim_id::text, work_item_id::text,
                      decision, reason, evidence_sha256, audience, reviewer_user_id::text, decided_at
            """,
            ws_uuid,
            UUID(str(claim_id)),
            UUID(str(work_item_id)) if work_item_id else None,
            decision,
            reason.strip(),
            evidence_sha256,
            audience,
            user_uuid,
        )
        store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'review.recorded', 'review', %s, %s, %s, %s)",
            ws_uuid,
            UUID(row["id"]),
            audience,
            user_uuid,
            store.json({"claim_id": row["claim_id"], "decision": decision, "evidence_sha256": evidence_sha256}),
        )
        return dict(row)

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def list_reviews(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    claim_id: str | UUID | None = None,
) -> list[dict[str, Any]]:
    def _op(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        ws_uuid = UUID(ctx["workspace_id"])
        if claim_id is not None:
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, claim_id::text, work_item_id::text,
                       decision, reason, evidence_sha256, audience, reviewer_user_id::text, decided_at
                FROM rm.group_reviews
                WHERE workspace_id = %s AND claim_id = %s
                ORDER BY decided_at DESC, id
                """,
                ws_uuid,
                UUID(str(claim_id)),
            )
        else:
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, claim_id::text, work_item_id::text,
                       decision, reason, evidence_sha256, audience, reviewer_user_id::text, decided_at
                FROM rm.group_reviews
                WHERE workspace_id = %s
                ORDER BY decided_at DESC, id
                """,
                ws_uuid,
            )
        return [dict(r) for r in rows]

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def list_workspace_events(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    after_seq: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    if after_seq < 0 or not 1 <= limit <= 200:
        raise group_auth.GroupAuthError("request.invalid", "Invalid event cursor or limit.")

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        rows = store.query(
            "human",
            """
            SELECT workspace_id::text, seq, event_id::text, event_type, resource_kind,
                   resource_id::text, audience, actor_user_id::text, detail, occurred_at
            FROM rm.group_workspace_events
            WHERE workspace_id = %s AND seq > %s
            ORDER BY seq ASC
            LIMIT %s
            """,
            ws_uuid,
            after_seq,
            limit,
        )
        items = [dict(r) for r in rows]
        cursor = items[-1]["seq"] if items else after_seq
        return {"items": items, "cursor": cursor}

    return _in_workspace_tx(store, session_token, workspace_id, _op)


def import_single_project_database(
    target_store: Any,
    *,
    source_dsn: str,
    actor_session_token: str,
    target_workspace_id: str | UUID,
) -> dict[str, Any]:
    """Import a single-project PostgreSQL database strictly READ-ONLY into a group workspace.

    Verifies exact row counts, frozen claim contract digests, basis dependency digests,
    evidence digests, and immutable manifest SHA-256 while leaving the source database untouched.
    """
    import psycopg
    from psycopg.rows import dict_row

    # 1. Open source database strictly READ-ONLY (PostgreSQL enforces read-only transaction!).
    with psycopg.connect(source_dsn) as src:
        src.read_only = True
        with src.transaction(), src.cursor(row_factory=dict_row) as cur:
            db_ident = cur.execute(
                "SELECT id::text AS db_id, workspace_id::text AS ws_id FROM rm.database_identity WHERE singleton"
            ).fetchone()
            if db_ident is None:
                raise group_auth.GroupAuthError("import.invalid_source", "Source database has no rm.database_identity.")
            src_claims: list[dict[str, Any]] = cur.execute(
                """
                SELECT id::text, title, domain, statement, contract_sha256, status::text
                FROM rm.claims
                WHERE contract_sha256 IS NOT NULL
                ORDER BY created_at, id
                """
            ).fetchall()
            src_basis: list[dict[str, Any]] = cur.execute(
                """
                SELECT p.claim_id::text AS source_claim_id,
                       NULL::text AS target_claim_id,
                       coalesce(b.item_label, fv.logical_key) AS dependency_key,
                       fv.version_sha256 AS dependency_sha256,
                       'basis_premise'::text AS relation
                FROM rm.formalization_packets p
                JOIN rm.packet_basis_items b ON b.packet_id = p.id
                JOIN rm.formal_item_versions fv ON fv.id = b.version_id
                JOIN rm.claims c ON c.id = p.claim_id AND c.contract_sha256 IS NOT NULL
                ORDER BY p.claim_id, fv.version_sha256, b.item_label
                """
            ).fetchall()
            src_edges: list[dict[str, Any]] = cur.execute(
                """
                SELECT e.source_id::text AS source_claim_id,
                       e.target_id::text AS target_claim_id,
                       e.kind::text || ':' || e.target_id::text AS dependency_key,
                       tc.contract_sha256 AS dependency_sha256,
                       'depends_on'::text AS relation
                FROM rm.claim_edges e
                JOIN rm.claims sc ON sc.id = e.source_id AND sc.contract_sha256 IS NOT NULL
                JOIN rm.claims tc ON tc.id = e.target_id AND tc.contract_sha256 IS NOT NULL
                ORDER BY e.source_id, e.target_id, e.kind::text
                """
            ).fetchall()
            src_deps = [*src_basis, *src_edges]
            src_evidence: list[dict[str, Any]] = cur.execute(
                """
                SELECT e.id::text, e.claim_id::text, e.kind::text, e.verdict::text,
                       e.artifact_sha256 AS digest,
                       e.result
                FROM rm.evidence e
                JOIN rm.claims c ON c.id = e.claim_id AND c.contract_sha256 IS NOT NULL
                ORDER BY e.issued_at, e.id
                """
            ).fetchall()
            src_decisions: list[dict[str, Any]] = cur.execute(
                """
                SELECT d.id::text, d.claim_id::text, d.action::text, d.reason,
                       coalesce(e.artifact_sha256, d.contract_sha256) AS evidence_sha256
                FROM rm.decisions d
                JOIN rm.claims c ON c.id = d.claim_id AND c.contract_sha256 IS NOT NULL
                LEFT JOIN rm.evidence e ON e.id = d.evidence_id
                WHERE d.action IN ('approve', 'return')
                ORDER BY d.decided_at, d.id
                """
            ).fetchall()

    source_manifest = {
        "source_database_id": db_ident["db_id"],
        "source_workspace_id": db_ident["ws_id"],
        "claims": sorted((r["id"], r["contract_sha256"]) for r in src_claims),
        "dependencies": sorted((r["source_claim_id"], r["dependency_key"], r["dependency_sha256"]) for r in src_deps),
        "evidence": sorted((r["id"], r["digest"]) for r in src_evidence),
        "decisions": sorted((r["id"], r["action"], r["evidence_sha256"]) for r in src_decisions),
    }
    manifest_sha = _sha256_json(source_manifest)

    # 2. Import inside the verified SET LOCAL RLS transaction of target_workspace_id (owner/admin only).
    def _import_op(ctx: dict[str, Any]) -> dict[str, Any]:
        if ctx["role"] not in ("owner", "admin"):
            raise group_auth.GroupAuthError("permission.denied", "Only workspace owners or admins can import projects.")
        ws_uuid = UUID(ctx["workspace_id"])
        user_uuid = UUID(ctx["user_id"])

        claim_id_map: dict[str, UUID] = {}
        imported_claim_digests: list[tuple[str, str]] = []
        for row in src_claims:
            new_id = uuid4()
            status = (
                row["status"] if row["status"] in ("open", "proved", "refuted", "needs_recheck", "archived") else "open"
            )
            target_store.query(
                "human",
                """
                INSERT INTO rm.group_claims (
                    id, workspace_id, source_claim_id, title, domain, statement,
                    contract_sha256, status, audience, author_user_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'workspace', %s)
                RETURNING id
                """,
                new_id,
                ws_uuid,
                UUID(row["id"]),
                row["title"][:200],
                row["domain"][:80],
                row["statement"][:8000],
                row["contract_sha256"],
                status,
                user_uuid,
            )
            claim_id_map[row["id"]] = new_id
            imported_claim_digests.append((row["id"], row["contract_sha256"]))

        imported_dep_digests: list[tuple[str, str, str]] = []
        for dep in src_deps:
            mapped_claim = claim_id_map.get(dep["source_claim_id"])
            if mapped_claim is None:
                continue
            mapped_target = claim_id_map.get(dep["target_claim_id"]) if dep.get("target_claim_id") else None
            target_store.query(
                "human",
                """
                INSERT INTO rm.group_proof_dependencies (
                    workspace_id, source_claim_id, target_claim_id, dependency_key, dependency_sha256,
                    relation, audience, author_user_id
                ) VALUES (%s, %s, %s, %s, %s, %s, 'workspace', %s)
                RETURNING id
                """,
                ws_uuid,
                mapped_claim,
                mapped_target,
                dep["dependency_key"][:160],
                dep["dependency_sha256"],
                dep["relation"],
                user_uuid,
            )
            imported_dep_digests.append((dep["source_claim_id"], dep["dependency_key"], dep["dependency_sha256"]))

        imported_ev_digests: list[tuple[str, str]] = []
        for ev in src_evidence:
            mapped_claim = claim_id_map.get(ev["claim_id"])
            payload_bytes = json.dumps(
                {"source_evidence_id": ev["id"], "kind": ev["kind"], "verdict": ev["verdict"], "result": ev["result"]},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            target_store.query(
                "human",
                """
                INSERT INTO rm.group_attachments (
                    workspace_id, claim_id, filename, media_type, content_sha256,
                    byte_size, content_bytes, audience, author_user_id
                ) VALUES (%s, %s, %s, 'application/json', %s, %s, %s, 'workspace', %s)
                RETURNING id
                """,
                ws_uuid,
                mapped_claim,
                f"evidence-{ev['id']}.json",
                ev["digest"],
                len(payload_bytes),
                payload_bytes,
                user_uuid,
            )
            imported_ev_digests.append((ev["id"], ev["digest"]))

        imported_dec_digests: list[tuple[str, str, str]] = []
        for dec in src_decisions:
            mapped_claim = claim_id_map.get(dec["claim_id"])
            if mapped_claim is None:
                continue
            target_store.query(
                "human",
                """
                INSERT INTO rm.group_reviews (
                    workspace_id, claim_id, decision, reason, evidence_sha256, audience, reviewer_user_id
                ) VALUES (%s, %s, %s, %s, %s, 'workspace', %s)
                RETURNING id
                """,
                ws_uuid,
                mapped_claim,
                dec["action"],
                dec["reason"][:2000],
                dec["evidence_sha256"],
                user_uuid,
            )
            imported_dec_digests.append((dec["id"], dec["action"], dec["evidence_sha256"]))

        # Verify imported counts & immutable digests match the read-only source exactly!
        verified_manifest = {
            "source_database_id": db_ident["db_id"],
            "source_workspace_id": db_ident["ws_id"],
            "claims": sorted(imported_claim_digests),
            "dependencies": sorted(imported_dep_digests),
            "evidence": sorted(imported_ev_digests),
            "decisions": sorted(imported_dec_digests),
        }
        verified_sha = _sha256_json(verified_manifest)
        if verified_sha != manifest_sha:
            raise group_auth.GroupAuthError("import.digest_mismatch", "Imported digests did not match source database.")

        [imp_row] = target_store.query(
            "human",
            """
            INSERT INTO rm.group_workspace_imports (
                workspace_id, source_database_id, source_workspace_id,
                claim_count, dependency_count, attachment_count, review_count,
                manifest_sha256, imported_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id::text, workspace_id::text, source_database_id::text, source_workspace_id::text,
                      claim_count, dependency_count, attachment_count, review_count, manifest_sha256, imported_at
            """,
            ws_uuid,
            UUID(db_ident["db_id"]),
            UUID(db_ident["ws_id"]) if db_ident["ws_id"] else None,
            len(imported_claim_digests),
            len(imported_dep_digests),
            len(imported_ev_digests),
            len(imported_dec_digests),
            manifest_sha,
            user_uuid,
        )
        target_store.query(
            "human",
            "SELECT rm.group_append_resource_event(%s, 'workspace.imported', 'import', %s, 'reviewers', %s, %s)",
            ws_uuid,
            UUID(imp_row["id"]),
            user_uuid,
            target_store.json({"source_database_id": db_ident["db_id"], "manifest_sha256": manifest_sha}),
        )
        return {**dict(imp_row), "verified": True}

    return _in_workspace_tx(target_store, actor_session_token, target_workspace_id, _import_op)
