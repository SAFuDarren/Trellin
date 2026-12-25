# Verification-Gated Multi-Route Task Dispatch

Trellin's verification-gated dispatcher (`research_multiplier/workflows/research_dispatch.py`, migration `0100`) executes an approved multi-route research plan under durable PostgreSQL leases, atomic budget reservation, strict scope guards, and independent verifier admission.

## Core Guarantees

1. **Frozen Contract & Route Plans**: `create_run` pins the exact `plan_sha256`, frozen claim contract, formalization packet, optional confirmed Lean statement, approved `basis_version_ids`, permitted providers/tools, and budget ceiling. Each task carries an immutable `contract_snapshot` and `contract_sha256` retained on every attempt.
2. **Atomic Leases & Budget Reservation**: `rm.claim_dispatch_task` uses `FOR UPDATE SKIP LOCKED` to pick eligible tasks by dependency, prerequisite satisfaction, capability, open route status, and remaining budget, reserving the budget slot in `rm.dispatch_attempts` before any model call.
3. **Structured Outcomes & Handoffs**: Every attempt records a structured outcome (`delivery_ready_for_verification`, `missing_prerequisite`, `candidate_refutation`, `budget_exhausted`, `recoverable_runtime_failure`, `out_of_scope_rejected`, or `unknown_provider_outcome`) plus a deterministic handoff referencing exact artifact digests.
4. **Recovery Without Duplication**:
   - Replaying completion on the same `(task_id, generation)` with matching `delivery_sha256` is idempotent and does not duplicate deliveries or budget reservations.
   - Pre-dispatch expired leases are requeued up to `max_attempts`.
   - Expired leases after provider dispatch transition to `unknown_outcome`, retaining the budget reservation and opening a coalesced `unknown_outcome_recovery` researcher blocker.
5. **Independent Verifier Admission (`A2/A3`)**:
   - The coordinator is domain-independent (`TaskVerifier` registry); `lean-core` is the first built-in verifier using native Lean.
   - Admission re-checks the frozen statement, exact target proposition, trusted definition digest, undeclared premises, basis currency, and optional non-vacuity witnesses before admitting any result.
   - A verified counterexample refutes only its candidate and route (recording it in the tried-route ledger) while keeping independent routes and the root claim open.
   - Verified lemmas unlock eligible downstream tasks **exactly once** (`unlocked_once`) and share policy-filtered scoped summaries across routes (`D4`).
6. **Basis Withdrawal & Coalesced Researcher Blockers**:
   - Retiring a used premise (`rm.retire_formal_item`) or retracting a shared result marks affected tasks and transitive dependents `needs_recheck`, prevents stale reuse, and preserves full history.
   - Repeat alerts for the same unresolved blocker coalesce into one actionable item surfaced in the unified Review Inbox (`resolve_dispatch_blocker`), and deterministic replay (`replay_events`) reproduces identical decisions and counts.

## CLI Entry Points

- `research-multiplier dispatch create --packet <UUID> [--statement <UUID>] --plan <file.json> --actor <name> --reason <text>`
- `research-multiplier dispatch list [--status active|paused|completed|stopped|blocked]`
- `research-multiplier dispatch status <run_id>`
- `research-multiplier dispatch pause <run_id> --actor <name> --reason <text>`
- `research-multiplier dispatch resume <run_id> --actor <name> --reason <text>`
- `research-multiplier dispatch recheck <run_id>`
- `research-multiplier dispatch resolve <blocker_id> --action <action> --actor <name> --reason <text>`
