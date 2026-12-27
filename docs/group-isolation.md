<!-- SPDX-License-Identifier: Apache-2.0 -->

# Self-Hosted Group Workspace Isolation & Permissions

This document defines the forced Row-Level Security (RLS) boundary, transaction-local verified workspace context (`SET LOCAL`), per-action permission matrix, and read-only single-project import flow introduced in migration `0102` (`group_workspace_rls.sql`).

## 1. Forced RLS & Transaction-Local Workspace Context

Every workspace-owned resource table enables both `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`:

- `rm.group_claims`
- `rm.group_proof_dependencies`
- `rm.group_attachments`
- `rm.group_work_items`
- `rm.group_reviews`
- `rm.group_workspace_events`
- `rm.group_workspace_imports`

Application queries execute under the non-superuser `rm_human` role inside a single transaction after calling `rm.group_enter_workspace_context(session_token_sha256, workspace_id)`. That function verifies the active, unrevoked session and workspace membership and writes `rm.ctx_workspace_id`, `rm.ctx_token_sha256`, `rm.ctx_user_id`, `rm.ctx_role`, and `rm.ctx_session_id` via `set_config(..., true)` (`SET LOCAL`).

- Transaction-local settings clear automatically at `COMMIT` or `ROLLBACK`, preventing cross-request leakage across pooled connections.
- Even if a caller executes raw `SET LOCAL rm.ctx_workspace_id` without a valid session token hash, every RLS policy invokes `rm.rls_active_context(workspace_id)` to re-verify `rm.ctx_token_sha256` against active, non-expired, unrevoked `group_sessions` and `group_memberships`.
- Every `SELECT` policy combines explicit `workspace_id = <validated rm.ctx_workspace_id>` with `rm.rls_can_view(...)` so PostgreSQL pushes `workspace_id` into `(workspace_id, ...)` B-tree index scans at workspace scale (verified at 100 workspaces via `EXPLAIN (FORMAT JSON)`).

## 2. Membership Role & Audience Permission Matrix

| Action | Allowed Roles | Audience Enforcement |
| --- | --- | --- |
| `view` | `owner`, `admin`, `member`, `viewer` | `workspace`: all workspace members; `reviewers`: `owner`, `admin`, or row author; `private`: `owner` or row author. |
| `contribute` | `owner`, `admin`, `member` | Author must match active session user; `viewer` denied (`403` / SQLSTATE `42501`). |
| `review` | `owner`, `admin` | Reviewer must match active session user; `member` and `viewer` denied (`403` / SQLSTATE `42501`). |

Protected HTTP endpoints under `GroupAuthServer`:

- `GET/POST /api/group/v1/workspaces/{workspace_id}/claims` (keyset pagination via `cursor` + `limit`)
- `GET /api/group/v1/workspaces/{workspace_id}/claims/{claim_id}`
- `GET/POST /api/group/v1/workspaces/{workspace_id}/claims/{claim_id}/dependencies`
- `POST /api/group/v1/workspaces/{workspace_id}/attachments` & `GET /api/group/v1/workspaces/{workspace_id}/attachments/{attachment_id}`
- `GET/POST /api/group/v1/workspaces/{workspace_id}/work` & `GET /api/group/v1/workspaces/{workspace_id}/work/{work_id}`
- `GET/POST /api/group/v1/workspaces/{workspace_id}/reviews`
- `GET /api/group/v1/workspaces/{workspace_id}/events`

Denied mutations and retried revoked operations abort their transaction cleanly and leave persisted history and row counts intact.

## 3. Read-Only Single-Project Database Import

`group_isolation.import_single_project_database` (also exposed via `research-multiplier group import-project`) opens the source single-project PostgreSQL database with `conn.read_only = True` inside a read-only transaction, reads `rm.database_identity`, frozen `rm.claims` (`contract_sha256 IS NOT NULL`), frozen basis items (`rm.packet_basis_items` + `rm.formal_item_versions`), claim dependency edges (`rm.claim_edges`), `rm.evidence`, and human `rm.decisions` (`approve`/`return`), imports them into the target group workspace under verified `owner`/`admin` RLS context, verifies exact counts and immutable `manifest_sha256`, and records an append-only receipt in `rm.group_workspace_imports`. The original single-project database and local project path remain untouched.
