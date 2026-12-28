<!-- SPDX-License-Identifier: Apache-2.0 -->

# Self-Hosted Group Remote Runtimes & Scoped Task Leasing

This document covers the member runtime pairing flow, credential separation, outbound HTTPS worker protocol, capability matching, lease generation fencing, and user file-binding input scoping introduced in migration `0103` (`group_runtime_leases.sql`).

## 1. Pairing & Credential Separation

- Browser sessions (`rm.group_sessions`, secret prefix `session`) and worker runtime credentials (`rm.group_runtime_credentials`, secret prefix `runtime`) are stored in separate tables with distinct domain-separated SHA-256 hashes. Browser session tokens are rejected on `/api/group/v1/runtimes/*` endpoints, and runtime credentials are rejected on `/api/group/v1/workspaces/*` browser endpoints.
- A workspace contributor (`owner`, `admin`, or `member`) issues a **single-use, expiring, scoped pairing token** (`POST /api/group/v1/workspaces/{workspace_id}/runtimes/pairings` or `research-multiplier group pair-runtime`).
- The remote worker connects outbound over **HTTPS only** (`research-multiplier worker connect --server https://...`) and exchanges the pairing token at `POST /api/group/v1/runtimes/pair` (serialized via `SELECT ... FOR UPDATE`, single-use). The host issues an expiring, revocable runtime credential carrying only the authorized subset of scopes (`register`, `heartbeat`, `lease`, `upload`, `complete`).
- Every runtime operation verifies active credential status, expiration, runtime & owner membership revocation, and the exact required scope (`register`, `heartbeat`, `lease`, `upload`, or `complete`).

## 2. Capability Matching, Heartbeats & Workbench Visibility

- Runtimes advertise `capabilities` (`domains`, `lean_version`, `mathlib_sha256`, `plugins`, `model_clis`), `max_concurrency`, and periodic heartbeats (`POST /api/group/v1/runtimes/register`, `POST /api/group/v1/runtimes/heartbeat`, default 15 s).
- `rm.group_runtime_capabilities_match` (mirrored by `group_runtimes.check_runtime_eligibility`) prevents ineligible or at-capacity runtimes from claiming incompatible tasks.
- Workspace members inspect paired runtimes at `GET /api/group/v1/workspaces/{workspace_id}/runtimes` (under forced RLS), showing `owner_user_id`, `owner_email`, `owner_display_name`, effective `status` (`online`, `busy`, `stale`, `revoked`), `capabilities`, `active_leases`, `max_concurrency`, and `last_heartbeat_at`.

## 3. Durable Leases, Generation Fencing & Exactly-Once Completion

- Tasks live in `rm.group_runtime_tasks` with `max_attempts`, `lease_seconds`, and monotonic `active_lease_generation`. Each attempt is recorded in `rm.group_runtime_attempts` with a partial unique index `group_runtime_attempts_one_completed` enforcing **at most one `completed` attempt per task** at the database level.
- When a worker is interrupted after leasing, `rm.group_reclaim_expired_runtime_leases` marks the expired attempt `expired`, decrements runtime load, and returns the task to `queued` while `attempt_count < max_attempts` (otherwise `failed`).
- Revoking a runtime (`POST /api/group/v1/workspaces/{workspace_id}/runtimes/{runtime_id}/revoke`) immediately invalidates all its credentials and supersedes active leases. Stale or revoked workers cannot claim new leases or finalize obsolete attempts (`409 lease.stale` / `401 runtime.revoked`).

## 4. User File Binding & Reviewable Work Item Linkage

- `group_runtimes.create_runtime_task_from_file_binding` reuses `desktop_source.capture_text_files` to read only explicitly approved files matching the verified local directory identity (`source_identity`) and per-file SHA-256 digests, sealing them into `input_scope` with `input_sha256`.
- Lean tasks execute via `VerificationPlugin.verify_remote_input` (`proof/lean_plugin.py`), running the native `lean` compiler on the verified immutable input and returning a signed JSON receipt (`lean_version`, `input_sha256`, `output_sha256`, `receipt_sha256`, `verified`).
- Upon `complete`, the verified output is written to `rm.group_attachments` and linked directly to the task's `work_item_id`, `claim_id`, and `runtime_task.completed` workspace event so reviewers can inspect and review the exact output by digest.
