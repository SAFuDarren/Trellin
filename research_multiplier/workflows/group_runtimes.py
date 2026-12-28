# SPDX-License-Identifier: Apache-2.0
"""Self-hosted group remote runtime pairing, scoped credentials, eligibility, and atomic leases (#452).

Keeps browser session tokens (`session`) and runtime credentials (`runtime`) cryptographically
and relationally separate. Every mutating runtime RPC enforces scope, expiration, revocation,
capability matching, monotonic lease generation fencing, and exactly-once completion in PostgreSQL.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import secrets
from typing import Any, Sequence
from uuid import UUID

from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows import desktop_source, group_auth, group_isolation


RUNTIME_SCOPES: tuple[str, ...] = ("register", "heartbeat", "lease", "upload", "complete")
TASK_KINDS: tuple[str, ...] = ("lean_verify", "proof_check", "computation", "analysis")


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _validate_scopes(scopes: Sequence[str] | None) -> list[str]:
    if scopes is None:
        return list(RUNTIME_SCOPES)
    cleaned: list[str] = []
    for item in scopes:
        if not isinstance(item, str) or item not in RUNTIME_SCOPES:
            raise group_auth.GroupAuthError("request.invalid", f"Unsupported runtime scope: {item!r}.")
        if item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        raise group_auth.GroupAuthError("request.invalid", "At least one runtime scope is required.")
    return cleaned


def _unwrap_rpc(row: dict[str, Any], key: str = "res") -> dict[str, Any]:
    payload = row[key]
    if not isinstance(payload, dict):
        raise group_auth.GroupAuthError("request.invalid", "Unexpected database RPC payload.")
    if not payload.get("ok"):
        raise group_auth.GroupAuthError(
            str(payload.get("error_code", "request.invalid")),
            str(payload.get("message", "Runtime operation failed.")),
        )
    return payload


def check_runtime_eligibility(
    advertised: dict[str, Any] | None,
    required: dict[str, Any] | None,
    *,
    active_leases: int = 0,
    max_concurrency: int = 1,
    revoked: bool = False,
) -> dict[str, Any]:
    """Pure capability & capacity matcher mirroring PostgreSQL rm.group_runtime_capabilities_match."""
    adv = advertised if isinstance(advertised, dict) else {}
    req = required if isinstance(required, dict) else {}
    reasons: list[str] = []

    if revoked:
        reasons.append("runtime.revoked")
    if active_leases >= max_concurrency:
        reasons.append("runtime.at_capacity")

    req_domain = req.get("domain")
    if req_domain is not None:
        adv_domains = adv.get("domains")
        domain_ok = (isinstance(adv_domains, list) and req_domain in adv_domains) or adv.get("domain") == req_domain
        if not domain_ok:
            reasons.append("capability.domain_mismatch")

    req_lean = req.get("lean_version")
    if req_lean is not None and adv.get("lean_version") != req_lean:
        reasons.append("capability.lean_version_mismatch")

    req_mathlib = req.get("mathlib_sha256")
    if req_mathlib is not None and adv.get("mathlib_sha256") != req_mathlib:
        reasons.append("capability.mathlib_mismatch")

    req_plugins = req.get("plugins")
    if isinstance(req_plugins, list):
        adv_plugins = set(adv.get("plugins") or []) if isinstance(adv.get("plugins"), list) else set()
        if any(p not in adv_plugins for p in req_plugins):
            reasons.append("capability.plugin_missing")

    req_clis = req.get("model_clis")
    if isinstance(req_clis, list):
        adv_clis = set(adv.get("model_clis") or []) if isinstance(adv.get("model_clis"), list) else set()
        if any(c not in adv_clis for c in req_clis):
            reasons.append("capability.model_cli_missing")

    return {"eligible": not reasons, "reason_codes": reasons}


def create_runtime_pairing(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    label: str,
    scopes: Sequence[str] | None = None,
    pairing_ttl_seconds: int = 600,
    credential_ttl_seconds: int = 86400,
) -> dict[str, Any]:
    """Issue a single-use, expiring, scoped runtime pairing authorization from a member browser session."""
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 120:
        raise group_auth.GroupAuthError("request.invalid", "Runtime label must be 1..120 characters.")
    valid_scopes = _validate_scopes(scopes)
    session_hash = group_auth.hash_secret("session", session_token)
    raw_pairing_token = f"rmp_{secrets.token_urlsafe(32)}"
    pairing_hash = group_auth.hash_secret("pairing", raw_pairing_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_create_runtime_pairing(%s, %s, %s, %s, %s, %s, %s) AS res",
        session_hash,
        UUID(str(workspace_id)),
        label.strip(),
        pairing_hash,
        valid_scopes,
        int(pairing_ttl_seconds),
        int(credential_ttl_seconds),
    )
    res = _unwrap_rpc(row)
    return {"pairing": res["pairing"], "pairing_token": raw_pairing_token}


def pair_runtime(
    store: Any,
    *,
    pairing_token: str,
    hostname: str = "",
    capabilities: dict[str, Any] | None = None,
    max_concurrency: int = 1,
    heartbeat_interval_seconds: int = 15,
) -> dict[str, Any]:
    """Exchange a single-use pairing token for an expiring, revocable scoped runtime credential."""
    if not isinstance(pairing_token, str) or not pairing_token.strip():
        raise group_auth.GroupAuthError("request.invalid", "pairing_token is required.")
    pairing_hash = group_auth.hash_secret("pairing", pairing_token.strip())
    raw_runtime_token = f"rmrt_{secrets.token_urlsafe(32)}"
    runtime_hash = group_auth.hash_secret("runtime", raw_runtime_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_pair_runtime(%s, %s, %s, %s, %s, %s) AS res",
        pairing_hash,
        runtime_hash,
        hostname[:255],
        store.json(capabilities or {}),
        int(max_concurrency),
        int(heartbeat_interval_seconds),
    )
    res = _unwrap_rpc(row)
    return {
        "runtime": res["runtime"],
        "credential": res["credential"],
        "runtime_token": raw_runtime_token,
    }


def register_runtime(
    store: Any,
    *,
    runtime_token: str,
    capabilities: dict[str, Any],
    max_concurrency: int = 1,
    hostname: str | None = None,
    heartbeat_interval_seconds: int | None = None,
) -> dict[str, Any]:
    """Advertise capabilities and concurrency limit under a verified runtime credential ('register' scope)."""
    token_hash = group_auth.hash_secret("runtime", runtime_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_runtime_register(%s, %s, %s, %s, %s) AS res",
        token_hash,
        store.json(capabilities),
        int(max_concurrency),
        hostname[:255] if hostname is not None else None,
        int(heartbeat_interval_seconds) if heartbeat_interval_seconds is not None else None,
    )
    return _unwrap_rpc(row)["runtime"]


def heartbeat_runtime(
    store: Any,
    *,
    runtime_token: str,
    capabilities: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a runtime heartbeat and optional capability refresh ('heartbeat' scope)."""
    token_hash = group_auth.hash_secret("runtime", runtime_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_runtime_heartbeat(%s, %s) AS res",
        token_hash,
        store.json(capabilities) if capabilities is not None else None,
    )
    return _unwrap_rpc(row)["runtime"]


def revoke_runtime(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    runtime_id: str | UUID,
    reason: str = "Runtime revoked.",
) -> dict[str, Any]:
    """Immediately revoke a runtime, its credentials, and release its in-flight leases."""
    session_hash = group_auth.hash_secret("session", session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_revoke_runtime(%s, %s, %s, %s) AS res",
        session_hash,
        UUID(str(workspace_id)),
        UUID(str(runtime_id)),
        reason.strip() or "Runtime revoked.",
    )
    return _unwrap_rpc(row)


def list_workspace_runtimes(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    stale_after_seconds: int | None = None,
) -> list[dict[str, Any]]:
    """List workspace runtimes with owner identity, effective status, capabilities, load, and last heartbeat."""

    def _op(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        ws_uuid = UUID(ctx["workspace_id"])
        rows = store.query(
            "human",
            """
            SELECT r.id::text, r.workspace_id::text, r.owner_user_id::text,
                   rm.rls_workspace_user_label(r.workspace_id, r.owner_user_id) AS owner_info,
                   r.label, r.hostname, r.capabilities, r.max_concurrency, r.active_leases,
                   r.heartbeat_interval_seconds, r.status, r.last_heartbeat_at,
                   r.created_at, r.revoked_at, r.revocation_reason
            FROM rm.group_runtimes r
            WHERE r.workspace_id = %s
            ORDER BY r.last_heartbeat_at DESC, r.id
            """,
            ws_uuid,
        )
        now = datetime.now(timezone.utc)
        out: list[dict[str, Any]] = []
        for raw in rows:
            item = dict(raw)
            owner_info = item.pop("owner_info", None) or {}
            item["owner_email"] = owner_info.get("email")
            item["owner_display_name"] = owner_info.get("display_name")
            hb = item["last_heartbeat_at"]
            threshold = (
                stale_after_seconds
                if stale_after_seconds is not None
                else max(int(item["heartbeat_interval_seconds"]) * 3, 45)
            )
            if item["revoked_at"] is not None:
                eff_status = "revoked"
            elif isinstance(hb, datetime) and (now - hb).total_seconds() > threshold:
                eff_status = "stale"
            elif int(item["active_leases"]) >= int(item["max_concurrency"]):
                eff_status = "busy"
            else:
                eff_status = "online"
            item["status"] = eff_status
            out.append(item)
        return out

    return group_isolation._in_workspace_tx(store, session_token, workspace_id, _op)


def create_runtime_task(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    work_item_id: str | UUID,
    task_kind: str,
    required_capabilities: dict[str, Any],
    input_scope: dict[str, Any],
    claim_id: str | UUID | None = None,
    audience: str = "workspace",
    max_attempts: int = 2,
    lease_seconds: int = 60,
) -> dict[str, Any]:
    """Queue a durable scoped runtime task linked to a reviewable Work item and immutable input digest."""
    if task_kind not in TASK_KINDS:
        raise group_auth.GroupAuthError("request.invalid", f"task_kind must be one of {TASK_KINDS}.")
    if audience not in group_isolation.AUDIENCES:
        raise group_auth.GroupAuthError("request.invalid", f"audience must be one of {group_isolation.AUDIENCES}.")
    input_sha = _canonical_sha256(input_scope)
    session_hash = group_auth.hash_secret("session", session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_create_runtime_task(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) AS res",
        session_hash,
        UUID(str(workspace_id)),
        UUID(str(work_item_id)),
        UUID(str(claim_id)) if claim_id else None,
        task_kind,
        store.json(required_capabilities),
        store.json(input_scope),
        input_sha,
        audience,
        int(max_attempts),
        int(lease_seconds),
    )
    return _unwrap_rpc(row)["task"]


def create_runtime_task_from_file_binding(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    work_item_id: str | UUID,
    source_root: Path,
    expected_identity: dict[str, Any],
    selected_files: list[dict[str, str]],
    task_kind: str,
    required_capabilities: dict[str, Any],
    claim_id: str | UUID | None = None,
    audience: str = "workspace",
    max_attempts: int = 2,
    lease_seconds: int = 60,
    byte_budget: int = 262_144,
    extra_input: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Snapshot ONLY explicitly approved files from a verified local user file binding into an immutable task scope."""
    try:
        captured = desktop_source.capture_text_files(source_root, selected_files, expected_identity, byte_budget)
    except LibraryError as exc:
        raise group_auth.GroupAuthError("request.invalid", f"File binding verification failed: {exc}") from None

    approved_files: list[dict[str, str]] = []
    for item in captured:
        if item.get("status") != "available" or "sha256" not in item or "text" not in item:
            raise group_auth.GroupAuthError(
                "request.invalid",
                f"Bound file {item.get('path')!r} is not available or changed ({item.get('status')}).",
            )
        approved_files.append(
            {
                "path": str(item["path"]),
                "sha256": str(item["sha256"]),
                "text": str(item["text"]),
            }
        )

    input_scope: dict[str, Any] = {
        "binding_kind": "desktop_source",
        "source_identity_sha256": _canonical_sha256(expected_identity),
        "source_files": approved_files,
        **(extra_input or {}),
    }
    return create_runtime_task(
        store,
        session_token=session_token,
        workspace_id=workspace_id,
        work_item_id=work_item_id,
        claim_id=claim_id,
        task_kind=task_kind,
        required_capabilities=required_capabilities,
        input_scope=input_scope,
        audience=audience,
        max_attempts=max_attempts,
        lease_seconds=lease_seconds,
    )


def get_runtime_task(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    task_id: str | UUID,
) -> dict[str, Any]:
    """Inspect a workspace runtime task together with its attempts and linked output attachment."""
    target = UUID(str(task_id))

    def _op(ctx: dict[str, Any]) -> dict[str, Any]:
        ws_uuid = UUID(ctx["workspace_id"])
        rows = store.query(
            "human",
            """
            SELECT id::text, workspace_id::text, work_item_id::text, claim_id::text,
                   task_kind, required_capabilities, input_scope, input_sha256,
                   audience, author_user_id::text, status, max_attempts, attempt_count,
                   lease_seconds, active_lease_generation, active_lease_id::text,
                   active_runtime_id::text, active_lease_until, completed_attempt_id::text,
                   result_attachment_id::text, result_sha256, result_receipt,
                   created_at, completed_at
            FROM rm.group_runtime_tasks
            WHERE workspace_id = %s AND id = %s
            """,
            ws_uuid,
            target,
        )
        if not rows:
            raise group_auth.GroupAuthError("task.not_found", "Runtime task is unavailable in this workspace.")
        attempts = store.query(
            "human",
            """
            SELECT id::text, task_id::text, runtime_id::text, lease_generation, status,
                   leased_at, lease_until, uploaded_at, completed_at,
                   output_filename, output_media_type, output_sha256,
                   result_attachment_id::text, receipt, failure_reason
            FROM rm.group_runtime_attempts
            WHERE workspace_id = %s AND task_id = %s
            ORDER BY lease_generation ASC
            """,
            ws_uuid,
            target,
        )
        task = dict(rows[0])
        task["attempts"] = [dict(a) for a in attempts]
        return task

    return group_isolation._in_workspace_tx(store, session_token, workspace_id, _op)


def list_runtime_tasks(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
    work_item_id: str | UUID | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List workspace runtime tasks (optionally filtered to one Work item) under FORCE RLS."""

    def _op(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        ws_uuid = UUID(ctx["workspace_id"])
        if work_item_id is not None:
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, work_item_id::text, claim_id::text,
                       task_kind, required_capabilities, input_sha256, audience,
                       author_user_id::text, status, max_attempts, attempt_count,
                       active_lease_generation, completed_attempt_id::text,
                       result_attachment_id::text, result_sha256, created_at, completed_at
                FROM rm.group_runtime_tasks
                WHERE workspace_id = %s AND work_item_id = %s
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                ws_uuid,
                UUID(str(work_item_id)),
                limit,
            )
        else:
            rows = store.query(
                "human",
                """
                SELECT id::text, workspace_id::text, work_item_id::text, claim_id::text,
                       task_kind, required_capabilities, input_sha256, audience,
                       author_user_id::text, status, max_attempts, attempt_count,
                       active_lease_generation, completed_attempt_id::text,
                       result_attachment_id::text, result_sha256, created_at, completed_at
                FROM rm.group_runtime_tasks
                WHERE workspace_id = %s
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                ws_uuid,
                limit,
            )
        return [dict(r) for r in rows]

    return group_isolation._in_workspace_tx(store, session_token, workspace_id, _op)


def lease_runtime_task(
    store: Any,
    *,
    runtime_token: str,
    lease_seconds_override: int | None = None,
) -> dict[str, Any]:
    """Atomically reclaim expired leases and claim one compatible queued task ('lease' scope)."""
    token_hash = group_auth.hash_secret("runtime", runtime_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_lease_runtime_task(%s, %s) AS res",
        token_hash,
        int(lease_seconds_override) if lease_seconds_override is not None else None,
    )
    return _unwrap_rpc(row)


def upload_runtime_result(
    store: Any,
    *,
    runtime_token: str,
    attempt_id: str | UUID,
    lease_generation: int,
    filename: str,
    media_type: str,
    output_bytes: bytes,
    receipt: dict[str, Any],
) -> dict[str, Any]:
    """Upload verified output bytes & receipt for an active lease attempt ('upload' scope)."""
    token_hash = group_auth.hash_secret("runtime", runtime_token)
    output_sha = hashlib.sha256(output_bytes).hexdigest()
    [row] = store.query(
        "human",
        "SELECT rm.group_upload_runtime_result(%s, %s, %s, %s, %s, %s, %s, %s) AS res",
        token_hash,
        UUID(str(attempt_id)),
        int(lease_generation),
        filename.strip()[:255],
        media_type.strip()[:128],
        output_sha,
        output_bytes,
        store.json(receipt),
    )
    return _unwrap_rpc(row)


def complete_runtime_attempt(
    store: Any,
    *,
    runtime_token: str,
    attempt_id: str | UUID,
    lease_generation: int,
    result_sha256: str,
    receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Finalize an active uploaded attempt exactly once ('complete' scope)."""
    token_hash = group_auth.hash_secret("runtime", runtime_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_complete_runtime_attempt(%s, %s, %s, %s, %s) AS res",
        token_hash,
        UUID(str(attempt_id)),
        int(lease_generation),
        result_sha256,
        store.json(receipt) if receipt is not None else None,
    )
    return _unwrap_rpc(row)
