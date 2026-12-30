# Group contribution provenance

Trellin projects authorized research contributions in a self-hosted group workspace from the
authoritative records persisted by workspace isolation and remote runtime leases:

- **`execution`**: the single completed runtime attempt per task (`group_runtime_attempts_one_completed`).
  Expired, failed, or superseded retries are tracked in `retry_count` and never double-counted.
- **`proof_verification`**: a completed runtime attempt carrying a verified receipt (`receipt_sha256`).
- **`review`**: append-only review records (`approve` or `return`). Earlier reviews for the same
  `(claim_id, work_item_id)` scope are retained with `state: "superseded"`.
- **`acceptance`**: append-only approval records (`decision == "approve"`), reported distinctly from `review`.
- **`sharing`**: append-only single-project import provenance deduplicated by
  `(source_database_id, manifest_sha256)`, keeping the earliest row and recording `repeat_count`.

## Authorization and history rules

All queries run under `rm_human` inside `rm.group_enter_workspace_context` (`SET LOCAL`) so
PostgreSQL `FORCE ROW LEVEL SECURITY` filters withheld (`private` / `reviewers`) and cross-workspace
rows before projection. Rows referencing a withheld parent claim or work item are excluded.
Archiving a claim (`status = 'archived'`) or cancelling a work item (`status = 'cancelled'`) marks
its contribution rows `state: "archived"` without deleting original attribution, imported metadata,
or review history.

## API and CLI

- `GET /api/group/v1/workspaces/{workspace_id}/contributions`
  - Optional query params: `group_by` (`none|member|agent|work`), `kind`, `member_id`, `runtime_id`,
    `work_item_id`, `claim_id`, `include_archived` (`1|0`), `include_superseded` (`1|0`).
- `GET /api/group/v1/workspaces/{workspace_id}/contributions/{kind}/{record_id}`
  - Returns the contribution record plus exact-version authorized evidence (`attempt` + `attachment`,
    `review`, or `import`). Returns `404` when missing or withheld.
- CLI: `research-multiplier group contributions --session-token <token> --workspace-id <uuid> [--group-by member|agent|work] [--kind ...]`

## Workbench UI

The bilingual (English and Simplified Chinese) contribution provenance view is available under
**Team → Group contributions** (`#team/contributions`):

- Connects with a browser-tab-scoped Bearer session token (`sessionStorage`) and optional group host
  URL, discovering authorized workspaces through `GET /api/group/v1/workspaces`.
- Separates deduplicated totals across `execution`, `proof_verification`, `review`, `acceptance`,
  and `sharing`, while displaying retry (`retry_count`) and repeat-import (`repeat_count`) counters
  without double-counting.
- Supports grouping by timeline (`none`), `member`, `agent`, or `work`, filtering by contribution
  kind, member, Agent, or work item, and toggling `superseded` and `archived` history while
  preserving imported attribution and prior review records.
- Selecting any record opens its exact-version evidence inspector via
  `GET /api/group/v1/workspaces/{workspace_id}/contributions/{kind}/{record_id}` and surfaces a clear
  permission notice when a record is withheld (`403`/`404`) or a session expires (`401`).
