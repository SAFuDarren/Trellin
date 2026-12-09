# Agent Eligibility and Match Reasons

Trellin resolves Agent eligibility for offered Research Issues through one shared decision module: `research_multiplier.workflows.workbench_agent_eligibility`. Both author-facing Work previews (`POST /api/research-issues/eligibility`) and downstream claim revalidation (#375) call the same decision logic without invoking any model provider or granting execution (`execution_authorized: false`).

## Authoritative Team and Runtime Records

Eligibility never trusts display names, free-text instructions, or model strings alone. Every candidate Agent is resolved by stable workspace identity `(workspace_id, id)` and its current `revision`:

| Source | Authoritative Fields | Purpose |
| --- | --- | --- |
| Workspace Team profiles (`team_agents`) | `workspace_id`, `id`, `revision`, `connection_id`, optional structured `capabilities`, optional structured `tools` | Stable Agent identity, optimistic revision check, and declared structured capability/tool IDs. Profiles without explicit `capabilities`/`tools` inherit only the bounded baseline work set (`work.read`, `input-pin.read`, `delivery.read`, `research.draft`, `delivery.review`; tools `read_work`, `read_input_pins`, `read_delivery`). |
| Model connection registry (`model_connections`) | `id`, `status`, `fingerprint`, resolved `ModelConfig` (`provider`, `model`, `private`, `base_url`, `adapter_factory`) | Runtime availability (`status` in `connected`/`untested` with non-empty fingerprint), enforced hard-limit transport check (built-in structured HTTP transports only; CLI and custom adapters fail `runtime.hard_limit_unavailable`), local-only source route check, and billing route fingerprint. |
| Offered Research Issue (`rm.read_research_offers`) | `id`, `direction.required_capabilities`, `direction.proof_note`, `inputs`, `offer_fingerprint` | Exact direction and pinned input digests to match against. |
| Project monthly budget (`rm.project_model_limits`, `rm.project_model_tariffs`, `rm.project_model_months`) | `project_budget.would_exceed_monthly_limit(store, billing_route_sha256)` | Rejects any Agent whose billing route would exceed the active UTC monthly cap before execution is approved or claimed. |
| Recorded Agent work outcomes (`rm.list_agent_work`) | Non-archived `accepted` task counts keyed by `spec.agent_id` | Preference-only ordering signal; never overrides a hard eligibility check. |

## Hard Checks vs. Preference Ordering

### Hard Eligibility Checks

Every hard check must pass. Any failure places the Agent in `ineligible` with deterministic `reason_codes`:

1. **Identity and scope**: `identity.workspace_denied`, `identity.not_found`, `profile.stale_revision`.
2. **Offer input readiness**: `context.inputs_not_ready` when pinned source inputs changed/are unavailable or a referenced proof note is stale.
3. **Runtime readiness**: `runtime.scheduler_unavailable` (when `require_scheduler=true` and `RM_SCHEDULER_DSN` is absent), `runtime.connection_unavailable`, `runtime.hard_limit_unavailable`.
4. **Allowed context and permissions**:
   - `context.local_only_required` when `input-content.read` is requested without pinned inputs or on a non-local model route. Declaring `input-content.read` in a cloud Agent profile never bypasses this rule.
   - `context.external_denied` when `allow_external=false` and the resolved connection is non-private.
5. **Structured capability and tool match**: `capability.unsupported`, `tool.unsupported`.
6. **Project budget**: `budget.exhausted`.

When no Agent is eligible, the preview reports `open_reason_code` (`no_agents_configured`, the single shared blocker code if all Agents failed for the same primary reason, or `all_agents_ineligible`).

### Preference Ordering

Among Agents that pass all hard checks, deterministic ordering favors:

1. More explicit `required_capabilities` matches declared in the Agent's structured `capabilities`.
2. More explicit `required_tools` matches declared in the Agent's structured `tools`.
3. Higher count of non-archived `accepted` deliveries in this workspace (`recorded_accepted_outcomes`).
4. Fewer extra unrelated declared capabilities (specialists over broad generalists).
5. Deterministic tie-break on `(agent_name.casefold(), agent_id)`, so profiles sharing one model or one display name remain unambiguous.

## Downstream Claim Revalidation (#375) and Privacy Boundary

Downstream claim flows call `check_agent_eligibility(...)` with:

- The authenticated caller's `workspace_id`, `agent_id`, and `expected_revision`.
- The current persisted offer and `offer_fingerprint`.
- `require_scheduler=True` and live `project_budget.would_exceed_monthly_limit`.

Neither `check_agent_eligibility` nor `resolve_agent_eligibility` includes private issue content (`title`, `question`, `deliverable`, `acceptance_criteria`, `proof_note`, or file contents) in per-Agent decision records, ensuring ineligible Agents never see private Work text.
