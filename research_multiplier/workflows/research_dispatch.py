# SPDX-License-Identifier: Apache-2.0
"""Verification-gated multi-route research task dispatch, recovery, and replay (#365).

Domain-independent coordinator (A2/A3) using durable PostgreSQL leases, atomic
budget reservation, exact contract/basis pinning (B5-B7), D4 model-exposure
enforcement, native Lean verification as the first verifier, and coalesced
researcher decision blockers.
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import re
from typing import Any, Callable, Protocol
from uuid import UUID, uuid4

from research_multiplier.policy import basis as policy_basis
from research_multiplier.protocol import verification_plugins
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.postgres import Store


_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_VALID_OUTCOMES = frozenset(
    {
        "delivery_ready_for_verification",
        "missing_prerequisite",
        "candidate_refutation",
        "budget_exhausted",
        "recoverable_runtime_failure",
    }
)


class DispatchError(ValueError):
    """Actionable error in verification-gated research task dispatch."""


class DispatchScopeError(DispatchError):
    """Raised before dispatch when a provider, tool, or basis item is outside approved scope."""


@dataclass(frozen=True)
class WorkerReply:
    """Structured outcome returned by a worker for a leased task attempt."""

    outcome: str
    provider: str
    model_id: str = "recorded-fixture"
    tools_used: tuple[str, ...] = ()
    delivery: dict[str, Any] | None = None
    missing_prerequisite: str | None = None
    reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationVerdict:
    """Independent verifier admission decision for a recorded delivery."""

    verdict: str  # "admitted" | "rejected" | "refuted"
    reason: str
    receipt_id: str | None = None
    receipt_sha256: str | None = None
    lemma_id: str | None = None
    used_basis_ids: tuple[str, ...] = ()
    summary: str | None = None
    retryable: bool = False


class TaskVerifier(Protocol):
    """Domain-independent verification hook (A3) invoked automatically on deliveries."""

    def verify(
        self,
        store: Store,
        snapshot: dict[str, Any],
        task: dict[str, Any],
        attempt: dict[str, Any],
        delivery: dict[str, Any],
        *,
        lean: str | None = None,
        mathlib_project: Any = None,
        output: Any = None,
    ) -> VerificationVerdict: ...


WorkerCallback = Callable[[dict[str, Any]], WorkerReply]


def canonical_sha256(value: Any) -> str:
    """Deterministic SHA-256 over canonical UTF-8 JSON."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _normalize_prop(text: str) -> str:
    return " ".join(text.split())


def installed(store: Any, *, role: str = "human") -> bool:
    """Return True when migration 0100 dispatch tables are installed."""
    rows = store.query(role, "SELECT to_regclass('rm.dispatch_runs') IS NOT NULL AS ok")
    return bool(rows and rows[0]["ok"])


def validate_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Validate a recorded route plan (from #358 or fixture) before approval."""
    if not isinstance(plan, dict):
        raise DispatchError("Route plan must be a JSON object.")
    routes = plan.get("routes")
    tasks = plan.get("tasks")
    if not isinstance(routes, list) or not routes:
        raise DispatchError("Route plan must declare at least one route.")
    if not isinstance(tasks, list) or not tasks:
        raise DispatchError("Route plan must declare at least one task.")

    route_keys: set[str] = set()
    clean_routes: list[dict[str, Any]] = []
    for item in routes:
        if not isinstance(item, dict):
            raise DispatchError("Each route entry must be an object.")
        key = item.get("route_key")
        title = item.get("title")
        strategy = item.get("strategy", "structured")
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key) or key in route_keys:
            raise DispatchError(f"Invalid or duplicate route_key: {key!r}")
        if not isinstance(title, str) or not title.strip():
            raise DispatchError(f"Route {key!r} requires a non-empty title.")
        if not isinstance(strategy, str) or not strategy.strip():
            raise DispatchError(f"Route {key!r} requires a non-empty strategy.")
        route_keys.add(key)
        clean_routes.append({"route_key": key, "title": title.strip(), "strategy": strategy.strip()})

    permitted_providers = list(dict.fromkeys(plan.get("permitted_providers") or []))
    permitted_tools = list(dict.fromkeys(plan.get("permitted_tools") or []))
    if any(not isinstance(p, str) or not p.strip() for p in permitted_providers):
        raise DispatchError("permitted_providers must contain non-empty strings.")
    if any(not isinstance(t, str) or not t.strip() for t in permitted_tools):
        raise DispatchError("permitted_tools must contain non-empty strings.")

    max_model_calls = plan.get("max_model_calls", 8)
    max_parallel = plan.get("max_parallel", 2)
    max_attempts_per_task = plan.get("max_attempts_per_task", 3)
    if type(max_model_calls) is not int or not 0 <= max_model_calls <= 1000:
        raise DispatchError("max_model_calls must be an integer between 0 and 1000.")
    if type(max_parallel) is not int or not 1 <= max_parallel <= 8:
        raise DispatchError("max_parallel must be an integer between 1 and 8.")
    if type(max_attempts_per_task) is not int or not 1 <= max_attempts_per_task <= 8:
        raise DispatchError("max_attempts_per_task must be an integer between 1 and 8.")

    task_keys: set[str] = set()
    clean_tasks: list[dict[str, Any]] = []
    for item in tasks:
        if not isinstance(item, dict):
            raise DispatchError("Each task entry must be an object.")
        task_key = item.get("task_key")
        route_key = item.get("route_key")
        if not isinstance(task_key, str) or not _KEY_RE.fullmatch(task_key) or task_key in task_keys:
            raise DispatchError(f"Invalid or duplicate task_key: {task_key!r}")
        if route_key not in route_keys:
            raise DispatchError(f"Task {task_key!r} references unknown route_key {route_key!r}.")
        role = item.get("role", "prover")
        cap = item.get("required_capability", "lean.prove")
        target_kind = item.get("target_kind", "lemma")
        target_prop = item.get("target_proposition")
        expected_artifact = item.get("expected_artifact", "lean_proof_candidate")
        verification_rule = item.get("verification_rule", f"lean_{target_kind}")
        if target_kind not in {"lemma", "reduction", "counterexample", "goal", "obligation", "custom"}:
            raise DispatchError(f"Task {task_key!r} has unsupported target_kind {target_kind!r}.")
        if not isinstance(target_prop, str) or not target_prop.strip():
            raise DispatchError(f"Task {task_key!r} requires a non-empty target_proposition.")

        task_providers = list(dict.fromkeys(item.get("permitted_providers") or permitted_providers))
        task_tools = list(dict.fromkeys(item.get("permitted_tools") or permitted_tools))
        if permitted_providers and not set(task_providers) <= set(permitted_providers):
            raise DispatchError(f"Task {task_key!r} declares providers outside the plan's permitted_providers.")
        if permitted_tools and not set(task_tools) <= set(permitted_tools):
            raise DispatchError(f"Task {task_key!r} declares tools outside the plan's permitted_tools.")

        deps = list(dict.fromkeys(item.get("depends_on") or []))
        if task_key in deps:
            raise DispatchError(f"Task {task_key!r} cannot depend on itself.")

        clean_task: dict[str, Any] = {
            "task_key": task_key,
            "route_key": route_key,
            "role": str(role).strip(),
            "required_capability": str(cap).strip(),
            "target_kind": target_kind,
            "target_proposition": target_prop.strip(),
            "expected_artifact": str(expected_artifact).strip(),
            "verification_rule": str(verification_rule).strip(),
            "permitted_providers": task_providers,
            "permitted_tools": task_tools,
            "depends_on": deps,
            "requires_non_vacuity": bool(item.get("requires_non_vacuity", False)),
            "applicability_witness": item.get("applicability_witness"),
            "priority": int(item.get("priority", 0)),
            "max_attempts": int(item.get("max_attempts", max_attempts_per_task)),
            "budget_calls": int(item.get("budget_calls", 1)),
        }
        task_keys.add(task_key)
        clean_tasks.append(clean_task)

    for task in clean_tasks:
        unknown = set(task["depends_on"]) - task_keys
        if unknown:
            raise DispatchError(f"Task {task['task_key']!r} depends on unknown task(s): {sorted(unknown)}")

    # Cycle detection (DFS).
    adj = {t["task_key"]: t["depends_on"] for t in clean_tasks}
    state: dict[str, int] = {}

    def _visit(node: str) -> None:
        state[node] = 1
        for dep in adj[node]:
            if state.get(dep) == 1:
                raise DispatchError("Route plan task dependencies contain a cycle.")
            if state.get(dep, 0) == 0:
                _visit(dep)
        state[node] = 2

    for key in adj:
        if state.get(key, 0) == 0:
            _visit(key)

    return {
        "verifier_kind": str(plan.get("verifier_kind", "lean-core")).strip(),
        "permitted_providers": permitted_providers,
        "permitted_tools": permitted_tools,
        "max_model_calls": max_model_calls,
        "max_parallel": max_parallel,
        "max_attempts_per_task": max_attempts_per_task,
        "routes": clean_routes,
        "tasks": clean_tasks,
        "plan_source": plan.get("plan_source", "recorded-fixture"),
    }


def enforce_dispatch_scope(
    run: dict[str, Any],
    task: dict[str, Any],
    *,
    provider: str,
    tools: list[str] | tuple[str, ...],
) -> None:
    """Reject out-of-scope providers or tools BEFORE model dispatch (D4)."""
    run_providers = set(run.get("permitted_providers") or [])
    task_providers = set(task.get("permitted_providers") or [])
    if provider not in run_providers:
        raise DispatchScopeError(f"Provider {provider!r} is outside approved run scope ({sorted(run_providers)}).")
    if task_providers and provider not in task_providers:
        raise DispatchScopeError(
            f"Provider {provider!r} is outside approved task scope for {task['task_key']!r} ({sorted(task_providers)})."
        )
    run_tools = set(run.get("permitted_tools") or [])
    task_tools = set(task.get("permitted_tools") or [])
    requested = set(tools)
    unauthorized_run = sorted(requested - run_tools)
    if unauthorized_run:
        raise DispatchScopeError(f"Tool(s) {unauthorized_run} are outside approved run scope ({sorted(run_tools)}).")
    if task_tools:
        unauthorized_task = sorted(requested - task_tools)
        if unauthorized_task:
            raise DispatchScopeError(f"Tool(s) {unauthorized_task} are outside task scope for {task['task_key']!r}.")


def build_worker_context(
    snapshot: dict[str, Any],
    task: dict[str, Any],
    attempt: dict[str, Any],
    *,
    provider_is_public: bool = True,
) -> dict[str, Any]:
    """Assemble exact authorized inputs, route-local prior attempts, and policy-filtered shared results."""
    run = snapshot["run"]
    route_key = task["route_key"]

    # Preserve route-specific attempts locally (never leak another route's raw failed attempts).
    route_task_ids = {t["id"] for t in snapshot["tasks"] if t["route_key"] == route_key}
    route_prior_attempts = [
        {
            "attempt_id": a["id"],
            "task_id": a["task_id"],
            "generation": a["generation"],
            "state": a["state"],
            "outcome": a["outcome"],
            "missing_prerequisite": a["missing_prerequisite"],
            "verification_status": a["verification_status"],
            "verification_reason": a["verification_reason"],
        }
        for a in snapshot["attempts"]
        if a["task_id"] in route_task_ids and a["id"] != attempt["id"]
    ]

    # Share verified cross-route summaries respecting D4 exposure and retraction status.
    shared_results = [
        {
            "id": s["id"],
            "source_route_key": s["source_route_key"],
            "proposition": s["proposition"],
            "summary": s["summary"],
            "receipt_id": s["receipt_id"],
            "receipt_sha256": s["receipt_sha256"],
            "lemma_id": s["lemma_id"],
        }
        for s in snapshot["shared_results"]
        if not s["retracted"] and (not provider_is_public or s["sensitivity"] == "public")
    ]

    return {
        "run_id": run["id"],
        "claim_id": run["claim_id"],
        "contract_sha256": run["contract_sha256"],
        "packet_id": run["packet_id"],
        "packet_sha256": run["packet_sha256"],
        "statement_id": run.get("statement_id"),
        "statement_sha256": run.get("statement_sha256"),
        "basis_version_ids": list(run.get("basis_version_ids") or []),
        "route_key": route_key,
        "task_id": task["id"],
        "task_key": task["task_key"],
        "attempt_id": attempt["id"],
        "generation": attempt["generation"],
        "work_item": attempt["work_item_snapshot"],
        "work_item_sha256": attempt["work_item_sha256"],
        "permitted_providers": list(task.get("permitted_providers") or run.get("permitted_providers") or []),
        "permitted_tools": list(task.get("permitted_tools") or run.get("permitted_tools") or []),
        "route_prior_attempts": route_prior_attempts,
        "shared_results": shared_results,
    }


def check_delivery_fidelity(
    run: dict[str, Any],
    task: dict[str, Any],
    delivery: dict[str, Any],
    *,
    expected_trusted_source_sha256: str | None = None,
    retired_basis_ids: set[str] | None = None,
) -> str | None:
    """Return an error reason if a delivery weakens the target, mutates definitions, or adds premises."""
    if not isinstance(delivery, dict):
        return "Delivery payload must be a JSON object."

    if "target_proposition" in delivery:
        delivered_prop = delivery.get("target_proposition")
        if not isinstance(delivered_prop, str) or _normalize_prop(delivered_prop) != _normalize_prop(
            task["target_proposition"]
        ):
            return (
                f"Rejected weaker or altered target proposition: expected {task['target_proposition']!r}, "
                f"got {delivered_prop!r}."
            )

    if delivery.get("added_premises") or delivery.get("extra_premises"):
        return "Rejected delivery that adds undeclared premises outside the frozen task contract."

    if delivery.get("modified_definitions") or delivery.get("changed_definitions"):
        return "Rejected delivery that modifies trusted definitions."

    if expected_trusted_source_sha256 is not None and "trusted_source_sha256" in delivery:
        if delivery["trusted_source_sha256"] != expected_trusted_source_sha256:
            return "Rejected delivery built against a changed trusted definition source digest."

    approved_basis = set(run.get("basis_version_ids") or [])
    used_basis = delivery.get("basis_version_ids") or []
    if not isinstance(used_basis, list):
        return "basis_version_ids in delivery must be a list."
    if approved_basis and used_basis:
        unapproved = sorted(set(str(x) for x in used_basis) - approved_basis)
        if unapproved:
            return f"Rejected delivery referencing unapproved basis version(s): {unapproved}."

    if retired_basis_ids:
        retired_used = sorted((set(str(x) for x in used_basis) | approved_basis) & retired_basis_ids)
        if retired_used:
            return f"Rejected delivery depending on retracted/withdrawn basis version(s): {retired_used}."

    if task.get("requires_non_vacuity"):
        witness = delivery.get("non_vacuity_witness")
        expected_witness = task.get("applicability_witness")
        if not isinstance(witness, dict) or not witness.get("verified_example"):
            return "Rejected delivery missing required non-vacuity / applicability witness."
        if expected_witness and witness.get("witness_name") != expected_witness:
            return f"Non-vacuity witness mismatch: expected {expected_witness!r}."

    return None


class _PluginTaskVerifier:
    """Adapter delegating dispatch verification to an A3 VerificationPlugin."""

    def __init__(self, domain: str):
        self.domain = domain

    def verify(
        self,
        store: Store,
        snapshot: dict[str, Any],
        task: dict[str, Any],
        attempt: dict[str, Any],
        delivery: dict[str, Any],
        *,
        lean: str | None = None,
        mathlib_project: Any = None,
        output: Any = None,
    ) -> VerificationVerdict:
        plugin = verification_plugins.get(self.domain)
        if plugin.verify_dispatch_delivery is None:
            raise DispatchError(f"Verification plugin {self.domain!r} does not implement dispatch verification.")
        raw = plugin.verify_dispatch_delivery(
            store,
            snapshot,
            task,
            attempt,
            delivery,
            fidelity_check=check_delivery_fidelity,
            canonical_sha256=canonical_sha256,
            lean=lean,
            mathlib_project=mathlib_project,
            output=output,
        )
        return VerificationVerdict(
            verdict=raw["verdict"],
            reason=raw["reason"],
            receipt_id=raw.get("receipt_id"),
            receipt_sha256=raw.get("receipt_sha256"),
            lemma_id=raw.get("lemma_id"),
            used_basis_ids=tuple(raw.get("used_basis_ids") or ()),
            summary=raw.get("summary"),
            retryable=bool(raw.get("retryable", False)),
        )


_VERIFIERS: dict[str, TaskVerifier] = {}


def register_verifier(name: str, verifier: TaskVerifier) -> None:
    """Register a custom domain verifier for verification-gated dispatch (A3)."""
    if not name or not name.strip():
        raise DispatchError("Verifier name must be non-empty.")
    _VERIFIERS[name.strip()] = verifier


def get_verifier(name: str) -> TaskVerifier:
    verifier = _VERIFIERS.get(name)
    if verifier is not None:
        return verifier
    return _PluginTaskVerifier(name)


def create_run(
    store: Store,
    *,
    packet_id: str | UUID,
    plan: dict[str, Any],
    approved_by: str,
    approval_reason: str,
    statement_id: str | UUID | None = None,
    policy_id: str | UUID | None = None,
    offer_id: str | UUID | None = None,
    basis_version_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Approve and persist a verification-gated multi-route dispatch run."""
    clean = validate_plan(plan)
    bindings = store.query("human", "SELECT workspace_id FROM rm.current_workspace_binding()")
    if not bindings or not bindings[0]["workspace_id"]:
        raise DispatchError("A bound workspace is required to create a dispatch run.")
    workspace_id = bindings[0]["workspace_id"]

    packet_uuid = UUID(str(packet_id))
    stmt_uuid = UUID(str(statement_id)) if statement_id else None
    policy_uuid = UUID(str(policy_id)) if policy_id else None
    offer_uuid = UUID(str(offer_id)) if offer_id else None

    if basis_version_ids is None:
        rows = policy_basis.versions(store, "human", packet_uuid)
        resolved_basis = [row["id"] for row in rows]
    else:
        resolved_basis = [str(UUID(str(item))) for item in basis_version_ids]

    plan_sha = canonical_sha256(clean)
    tasks_payload: list[dict[str, Any]] = []
    for task in clean["tasks"]:
        contract = {
            "plan_sha256": plan_sha,
            "packet_id": str(packet_uuid),
            "statement_id": str(stmt_uuid) if stmt_uuid else None,
            "basis_version_ids": resolved_basis,
            "route_key": task["route_key"],
            "task_key": task["task_key"],
            "role": task["role"],
            "required_capability": task["required_capability"],
            "target_kind": task["target_kind"],
            "target_proposition": task["target_proposition"],
            "expected_artifact": task["expected_artifact"],
            "verification_rule": task["verification_rule"],
            "permitted_providers": task["permitted_providers"],
            "permitted_tools": task["permitted_tools"],
            "depends_on": task["depends_on"],
            "requires_non_vacuity": task["requires_non_vacuity"],
            "applicability_witness": task["applicability_witness"],
            "budget_calls": task["budget_calls"],
            "max_attempts": task["max_attempts"],
        }
        tasks_payload.append(
            {
                **task,
                "contract_snapshot": contract,
                "contract_sha256": canonical_sha256(contract),
            }
        )

    [row] = store.query(
        "human",
        """
        SELECT rm.create_dispatch_run(
            %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[], %s::text[], %s::text[],
            %s, %s, %s, %s, %s, %s, %s
        ) AS snapshot
        """,
        workspace_id,
        packet_uuid,
        stmt_uuid,
        policy_uuid,
        offer_uuid,
        clean["verifier_kind"],
        plan_sha,
        store.json(clean),
        resolved_basis,
        clean["permitted_providers"],
        clean["permitted_tools"],
        clean["max_model_calls"],
        clean["max_parallel"],
        clean["max_attempts_per_task"],
        store.json(clean["routes"]),
        store.json(tasks_payload),
        approved_by,
        approval_reason,
    )
    return row["snapshot"]


def snapshot(store: Store, run_id: str | UUID, *, role: str = "human") -> dict[str, Any]:
    """Read the complete persisted snapshot of a dispatch run."""
    [row] = store.query(role, "SELECT rm.snapshot_dispatch_run(%s) AS snapshot", UUID(str(run_id)))
    if not row["snapshot"]:
        raise DispatchError(f"Dispatch run {run_id} was not found.")
    return row["snapshot"]


def list_runs(store: Store, *, status: str | None = None, role: str = "human") -> list[dict[str, Any]]:
    bindings = store.query(role, "SELECT workspace_id FROM rm.current_workspace_binding()")
    if not bindings or not bindings[0]["workspace_id"]:
        return []
    [row] = store.query(
        role,
        "SELECT rm.list_dispatch_runs(%s, %s) AS items",
        bindings[0]["workspace_id"],
        status,
    )
    return list(row["items"])


def pause_run(store: Store, run_id: str | UUID, *, actor: str, reason: str) -> dict[str, Any]:
    [row] = store.query(
        "human",
        "SELECT rm.set_dispatch_run_status(%s, 'paused', %s, %s) AS snapshot",
        UUID(str(run_id)),
        actor,
        reason,
    )
    return row["snapshot"]


def resume_run(store: Store, run_id: str | UUID, *, actor: str, reason: str) -> dict[str, Any]:
    [row] = store.query(
        "human",
        "SELECT rm.set_dispatch_run_status(%s, 'active', %s, %s) AS snapshot",
        UUID(str(run_id)),
        actor,
        reason,
    )
    return row["snapshot"]


def stop_run(store: Store, run_id: str | UUID, *, actor: str, reason: str) -> dict[str, Any]:
    [row] = store.query(
        "human",
        "SELECT rm.set_dispatch_run_status(%s, 'stopped', %s, %s) AS snapshot",
        UUID(str(run_id)),
        actor,
        reason,
    )
    return row["snapshot"]


def recheck_basis(store: Store, run_id: str | UUID, *, role: str = "human") -> dict[str, Any]:
    [row] = store.query(role, "SELECT rm.recheck_dispatch_run_basis(%s) AS report", UUID(str(run_id)))
    return row["report"]


def retract_shared_result(store: Store, shared_id: str | UUID, *, reason: str) -> dict[str, Any]:
    [row] = store.query(
        "human",
        "SELECT rm.retract_dispatch_shared_result(%s, %s) AS report",
        UUID(str(shared_id)),
        reason,
    )
    return row["report"]


def open_blocker(
    store: Store,
    run_id: str | UUID,
    *,
    blocker_key: str,
    kind: str,
    goal_summary: str,
    reason: str,
    affected_task_ids: list[str | UUID],
    available_actions: list[str],
    role: str = "scheduler",
) -> dict[str, Any]:
    [row] = store.query(
        role,
        "SELECT rm.upsert_dispatch_blocker(%s, %s, %s, %s, %s, %s::uuid[], %s::text[]) AS blocker",
        UUID(str(run_id)),
        blocker_key,
        kind,
        goal_summary,
        reason,
        [str(UUID(str(item))) for item in affected_task_ids],
        available_actions,
    )
    return row["blocker"]


def resolve_blocker(
    store: Store,
    blocker_id: str | UUID,
    *,
    action: str,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    [row] = store.query(
        "human",
        "SELECT rm.resolve_dispatch_blocker(%s, %s, %s, %s) AS blocker",
        UUID(str(blocker_id)),
        action,
        actor,
        reason,
    )
    return row["blocker"]


def expire_leases(store: Store, run_id: str | UUID, *, role: str = "scheduler") -> int:
    [row] = store.query(role, "SELECT rm.expire_dispatch_leases(%s) AS count", UUID(str(run_id)))
    return int(row["count"])


def claim_next_task(
    store: Store,
    run_id: str | UUID,
    *,
    worker_owner: str | None = None,
    lease_seconds: int = 120,
    capabilities: list[str] | None = None,
    route_key: str | None = None,
) -> dict[str, Any] | None:
    """Atomically lease the next eligible task and reserve its budget slot."""
    owner = worker_owner or f"worker-{uuid4()}"
    [row] = store.query(
        "scheduler",
        "SELECT rm.claim_dispatch_task(%s, %s, %s, %s::text[], %s) AS leased",
        UUID(str(run_id)),
        owner,
        lease_seconds,
        capabilities,
        route_key,
    )
    return row["leased"]


def mark_attempt_dispatched(
    store: Store,
    attempt_id: str | UUID,
    *,
    worker_owner: str,
    provider: str,
    model_id: str,
    tools_used: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    [row] = store.query(
        "scheduler",
        "SELECT rm.mark_dispatch_attempt_dispatched(%s, %s, %s, %s, %s::text[]) AS attempt",
        UUID(str(attempt_id)),
        worker_owner,
        provider,
        model_id,
        list(tools_used),
    )
    return row["attempt"]


def record_attempt_outcome(
    store: Store,
    attempt_id: str | UUID,
    *,
    worker_owner: str,
    outcome: str,
    reason: str = "",
    delivery: dict[str, Any] | None = None,
    handoff: dict[str, Any] | None = None,
    missing_prerequisite: str | None = None,
    usage: dict[str, Any] | None = None,
    recover_owner: bool = False,
) -> dict[str, Any]:
    """Persist structured attempt outcome and archive delivery bytes with SHA-256."""
    delivery_sha: str | None = None
    delivery_uri: str | None = None
    if delivery is not None:
        archive = Artifacts(paths.object_store(), workspace=False)
        ref = archive.put(delivery)
        delivery_sha = ref["sha256"]
        delivery_uri = ref["uri"]
        if isinstance(handoff, dict):
            handoff = {**handoff, "delivery_sha256": delivery_sha, "delivery_artifact_uri": delivery_uri}

    [row] = store.query(
        "scheduler",
        """
        SELECT rm.record_dispatch_attempt_outcome(
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        ) AS result
        """,
        UUID(str(attempt_id)),
        worker_owner,
        outcome,
        reason or None,
        delivery_sha,
        delivery_uri,
        store.json(delivery) if delivery is not None else None,
        store.json(handoff) if handoff is not None else None,
        missing_prerequisite,
        store.json(usage) if usage is not None else None,
        recover_owner,
    )
    return row["result"]


def verify_attempt(
    store: Store,
    run_id: str | UUID,
    attempt_id: str | UUID,
    *,
    verifier: TaskVerifier | None = None,
    lean: str | None = None,
    mathlib_project: Any = None,
    output: Any = None,
) -> dict[str, Any]:
    """Run the configured independent verifier on a completed delivery and record admission."""
    snap = snapshot(store, run_id, role="verifier")
    attempt = next((a for a in snap["attempts"] if a["id"] == str(attempt_id)), None)
    if attempt is None:
        raise DispatchError(f"Attempt {attempt_id} not found in run {run_id}.")
    task = next((t for t in snap["tasks"] if t["id"] == attempt["task_id"]), None)
    if task is None:
        raise DispatchError(f"Task {attempt['task_id']} not found in run {run_id}.")

    if attempt.get("verification_status") in {"admitted", "refuted"}:
        return {
            "attempt": attempt,
            "task": task,
            "unlocked_task_ids": [],
            "unblocked_task_ids": [],
            "replayed": True,
            "verdict": attempt["verification_status"],
            "reason": attempt.get("verification_reason") or "",
        }

    chosen = verifier or get_verifier(snap["run"]["verifier_kind"])
    delivery = attempt.get("delivery_payload") or {}
    verdict = chosen.verify(
        store,
        snap,
        task,
        attempt,
        delivery,
        lean=lean,
        mathlib_project=mathlib_project,
        output=output,
    )
    [row] = store.query(
        "verifier",
        """
        SELECT rm.record_dispatch_verification(
            %s, %s, %s, %s, %s, %s, %s::uuid[], %s, %s
        ) AS result
        """,
        UUID(str(attempt_id)),
        verdict.verdict,
        verdict.reason,
        UUID(verdict.receipt_id) if verdict.receipt_id else None,
        verdict.receipt_sha256,
        UUID(verdict.lemma_id) if verdict.lemma_id else None,
        list(verdict.used_basis_ids),
        verdict.summary,
        verdict.retryable,
    )
    return {**row["result"], "verdict": verdict.verdict, "reason": verdict.reason}


def execute_leased_task(
    store: Store,
    leased: dict[str, Any],
    worker: WorkerCallback,
    *,
    provider: str | None = None,
    requested_tools: list[str] | tuple[str, ...] = (),
    provider_is_public: bool = True,
    verifier: TaskVerifier | None = None,
    auto_verify: bool = True,
    lean: str | None = None,
    mathlib_project: Any = None,
    output: Any = None,
) -> dict[str, Any]:
    """Run scope check, execute worker callback, record handoff, and auto-verify delivery."""
    run = leased["run"]
    task = leased["task"]
    attempt = leased["attempt"]
    owner = attempt["worker_owner"]

    # Pre-dispatch scope enforcement BEFORE invoking any provider!
    chosen_provider = provider or ((task.get("permitted_providers") or run.get("permitted_providers") or [""])[0])
    try:
        enforce_dispatch_scope(run, task, provider=chosen_provider, tools=requested_tools)
    except DispatchScopeError as exc:
        record_attempt_outcome(
            store,
            attempt["id"],
            worker_owner=owner,
            outcome="out_of_scope_rejected",
            reason=str(exc),
        )
        raise

    snap = snapshot(store, run["id"], role="scheduler")
    context = build_worker_context(snap, task, attempt, provider_is_public=provider_is_public)

    # Mark dispatched right before calling provider so a crash leaves a recoverable reservation.
    mark_attempt_dispatched(
        store,
        attempt["id"],
        worker_owner=owner,
        provider=chosen_provider,
        model_id=str(context["work_item"].get("role", "worker")),
        tools_used=requested_tools,
    )

    reply = worker(context)
    if reply.outcome not in _VALID_OUTCOMES:
        raise DispatchError(f"Unsupported worker outcome: {reply.outcome!r}")
    enforce_dispatch_scope(run, task, provider=reply.provider, tools=reply.tools_used)

    handoff = None
    if reply.outcome in {"delivery_ready_for_verification", "candidate_refutation"}:
        delivery_sha = canonical_sha256(reply.delivery or {})
        handoff = {
            "from_task_id": task["id"],
            "from_task_key": task["task_key"],
            "from_route_key": task["route_key"],
            "attempt_id": attempt["id"],
            "generation": attempt["generation"],
            "work_item_sha256": attempt["work_item_sha256"],
            "delivery_sha256": delivery_sha,
            "next_role": "verifier",
            "verification_rule": task["verification_rule"],
            "target_proposition": task["target_proposition"],
            "outcome": reply.outcome,
        }

    recorded = record_attempt_outcome(
        store,
        attempt["id"],
        worker_owner=owner,
        outcome=reply.outcome,
        reason=reply.reason,
        delivery=reply.delivery,
        handoff=handoff,
        missing_prerequisite=reply.missing_prerequisite,
        usage=reply.usage or None,
    )
    result: dict[str, Any] = {
        "run_id": run["id"],
        "task_id": task["id"],
        "task_key": task["task_key"],
        "route_key": task["route_key"],
        "attempt_id": attempt["id"],
        "outcome": reply.outcome,
        "recorded": recorded,
    }
    if auto_verify and reply.outcome in {"delivery_ready_for_verification", "candidate_refutation"}:
        result["verification"] = verify_attempt(
            store,
            run["id"],
            attempt["id"],
            verifier=verifier,
            lean=lean,
            mathlib_project=mathlib_project,
            output=output,
        )
    return result


def step_run(
    run_id: str | UUID,
    worker: WorkerCallback,
    *,
    parallel: int = 2,
    max_tasks: int = 16,
    lease_seconds: int = 120,
    capabilities: list[str] | None = None,
    provider: str | None = None,
    requested_tools: list[str] | tuple[str, ...] = (),
    provider_is_public: bool = True,
    verifier: TaskVerifier | None = None,
    lean: str | None = None,
    mathlib_project: Any = None,
    output: Any = None,
) -> dict[str, Any]:
    """Drain eligible tasks on a dispatch run using concurrent PostgreSQL leases and auto-verification."""
    processed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    run_uuid = UUID(str(run_id))

    while len(processed) < max_tasks:
        with Store() as store:
            snap = snapshot(store, run_uuid, role="scheduler")
            if snap["run"]["status"] != "active":
                break
            slots = min(parallel, snap["run"]["max_parallel"], max_tasks - len(processed))
            claimed: list[dict[str, Any]] = []
            for _ in range(slots):
                item = claim_next_task(
                    store,
                    run_uuid,
                    lease_seconds=lease_seconds,
                    capabilities=capabilities,
                )
                if item is None:
                    break
                claimed.append(item)

        if not claimed:
            break

        def _run_one(leased_item: dict[str, Any]) -> dict[str, Any]:
            with Store() as worker_store:
                return execute_leased_task(
                    worker_store,
                    leased_item,
                    worker,
                    provider=provider,
                    requested_tools=requested_tools,
                    provider_is_public=provider_is_public,
                    verifier=verifier,
                    auto_verify=True,
                    lean=lean,
                    mathlib_project=mathlib_project,
                    output=output,
                )

        if len(claimed) == 1:
            try:
                processed.append(_run_one(claimed[0]))
            except (DispatchError, ValueError, OSError) as exc:
                errors.append({"task_key": claimed[0]["task"]["task_key"], "reason": str(exc)})
        else:
            with ThreadPoolExecutor(max_workers=len(claimed)) as pool:
                futures = [(item, pool.submit(copy_context().run, _run_one, item)) for item in claimed]
                for item, future in futures:
                    try:
                        processed.append(future.result())
                    except (DispatchError, ValueError, OSError) as exc:
                        errors.append({"task_key": item["task"]["task_key"], "reason": str(exc)})

    with Store() as store:
        final_snap = snapshot(store, run_uuid, role="scheduler")
    return {"run_id": str(run_uuid), "processed": processed, "errors": errors, "snapshot": final_snap}


def step_cycle(
    store: Store,
    *,
    limit: int = 8,
    parallel: int = 2,
    policy_ids: Sequence[str | UUID] | None = None,
    worker: WorkerCallback | None = None,
    verifier: TaskVerifier | None = None,
    lean: str | None = None,
    mathlib_project: Any = None,
) -> list[dict[str, Any]]:
    """Normal worker entry hook called by research_progress.advance_cycle."""
    if not installed(store, role="scheduler"):
        return []
    active_runs = list_runs(store, status="active", role="scheduler")
    if policy_ids is not None:
        wanted = {str(UUID(str(pid))) for pid in policy_ids}
        active_runs = [
            item for item in active_runs if item["run"].get("policy_id") in wanted or item["run"]["id"] in wanted
        ]
    results: list[dict[str, Any]] = []
    for item in active_runs[:limit]:
        run_id = item["run"]["id"]
        # Always sweep expired leases & verify any pending deliveries even without a model callback.
        expire_leases(store, run_id, role="scheduler")
        verified_pending: list[dict[str, Any]] = []
        refreshed = snapshot(store, run_id, role="verifier")
        for att in refreshed["attempts"]:
            if att["state"] == "completed" and att["verification_status"] == "pending":
                verified_pending.append(
                    verify_attempt(
                        store,
                        run_id,
                        att["id"],
                        verifier=verifier,
                        lean=lean,
                        mathlib_project=mathlib_project,
                    )
                )
        if worker is not None:
            stepped = step_run(
                run_id,
                worker,
                parallel=parallel,
                max_tasks=limit,
                verifier=verifier,
                lean=lean,
                mathlib_project=mathlib_project,
            )
            results.append(
                {
                    "run_id": run_id,
                    "verified_pending": verified_pending,
                    "processed": stepped["processed"],
                    "errors": stepped["errors"],
                }
            )
        elif verified_pending:
            results.append({"run_id": run_id, "verified_pending": verified_pending, "processed": [], "errors": []})
    return results


def replay_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically reconstruct visible blocker decisions and transition counts from events."""
    open_blockers: dict[str, dict[str, Any]] = {}
    resolved_blockers: dict[str, dict[str, Any]] = {}
    verified_tasks: set[str] = set()
    unlocked_counts: dict[str, int] = {}
    refuted_routes: dict[str, dict[str, Any]] = {}
    needs_recheck_tasks: set[str] = set()
    unknown_outcome_tasks: set[str] = set()

    for ev in sorted(events, key=lambda item: item["seq"]):
        etype = ev["event_type"]
        payload = ev.get("payload") or {}
        if etype == "blocker.opened":
            bid = ev["blocker_id"]
            open_blockers[bid] = {
                "id": bid,
                "blocker_key": payload.get("blocker_key"),
                "kind": payload.get("kind"),
                "goal_summary": payload.get("goal_summary"),
                "reason": ev.get("reason"),
                "affected_task_ids": list(payload.get("affected_task_ids") or []),
                "available_actions": list(payload.get("available_actions") or []),
                "repeat_count": 1,
            }
        elif etype == "blocker.coalesced":
            bid = ev["blocker_id"]
            if bid in open_blockers:
                open_blockers[bid]["repeat_count"] = int(
                    payload.get("repeat_count", open_blockers[bid]["repeat_count"] + 1)
                )
                open_blockers[bid]["affected_task_ids"] = list(payload.get("affected_task_ids") or [])
        elif etype == "blocker.resolved":
            bid = ev["blocker_id"]
            existing = open_blockers.pop(bid, None)
            if existing is not None:
                resolved_blockers[bid] = {**existing, "resolution_action": payload.get("action")}
        elif etype == "task.verified" and ev.get("task_id"):
            verified_tasks.add(ev["task_id"])
            needs_recheck_tasks.discard(ev["task_id"])
        elif etype == "task.unlocked" and ev.get("task_id"):
            tid = ev["task_id"]
            unlocked_counts[tid] = unlocked_counts.get(tid, 0) + 1
        elif etype == "route.refuted" and ev.get("route_key"):
            refuted_routes[ev["route_key"]] = {
                "route_key": ev["route_key"],
                "task_id": ev.get("task_id"),
                "receipt_id": ev.get("receipt_id"),
                "reason": ev.get("reason"),
            }
        elif etype == "task.needs_recheck" and ev.get("task_id"):
            needs_recheck_tasks.add(ev["task_id"])
            verified_tasks.discard(ev["task_id"])
        elif etype == "attempt.unknown_outcome" and ev.get("task_id"):
            unknown_outcome_tasks.add(ev["task_id"])

    return {
        "open_blockers": list(open_blockers.values()),
        "open_blocker_count": len(open_blockers),
        "resolved_blocker_count": len(resolved_blockers),
        "verified_task_ids": sorted(verified_tasks),
        "unlocked_counts": unlocked_counts,
        "refuted_routes": refuted_routes,
        "needs_recheck_task_ids": sorted(needs_recheck_tasks),
        "unknown_outcome_task_ids": sorted(unknown_outcome_tasks),
        "event_count": len(events),
    }


def project_map_snapshot(store: Store, run_id: str | UUID, *, role: str = "human") -> dict[str, Any]:
    """Provide the project map with persisted state, tried-route ledger (#356), and event replay."""
    snap = snapshot(store, run_id, role=role)
    replayed = replay_events(snap["events"])
    tried_routes = [
        {
            "route_key": rt["route_key"],
            "title": rt["title"],
            "status": rt["status"],
            "reason": rt["status_reason"],
            "refutation_receipt_id": rt["refutation_receipt_id"],
            "refutation_target": rt["refutation_target"],
        }
        for rt in snap["routes"]
        if rt["status"] in {"refuted", "paused", "retired", "needs_recheck"}
    ]
    reusable_results = [s for s in snap["shared_results"] if not s["retracted"]]
    return {
        **snap,
        "tried_routes_ledger": {
            "tried_routes": tried_routes,
            "reusable_results": reusable_results,
            "counts": {"tried_routes": len(tried_routes), "reusable_results": len(reusable_results)},
        },
        "replayed": replayed,
    }


def project_map_overview(store: Any, *, role: str = "human", limit: int = 20) -> dict[str, Any]:
    """Return available dispatch runs with event-replayed route/ledger projections for the project map (#366)."""
    if not installed(store, role=role):
        return {"available": False, "runs": []}
    runs = list_runs(store, role=role)
    runs_sorted = sorted(runs, key=lambda item: str(item.get("created_at") or ""), reverse=True)[:limit]
    snapshots = [project_map_snapshot(store, run["id"], role=role) for run in runs_sorted if run.get("id")]
    return {"available": True, "runs": snapshots}


def pending_inbox_items(store: Any) -> list[dict[str, Any]]:
    """Surface coalesced open dispatch blockers in the unified Review Inbox."""
    if not installed(store):
        return []
    bindings = store.query("human", "SELECT workspace_id FROM rm.current_workspace_binding()")
    if not bindings or not bindings[0]["workspace_id"]:
        return []
    [row] = store.query(
        "human",
        "SELECT rm.list_open_dispatch_blockers(%s) AS items",
        bindings[0]["workspace_id"],
    )
    items: list[dict[str, Any]] = []
    for blk in row["items"]:
        created = blk["created_at"]
        waiting = datetime.fromisoformat(created.replace("Z", "+00:00")) if isinstance(created, str) else created
        items.append(
            {
                "priority": 25,
                "kind": "resolve_dispatch_blocker",
                "claim_id": UUID(blk["claim_id"]) if blk.get("claim_id") else None,
                "item_id": UUID(blk["id"]),
                "waiting_since": waiting,
                "question": f"Dispatch blocker ({blk['kind']}) on {blk['goal_summary']}: {blk['reason']}",
                "detail": {
                    "run_id": blk["run_id"],
                    "blocker_key": blk["blocker_key"],
                    "blocker_kind": blk["kind"],
                    "goal_summary": blk["goal_summary"],
                    "reason": blk["reason"],
                    "affected_task_ids": blk["affected_task_ids"],
                    "available_actions": blk["available_actions"],
                    "repeat_count": blk["repeat_count"],
                },
            }
        )
    return items
