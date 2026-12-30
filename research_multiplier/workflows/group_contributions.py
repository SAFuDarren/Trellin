# SPDX-License-Identifier: Apache-2.0
"""Authorized, RLS-enforced contribution provenance read model for group workspaces (#453).

Projects authoritative records created by #451 and #452 (`group_runtime_tasks`,
`group_runtime_attempts`, `group_runtimes`, `group_reviews`, `group_workspace_imports`,
`group_work_items`, `group_claims`, `group_attachments`) into five distinct contribution kinds:

- `execution`: completed remote runtime task delivery (retries/expired attempts never double-count)
- `proof_verification`: verified receipt bound to a completed runtime attempt (`receipt_sha256`)
- `review`: append-only review decision (`approve` or `return`), preserving full history
- `acceptance`: append-only approval decision (`decision == "approve"`)
- `sharing`: single-project import provenance deduplicated by `(source_database_id, manifest_sha256)`

Every database read executes inside `group_isolation._in_workspace_tx` under `rm_human` so
PostgreSQL FORCE Row-Level Security filters withheld (`private`/`reviewers`) and cross-workspace
records before projection. Archive/restore and superseding reviews never delete original history.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any, Sequence
from uuid import UUID

from research_multiplier.workflows import group_auth, group_isolation


CONTRIBUTION_KINDS: tuple[str, ...] = (
    "execution",
    "proof_verification",
    "review",
    "acceptance",
    "sharing",
)
GROUP_BY_MODES: tuple[str, ...] = ("none", "member", "agent", "work")


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _sort_key(item: dict[str, Any]) -> tuple[str, str]:
    return (item.get("occurred_at") or "", item["id"])


def _user_label(raw: Any, fallback_id: str | None) -> dict[str, Any] | None:
    if fallback_id is None:
        return None
    if isinstance(raw, dict):
        return {
            "user_id": str(raw.get("user_id") or fallback_id),
            "email": raw.get("email"),
            "display_name": raw.get("display_name"),
        }
    return {"user_id": str(fallback_id), "email": None, "display_name": None}


def _claim_ref(row: dict[str, Any]) -> dict[str, Any] | None:
    claim_id = row.get("claim_id")
    if not claim_id:
        return None
    return {
        "id": str(claim_id),
        "title": row.get("claim_title"),
        "status": row.get("claim_status"),
        "contract_sha256": row.get("claim_contract_sha256"),
    }


def _work_ref(row: dict[str, Any]) -> dict[str, Any] | None:
    work_id = row.get("work_item_id")
    if not work_id:
        return None
    return {
        "id": str(work_id),
        "title": row.get("work_item_title"),
        "status": row.get("work_item_status"),
        "spec_sha256": row.get("work_item_spec_sha256"),
    }


def _is_archived(claim_status: str | None, work_status: str | None) -> bool:
    return claim_status == "archived" or work_status == "cancelled"


def _exact_target(
    workspace_id: str,
    *,
    resource_type: str,
    resource_id: str,
    href: str,
    version_digest: str | None,
    kind: str,
    source_id: str,
) -> dict[str, Any]:
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "href": href,
        "version_digest": version_digest,
        "detail_href": f"/api/group/v1/workspaces/{workspace_id}/contributions/{kind}/{source_id}",
    }


def build_contribution_projection(
    workspace_id: str,
    *,
    runtime_attempts: Sequence[dict[str, Any]] = (),
    reviews: Sequence[dict[str, Any]] = (),
    imports: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Build deduplicated, state-annotated contribution records from authoritative rows."""
    ws = str(workspace_id)
    items: list[dict[str, Any]] = []

    # 1. Runtime attempts -> execution + proof_verification (retries never double-count).
    attempts_by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in runtime_attempts:
        task_id = str(row["task_id"])
        attempts_by_task[task_id].append(row)

    for task_id, task_attempts in attempts_by_task.items():
        completed = sorted(
            (a for a in task_attempts if a.get("status") == "completed"),
            key=lambda a: (_iso(a.get("completed_at")) or "", int(a.get("lease_generation") or 0), str(a["id"])),
        )
        if not completed:
            continue
        chosen = completed[0]
        retry_count = sum(1 for a in task_attempts if a.get("status") != "completed")
        repeat_count = len(completed)
        attempt_id = str(chosen["id"])
        runtime_id = str(chosen["runtime_id"])
        work_item_id = str(chosen["work_item_id"]) if chosen.get("work_item_id") else None
        attachment_id = str(chosen["result_attachment_id"]) if chosen.get("result_attachment_id") else None
        result_sha256 = chosen.get("output_sha256") or chosen.get("task_result_sha256")
        input_sha256 = chosen.get("input_sha256")
        receipt = chosen.get("receipt") if isinstance(chosen.get("receipt"), dict) else None
        receipt_sha256 = receipt.get("receipt_sha256") if receipt else None
        claim_status = chosen.get("claim_status")
        work_status = chosen.get("work_item_status")
        state = "archived" if _is_archived(claim_status, work_status) else "active"
        member = _user_label(chosen.get("owner_info"), chosen.get("owner_user_id"))
        agent = {
            "runtime_id": runtime_id,
            "label": chosen.get("runtime_label"),
            "capabilities": chosen.get("runtime_capabilities") or {},
        }
        base_version = {
            "attempt_id": attempt_id,
            "task_id": task_id,
            "lease_generation": int(chosen.get("lease_generation") or 0),
            "input_sha256": input_sha256,
            "result_sha256": result_sha256,
            "attachment_id": attachment_id,
            "receipt_sha256": receipt_sha256,
            "evidence_sha256": None,
            "review_id": None,
            "import_id": None,
            "manifest_sha256": None,
            "source_database_id": None,
            "source_workspace_id": None,
        }
        exec_href = (
            f"/api/group/v1/workspaces/{ws}/attachments/{attachment_id}"
            if attachment_id
            else (
                f"/api/group/v1/workspaces/{ws}/work/{work_item_id}"
                if work_item_id
                else f"/api/group/v1/workspaces/{ws}/runtime-tasks/{task_id}"
            )
        )
        items.append(
            {
                "id": f"execution:{attempt_id}",
                "source_id": attempt_id,
                "kind": "execution",
                "state": state,
                "member": member,
                "agent": agent,
                "work_item": _work_ref(chosen),
                "claim": _claim_ref(chosen),
                "audience": chosen.get("audience") or "workspace",
                "occurred_at": _iso(chosen.get("completed_at") or chosen.get("leased_at")),
                "summary": f"{chosen.get('task_kind') or 'task'} delivered by {chosen.get('runtime_label') or runtime_id}",
                "repeat_count": repeat_count,
                "retry_count": retry_count,
                "imported": False,
                "version": dict(base_version),
                "target": _exact_target(
                    ws,
                    resource_type="attachment" if attachment_id else "runtime_task",
                    resource_id=attachment_id or task_id,
                    href=exec_href,
                    version_digest=result_sha256 or input_sha256,
                    kind="execution",
                    source_id=attempt_id,
                ),
            }
        )

        if receipt_sha256:
            lean_version = receipt.get("lean_version") if receipt else None
            verify_summary = (
                f"Verified receipt {str(receipt_sha256)[:12]} (Lean {lean_version})"
                if lean_version
                else f"Verified receipt {str(receipt_sha256)[:12]}"
            )
            items.append(
                {
                    "id": f"proof_verification:{attempt_id}",
                    "source_id": attempt_id,
                    "kind": "proof_verification",
                    "state": state,
                    "member": member,
                    "agent": agent,
                    "work_item": _work_ref(chosen),
                    "claim": _claim_ref(chosen),
                    "audience": chosen.get("audience") or "workspace",
                    "occurred_at": _iso(chosen.get("completed_at") or chosen.get("leased_at")),
                    "summary": verify_summary,
                    "repeat_count": repeat_count,
                    "retry_count": retry_count,
                    "imported": False,
                    "version": dict(base_version),
                    "target": _exact_target(
                        ws,
                        resource_type="runtime_task",
                        resource_id=task_id,
                        href=f"/api/group/v1/workspaces/{ws}/runtime-tasks/{task_id}",
                        version_digest=str(receipt_sha256),
                        kind="proof_verification",
                        source_id=attempt_id,
                    ),
                }
            )

    # 2. Reviews -> review + acceptance (append-only history preserved; earlier decisions marked superseded).
    seen_review_ids: set[str] = set()
    reviews_by_scope: dict[tuple[str | None, str | None], list[dict[str, Any]]] = defaultdict(list)
    for row in reviews:
        rev_id = str(row["id"])
        if rev_id in seen_review_ids:
            continue
        seen_review_ids.add(rev_id)
        scope = (
            str(row["claim_id"]) if row.get("claim_id") else None,
            str(row["work_item_id"]) if row.get("work_item_id") else None,
        )
        reviews_by_scope[scope].append(row)

    for scope_reviews in reviews_by_scope.values():
        ordered = sorted(scope_reviews, key=lambda r: (_iso(r.get("decided_at")) or "", str(r["id"])))
        latest_id = str(ordered[-1]["id"])
        for row in ordered:
            rev_id = str(row["id"])
            is_superseded = rev_id != latest_id
            claim_status = row.get("claim_status")
            work_status = row.get("work_item_status")
            if _is_archived(claim_status, work_status):
                state = "archived"
            elif is_superseded:
                state = "superseded"
            else:
                state = "active"
            decision = str(row.get("decision") or "")
            member = _user_label(row.get("reviewer_info"), row.get("reviewer_user_id"))
            evidence_sha256 = row.get("evidence_sha256")
            imported = bool(row.get("imported", False))
            review_href = f"/api/group/v1/workspaces/{ws}/reviews"
            if row.get("claim_id"):
                review_href = f"{review_href}?claim_id={row['claim_id']}"
            base_version = {
                "attempt_id": None,
                "task_id": None,
                "lease_generation": None,
                "input_sha256": None,
                "result_sha256": None,
                "attachment_id": None,
                "receipt_sha256": None,
                "evidence_sha256": evidence_sha256,
                "review_id": rev_id,
                "import_id": None,
                "manifest_sha256": None,
                "source_database_id": None,
                "source_workspace_id": None,
            }
            items.append(
                {
                    "id": f"review:{rev_id}",
                    "source_id": rev_id,
                    "kind": "review",
                    "state": state,
                    "member": member,
                    "agent": None,
                    "work_item": _work_ref(row),
                    "claim": _claim_ref(row),
                    "audience": row.get("audience") or "workspace",
                    "occurred_at": _iso(row.get("decided_at")),
                    "summary": f"Review decision '{decision}': {row.get('reason') or ''}".strip(),
                    "repeat_count": 1,
                    "retry_count": 0,
                    "imported": imported,
                    "version": dict(base_version),
                    "target": _exact_target(
                        ws,
                        resource_type="review",
                        resource_id=rev_id,
                        href=review_href,
                        version_digest=evidence_sha256,
                        kind="review",
                        source_id=rev_id,
                    ),
                }
            )
            if decision == "approve":
                items.append(
                    {
                        "id": f"acceptance:{rev_id}",
                        "source_id": rev_id,
                        "kind": "acceptance",
                        "state": state,
                        "member": member,
                        "agent": None,
                        "work_item": _work_ref(row),
                        "claim": _claim_ref(row),
                        "audience": row.get("audience") or "workspace",
                        "occurred_at": _iso(row.get("decided_at")),
                        "summary": f"Accepted evidence {str(evidence_sha256 or '')[:12]}".strip(),
                        "repeat_count": 1,
                        "retry_count": 0,
                        "imported": imported,
                        "version": dict(base_version),
                        "target": _exact_target(
                            ws,
                            resource_type="review",
                            resource_id=rev_id,
                            href=review_href,
                            version_digest=evidence_sha256,
                            kind="acceptance",
                            source_id=rev_id,
                        ),
                    }
                )

    # 3. Imports -> sharing (repeat imports of the same manifest count once per persisted contribution).
    imports_by_manifest: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in imports:
        key = (str(row["source_database_id"]), str(row["manifest_sha256"]))
        imports_by_manifest[key].append(row)

    for (src_db, manifest_sha), group_rows in imports_by_manifest.items():
        ordered = sorted(group_rows, key=lambda r: (_iso(r.get("imported_at")) or "", str(r["id"])))
        chosen = ordered[0]
        imp_id = str(chosen["id"])
        member = _user_label(chosen.get("importer_info"), chosen.get("imported_by"))
        items.append(
            {
                "id": f"sharing:{imp_id}",
                "source_id": imp_id,
                "kind": "sharing",
                "state": "active",
                "member": member,
                "agent": None,
                "work_item": None,
                "claim": None,
                "audience": "reviewers",
                "occurred_at": _iso(chosen.get("imported_at")),
                "summary": (
                    f"Imported {chosen.get('claim_count', 0)} claims, "
                    f"{chosen.get('dependency_count', 0)} dependencies, "
                    f"{chosen.get('attachment_count', 0)} attachments, "
                    f"{chosen.get('review_count', 0)} reviews"
                ),
                "repeat_count": len(ordered),
                "retry_count": 0,
                "imported": True,
                "version": {
                    "attempt_id": None,
                    "task_id": None,
                    "lease_generation": None,
                    "input_sha256": None,
                    "result_sha256": None,
                    "attachment_id": None,
                    "receipt_sha256": None,
                    "evidence_sha256": None,
                    "review_id": None,
                    "import_id": imp_id,
                    "manifest_sha256": manifest_sha,
                    "source_database_id": src_db,
                    "source_workspace_id": str(chosen["source_workspace_id"])
                    if chosen.get("source_workspace_id")
                    else None,
                },
                "target": _exact_target(
                    ws,
                    resource_type="import",
                    resource_id=imp_id,
                    href=f"/api/group/v1/workspaces/{ws}/contributions/sharing/{imp_id}",
                    version_digest=manifest_sha,
                    kind="sharing",
                    source_id=imp_id,
                ),
            }
        )

    items.sort(key=_sort_key, reverse=True)
    return items


def _count_by_kind(items: Sequence[dict[str, Any]]) -> dict[str, int]:
    counts = {kind: 0 for kind in CONTRIBUTION_KINDS}
    for item in items:
        counts[item["kind"]] += 1
    counts["total"] = len(items)
    return counts


def filter_contributions(
    items: Sequence[dict[str, Any]],
    *,
    kind: str | None = None,
    member_id: str | None = None,
    runtime_id: str | None = None,
    work_item_id: str | None = None,
    claim_id: str | None = None,
    include_archived: bool = True,
    include_superseded: bool = True,
) -> list[dict[str, Any]]:
    if kind is not None and kind not in CONTRIBUTION_KINDS:
        raise group_auth.GroupAuthError("request.invalid", f"Unsupported contribution kind: {kind!r}.")
    filtered: list[dict[str, Any]] = []
    for item in items:
        if kind is not None and item["kind"] != kind:
            continue
        if member_id is not None and (not item["member"] or item["member"]["user_id"] != str(member_id)):
            continue
        if runtime_id is not None and (not item["agent"] or item["agent"]["runtime_id"] != str(runtime_id)):
            continue
        if work_item_id is not None and (not item["work_item"] or item["work_item"]["id"] != str(work_item_id)):
            continue
        if claim_id is not None and (not item["claim"] or item["claim"]["id"] != str(claim_id)):
            continue
        if not include_archived and item["state"] == "archived":
            continue
        if not include_superseded and item["state"] == "superseded":
            continue
        filtered.append(item)
    return filtered


def group_contributions(items: Sequence[dict[str, Any]], group_by: str = "none") -> list[dict[str, Any]]:
    if group_by not in GROUP_BY_MODES:
        raise group_auth.GroupAuthError("request.invalid", f"Unsupported group_by mode: {group_by!r}.")
    if group_by == "none":
        return []
    buckets: dict[str, dict[str, Any]] = {}
    for item in items:
        if group_by == "member":
            member = item["member"]
            key = member["user_id"] if member else "unknown"
            label = (member.get("display_name") or member.get("email") or key) if member else "Unknown member"
        elif group_by == "agent":
            agent = item["agent"]
            key = agent["runtime_id"] if agent else "human"
            label = (agent.get("label") or key) if agent else "Human action"
        else:
            work = item["work_item"]
            key = work["id"] if work else "unscoped"
            label = (work.get("title") or key) if work else "Workspace-level / unlinked"
        bucket = buckets.setdefault(key, {"key": key, "label": label, "items": []})
        bucket["items"].append(item)
    groups: list[dict[str, Any]] = []
    for bucket in buckets.values():
        groups.append(
            {
                "key": bucket["key"],
                "label": bucket["label"],
                "counts": _count_by_kind(bucket["items"]),
                "item_ids": [item["id"] for item in bucket["items"]],
            }
        )
    groups.sort(key=lambda g: (-g["counts"]["total"], g["label"]))
    return groups


def list_contributions(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    group_by: str = "none",
    kind: str | None = None,
    member_id: str | UUID | None = None,
    runtime_id: str | UUID | None = None,
    work_item_id: str | UUID | None = None,
    claim_id: str | UUID | None = None,
    include_archived: bool = True,
    include_superseded: bool = True,
) -> dict[str, Any]:
    """Return authorized, RLS-filtered contribution provenance for a workspace."""
    if group_by not in GROUP_BY_MODES:
        raise group_auth.GroupAuthError("request.invalid", f"Unsupported group_by mode: {group_by!r}.")
    if kind is not None and kind not in CONTRIBUTION_KINDS:
        raise group_auth.GroupAuthError("request.invalid", f"Unsupported contribution kind: {kind!r}.")

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        attempt_rows = store.query(
            "human",
            """
            SELECT a.id::text AS id,
                   a.task_id::text AS task_id,
                   a.runtime_id::text AS runtime_id,
                   a.lease_generation,
                   a.status,
                   a.leased_at,
                   a.completed_at,
                   a.output_sha256,
                   a.result_attachment_id::text AS result_attachment_id,
                   a.receipt,
                   t.task_kind,
                   t.input_sha256,
                   t.result_sha256 AS task_result_sha256,
                   t.audience,
                   t.work_item_id::text AS work_item_id,
                   t.claim_id::text AS claim_id,
                   r.label AS runtime_label,
                   r.capabilities AS runtime_capabilities,
                   r.owner_user_id::text AS owner_user_id,
                   rm.rls_workspace_user_label(r.workspace_id, r.owner_user_id) AS owner_info,
                   w.title AS work_item_title,
                   w.status AS work_item_status,
                   w.spec_sha256 AS work_item_spec_sha256,
                   c.title AS claim_title,
                   c.status AS claim_status,
                   c.contract_sha256 AS claim_contract_sha256
            FROM rm.group_runtime_attempts a
            JOIN rm.group_runtime_tasks t
              ON t.workspace_id = a.workspace_id AND t.id = a.task_id
            JOIN rm.group_runtimes r
              ON r.workspace_id = a.workspace_id AND r.id = a.runtime_id
            LEFT JOIN rm.group_work_items w
              ON w.workspace_id = t.workspace_id AND w.id = t.work_item_id
            LEFT JOIN rm.group_claims c
              ON c.workspace_id = t.workspace_id AND c.id = t.claim_id
            WHERE a.workspace_id = %s
              AND (t.work_item_id IS NULL OR w.id IS NOT NULL)
              AND (t.claim_id IS NULL OR c.id IS NOT NULL)
            ORDER BY a.completed_at DESC NULLS LAST, a.lease_generation DESC, a.id
            """,
            ws_uuid,
        )
        review_rows = store.query(
            "human",
            """
            SELECT rv.id::text AS id,
                   rv.claim_id::text AS claim_id,
                   rv.work_item_id::text AS work_item_id,
                   rv.decision,
                   rv.reason,
                   rv.evidence_sha256,
                   rv.audience,
                   rv.reviewer_user_id::text AS reviewer_user_id,
                   rv.decided_at,
                   rm.rls_workspace_user_label(rv.workspace_id, rv.reviewer_user_id) AS reviewer_info,
                   c.title AS claim_title,
                   c.status AS claim_status,
                   c.contract_sha256 AS claim_contract_sha256,
                   c.source_claim_id IS NOT NULL AS imported,
                   w.title AS work_item_title,
                   w.status AS work_item_status,
                   w.spec_sha256 AS work_item_spec_sha256
            FROM rm.group_reviews rv
            JOIN rm.group_claims c
              ON c.workspace_id = rv.workspace_id AND c.id = rv.claim_id
            LEFT JOIN rm.group_work_items w
              ON w.workspace_id = rv.workspace_id AND w.id = rv.work_item_id
            WHERE rv.workspace_id = %s
              AND (rv.work_item_id IS NULL OR w.id IS NOT NULL)
            ORDER BY rv.decided_at DESC, rv.id
            """,
            ws_uuid,
        )
        import_rows = store.query(
            "human",
            """
            SELECT i.id::text AS id,
                   i.source_database_id::text AS source_database_id,
                   i.source_workspace_id::text AS source_workspace_id,
                   i.claim_count,
                   i.dependency_count,
                   i.attachment_count,
                   i.review_count,
                   i.manifest_sha256,
                   i.imported_by::text AS imported_by,
                   i.imported_at,
                   rm.rls_workspace_user_label(i.workspace_id, i.imported_by) AS importer_info
            FROM rm.group_workspace_imports i
            WHERE i.workspace_id = %s
            ORDER BY i.imported_at ASC, i.id ASC
            """,
            ws_uuid,
        )
        all_items = build_contribution_projection(
            ctx["workspace_id"],
            runtime_attempts=[dict(r) for r in attempt_rows],
            reviews=[dict(r) for r in review_rows],
            imports=[dict(r) for r in import_rows],
        )
        filtered = filter_contributions(
            all_items,
            kind=kind,
            member_id=str(member_id) if member_id else None,
            runtime_id=str(runtime_id) if runtime_id else None,
            work_item_id=str(work_item_id) if work_item_id else None,
            claim_id=str(claim_id) if claim_id else None,
            include_archived=include_archived,
            include_superseded=include_superseded,
        )
        return {
            "workspace_id": ctx["workspace_id"],
            "group_by": group_by,
            "counts": _count_by_kind(filtered),
            "groups": group_contributions(filtered, group_by),
            "items": filtered,
        }

    return group_isolation._in_workspace_tx(store, session_token, workspace_id, _op)


def get_contribution_detail(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    kind: str,
    record_id: str | UUID,
) -> dict[str, Any]:
    """Return exact-version detail for a single authorized contribution record."""
    if kind not in CONTRIBUTION_KINDS:
        raise group_auth.GroupAuthError("request.not_found", f"Unsupported contribution kind: {kind!r}.")
    rec_uuid = str(UUID(str(record_id)))
    listing = list_contributions(
        store,
        session_token=session_token,
        workspace_id=workspace_id,
        kind=kind,
        include_archived=True,
        include_superseded=True,
    )
    match = next((item for item in listing["items"] if item["source_id"] == rec_uuid), None)
    if match is None:
        raise group_auth.GroupAuthError("request.not_found", "Contribution record not found or not accessible.")

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        evidence: dict[str, Any] = {}
        if kind in ("execution", "proof_verification"):
            rows = store.query(
                "human",
                """
                SELECT id::text, task_id::text, runtime_id::text, lease_generation, status,
                       leased_at, completed_at, output_filename, output_media_type, output_sha256,
                       result_attachment_id::text, receipt
                FROM rm.group_runtime_attempts
                WHERE workspace_id = %s AND id = %s
                """,
                ws_uuid,
                UUID(rec_uuid),
            )
            if rows:
                evidence["attempt"] = dict(rows[0])
            att_id = match["version"].get("attachment_id")
            if att_id:
                att_rows = store.query(
                    "human",
                    """
                    SELECT id::text, claim_id::text, filename, media_type, content_sha256,
                           byte_size, audience, created_at
                    FROM rm.group_attachments
                    WHERE workspace_id = %s AND id = %s
                    """,
                    ws_uuid,
                    UUID(att_id),
                )
                if att_rows:
                    evidence["attachment"] = dict(att_rows[0])
        elif kind in ("review", "acceptance"):
            rows = store.query(
                "human",
                """
                SELECT id::text, claim_id::text, work_item_id::text, decision, reason,
                       evidence_sha256, audience, reviewer_user_id::text, decided_at
                FROM rm.group_reviews
                WHERE workspace_id = %s AND id = %s
                """,
                ws_uuid,
                UUID(rec_uuid),
            )
            if rows:
                evidence["review"] = dict(rows[0])
        elif kind == "sharing":
            rows = store.query(
                "human",
                """
                SELECT id::text, source_database_id::text, source_workspace_id::text,
                       claim_count, dependency_count, attachment_count, review_count,
                       manifest_sha256, imported_by::text, imported_at
                FROM rm.group_workspace_imports
                WHERE workspace_id = %s AND id = %s
                """,
                ws_uuid,
                UUID(rec_uuid),
            )
            if rows:
                evidence["import"] = dict(rows[0])
        return {"contribution": match, "evidence": evidence}

    return group_isolation._in_workspace_tx(store, session_token, workspace_id, _op)
