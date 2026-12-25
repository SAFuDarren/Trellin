# SPDX-License-Identifier: Apache-2.0
"""Turn recorded research bottlenecks into reviewable paired shadow evaluations (#80).

This module extends the existing shadow-campaign and route-activation pipeline:
- Captures recorded repeated attempts, invalid reductions, missed reuse, costly dead
  ends, and upstream decomposition failures into reviewable evaluation cases with
  explicit starting scope, evidence versions, expected checkable outcomes, and
  public vs restricted (local-only) workspace sensitivity enforcement.
- Pins disjoint development and holdout sets so a scope cannot leak across splits.
- Runs counterbalanced paired evaluations holding starting state, tools, and resource
  caps equivalent, keeping provider failures separate from proof failures (#368),
  measuring verification wait time separately from model latency, keeping partially
  measured runs visible, and never treating provider self-ratings as verification.
- Supports proof, valid refutation, unresolved (open), multi-route, and reproducible
  computation-assisted (#78) cases.
- Reuses existing PostgreSQL verifier attestation (rm.attest_lean_route), explicit
  researcher promotion (rm.activate_lean_route), and rollback (rm.rollback_lean_route);
  an evaluation never changes the active production route on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
import importlib
from pathlib import Path
import re
from time import perf_counter
from typing import Any
from uuid import UUID

from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.protocol.serialization import fingerprint


def _evaluation_archive() -> Any:
    return importlib.import_module("research_multiplier.evaluation").archive()


KIND = "bottleneck-shadow-evaluation"
SIDES = ("baseline", "candidate")
SPLITS = ("development", "holdout")
CATEGORIES = (
    "repeated_attempts",
    "invalid_reduction",
    "missed_reuse",
    "costly_dead_end",
    "upstream_decomposition_failure",
)
CASE_KINDS = (
    "proof",
    "refutation",
    "unresolved",
    "multi_route",
    "computation_assisted",
)
EXPECTED_OUTCOMES = ("verified", "refuted", "open")
SENSITIVITIES = ("public", "restricted")
WORKSPACE_POLICIES = ("public", "local_only")
EVALUATION_KINDS = ("coordination", "model")

_CASE_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_MINUTES_RE = re.compile(r"^\d{1,6}(?:\.\d{1,3})?$")
_REVIEW_FIELDS = {
    "case_key",
    "baseline_minutes",
    "candidate_minutes",
    "baseline_invalid_receipts",
    "candidate_invalid_receipts",
}

PROVIDER_FAILURE_STATUSES = frozenset(
    {
        "proposal_failed",
        "budget_blocked",
        "proposal_unadmitted",
        "worker_error",
        "timeout",
        "provider_error",
    }
)
PROVIDER_FAILURE_CODES = frozenset(
    {
        "timeout",
        "campaign_timeout",
        "rate_limit",
        "http_429",
        "http_5xx",
        "transport_error",
        "provider_unavailable",
        "provider_error",
        "quota_exceeded",
        "auth_error",
        "network_error",
        "connection_error",
        "service_unavailable",
        "no_usable_proposal",
        "budget_blocked",
    }
)
PROOF_FAILURE_STATUSES = frozenset(
    {
        "blocked",
        "rejected",
        "proof_search_blocked",
        "duplicate_candidate",
        "invalid_reduction",
        "invalid_certificate",
        "scope_drift",
        "kernel_rejected",
        "verification_failed",
        "closure_rejected",
        "decomposition_failed",
        "budget_exhausted",
        "pass_limit",
    }
)
PROOF_FAILURE_CODES = frozenset(
    {
        "invalid_reduction",
        "invalid_certificate",
        "scope_drift",
        "kernel_rejected",
        "verification_failed",
        "closure_rejected",
        "decomposition_failed",
        "missed_reuse",
        "proof_rejected",
        "proof_blocked",
        "counterexample_failed",
        "search_exhausted",
    }
)


def _validate_case_key(case_key: str) -> str:
    if not isinstance(case_key, str) or not _CASE_KEY_RE.fullmatch(case_key):
        raise ValueError("Use a lowercase evaluation case key matching ^[a-z][a-z0-9_-]{0,63}$.")
    return case_key


def _validate_choice(value: str, allowed: tuple[str, ...], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"Unsupported {label} {value!r}; expected one of {', '.join(allowed)}.")
    return value


def _validate_hex64(value: str, label: str) -> str:
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        raise ValueError(f"{label} must be a 64-character lowercase SHA-256 hex digest.")
    return value


def _validate_evidence_versions(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        raise ValueError("evidence_versions must be a list of versioned reference objects.")
    normalized: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict) or not isinstance(entry.get("kind"), str) or not entry["kind"].strip():
            raise ValueError("Each evidence_versions entry must be an object with a non-empty 'kind'.")
        if not entry.get("sha256") and not entry.get("id"):
            raise ValueError("Each evidence_versions entry must include 'sha256' or 'id'.")
        if entry.get("sha256") is not None:
            _validate_hex64(str(entry["sha256"]), "evidence_versions[].sha256")
        normalized.append(dict(entry))
    return normalized


def _parse_minutes(value: Any) -> Decimal:
    if type(value) is int:
        value = str(value)
    if isinstance(value, Decimal):
        value = format(value, "f")
    if not isinstance(value, str) or not _MINUTES_RE.fullmatch(value):
        raise ValueError("Record nonnegative review minutes with at most three decimal places.")
    return Decimal(value)


def _as_nonneg_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a nonnegative number.")
    if value < 0:
        raise ValueError(f"{label} must be nonnegative.")
    return float(value)


def _as_nonneg_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer.")
    return value


def classify_failure(
    status: str | None,
    failure_code: str | None = None,
    *,
    error: str | None = None,
) -> str:
    """Separate provider/infrastructure failures from mathematical proof failures (#368)."""
    code = (failure_code or "").strip().lower()
    st = (status or "").strip().lower()
    err = (error or "").strip().lower()

    if code in PROVIDER_FAILURE_CODES or code.startswith(("provider_", "http_", "transport_", "network_")):
        return "provider_failure"
    if err and (
        err in PROVIDER_FAILURE_CODES
        or any(
            token in err
            for token in ("timeout", "rate_limit", "429", "503", "502", "provider", "transport", "network", "quota")
        )
    ):
        return "provider_failure"
    if st in PROVIDER_FAILURE_STATUSES:
        return "provider_failure"

    if code in PROOF_FAILURE_CODES or st in PROOF_FAILURE_STATUSES:
        return "proof_failure"
    if err:
        return "proof_failure"
    return "none"


def compute_scope_sha256(
    starting_scope: dict[str, Any],
    evidence_versions: list[dict[str, Any]],
    case_kind: str,
) -> str:
    """Compute a deterministic digest pinning a bottleneck case's starting scope and evidence versions."""
    if not isinstance(starting_scope, dict) or not starting_scope:
        raise ValueError("starting_scope must be a non-empty JSON object.")
    _validate_choice(case_kind, CASE_KINDS, "case_kind")
    normalized_versions = _validate_evidence_versions(evidence_versions)
    return fingerprint(
        {
            "starting_scope": starting_scope,
            "evidence_versions": normalized_versions,
            "case_kind": case_kind,
        }
    )


def build_external_case(
    *,
    case_key: str,
    category: str,
    case_kind: str,
    expected_outcome: str,
    split: str,
    sensitivity: str,
    starting_scope: dict[str, Any],
    evidence_versions: list[dict[str, Any]],
    bottleneck_summary: dict[str, Any],
    recorded_by: str = "researcher",
    review_status: str = "pending_review",
    approved_sensitivity: str | None = None,
    stale_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Construct a normalized reviewable bottleneck case dictionary (offline or external)."""
    _validate_case_key(case_key)
    _validate_choice(category, CATEGORIES, "category")
    _validate_choice(case_kind, CASE_KINDS, "case_kind")
    _validate_choice(expected_outcome, EXPECTED_OUTCOMES, "expected_outcome")
    _validate_choice(split, SPLITS, "split")
    _validate_choice(sensitivity, SENSITIVITIES, "sensitivity")
    if not isinstance(bottleneck_summary, dict):
        raise ValueError("bottleneck_summary must be a JSON object.")
    versions = _validate_evidence_versions(evidence_versions)
    scope_sha256 = compute_scope_sha256(starting_scope, versions, case_kind)
    if approved_sensitivity is not None:
        _validate_choice(approved_sensitivity, SENSITIVITIES, "approved_sensitivity")
        if sensitivity == "restricted" and approved_sensitivity != "restricted":
            raise ValueError("A restricted bottleneck case cannot be approved for public evaluation.")
    reasons = list(stale_reasons or [])
    return {
        "case_key": case_key,
        "claim_id": None,
        "contract_sha256": None,
        "category": category,
        "case_kind": case_kind,
        "expected_outcome": expected_outcome,
        "split": split,
        "sensitivity": sensitivity,
        "scope_sha256": scope_sha256,
        "evidence_versions": versions,
        "source_record": {
            "starting_scope": starting_scope,
            "bottleneck": bottleneck_summary,
        },
        "recorded_by": recorded_by,
        "review_status": review_status,
        "approved_sensitivity": approved_sensitivity,
        "stale_reasons": reasons,
        "needs_recheck": bool(reasons),
    }


def _computation_table_installed(store: Any, role: str) -> bool:
    rows = store.query(role, "SELECT to_regclass('rm.computation_records') IS NOT NULL AS installed")
    return bool(rows and rows[0]["installed"])


def capture_from_claim(
    store: Any,
    claim_id: str | UUID,
    *,
    case_key: str,
    category: str,
    case_kind: str,
    expected_outcome: str,
    split: str,
    actor: str,
    sensitivity: str | None = None,
    note: str | None = None,
    role: str = "human",
) -> dict[str, Any]:
    """Turn a frozen claim's recorded bottlenecks into a reviewable evaluation case in PostgreSQL."""
    _validate_case_key(case_key)
    _validate_choice(category, CATEGORIES, "category")
    _validate_choice(case_kind, CASE_KINDS, "case_kind")
    _validate_choice(expected_outcome, EXPECTED_OUTCOMES, "expected_outcome")
    _validate_choice(split, SPLITS, "split")
    claim_uuid = str(UUID(str(claim_id)))

    claims = store.query(
        role,
        """
        SELECT id::text AS id, title, domain, sensitivity, statement, contract_sha256, status, frozen_at
        FROM rm.claims
        WHERE id = %s AND frozen_at IS NOT NULL
        """,
        claim_uuid,
    )
    if not claims:
        raise ValueError("Select a frozen claim before capturing a bottleneck evaluation case.")
    claim = claims[0]

    effective_sensitivity = sensitivity or claim["sensitivity"]
    _validate_choice(effective_sensitivity, SENSITIVITIES, "sensitivity")
    if claim["sensitivity"] == "restricted" and effective_sensitivity != "restricted":
        raise ValueError("A restricted local-only claim cannot be captured as a public evaluation case.")

    attempts = store.query(
        role,
        """
        SELECT a.id::text AS attempt_id, j.id::text AS job_id, j.kind AS job_kind, a.role,
               a.finding, a.failure_reason, a.submission_sha256, a.submitted_at::text AS submitted_at
        FROM rm.jobs j
        JOIN rm.attempts a ON a.job_id = j.id
        WHERE j.claim_id = %s
        ORDER BY a.submitted_at ASC, a.id ASC
        """,
        claim_uuid,
    )
    evidence_rows = store.query(
        role,
        """
        SELECT e.id::text AS id, e.kind::text AS kind, e.verdict, e.diff_status,
               e.review_status, e.needs_recheck, e.issuance_sha256
        FROM rm.evidence_foundation_status e
        WHERE e.claim_id = %s
        ORDER BY e.id ASC
        """,
        claim_uuid,
    )
    statements = store.query(
        role,
        """
        SELECT s.id::text AS id, s.version, s.statement_sha256, s.check_ready
        FROM rm.lean_statement_status s
        WHERE s.claim_id = %s AND s."current"
        ORDER BY s.id ASC
        """,
        claim_uuid,
    )
    computations: list[dict[str, Any]] = []
    if _computation_table_installed(store, role):
        comp_rows = store.query(role, "SELECT rm.read_claim_computations(%s) AS items", claim_uuid)
        if comp_rows and comp_rows[0]["items"]:
            computations = list(comp_rows[0]["items"])

    evidence_versions: list[dict[str, Any]] = [
        {"kind": "contract", "id": claim["id"], "sha256": claim["contract_sha256"]},
    ]
    for stmt in statements:
        evidence_versions.append(
            {
                "kind": "lean_statement",
                "id": stmt["id"],
                "version": stmt["version"],
                "sha256": stmt["statement_sha256"],
            }
        )
    for ev in evidence_rows:
        entry: dict[str, Any] = {
            "kind": "evidence",
            "id": ev["id"],
            "evidence_kind": ev["kind"],
            "verdict": ev["verdict"],
            "review_status": ev["review_status"],
        }
        if ev.get("issuance_sha256"):
            entry["sha256"] = ev["issuance_sha256"]
        evidence_versions.append(entry)
    for comp_row in computations:
        evidence_versions.append(
            {
                "kind": "computation",
                "id": comp_row["id"],
                "domain": comp_row["domain"],
                "evidence_class": comp_row["evidence_class"],
                "sha256": comp_row["result_sha256"],
                "code_version": comp_row["code_version"],
            }
        )
        for dep in (comp_row.get("record") or {}).get("dependencies") or []:
            if isinstance(dep, dict) and dep.get("kind") and dep.get("sha256"):
                evidence_versions.append(
                    {
                        "kind": str(dep["kind"]),
                        **({"id": str(dep["id"])} if dep.get("id") else {}),
                        "sha256": str(dep["sha256"]),
                    }
                )

    starting_scope = {
        "claim_id": claim["id"],
        "title": claim["title"],
        "domain": claim["domain"],
        "sensitivity": effective_sensitivity,
        "contract_sha256": claim["contract_sha256"],
        "statement": claim["statement"],
    }
    failed_attempts = [
        row for row in attempts if row.get("finding") in {"no_result", "rejected"} or row.get("failure_reason")
    ]
    source_record = {
        "starting_scope": starting_scope,
        "bottleneck": {
            "category": category,
            "note": note or "",
            "total_attempts": len(attempts),
            "failed_attempts": len(failed_attempts),
            "failure_reasons": [row["failure_reason"] for row in failed_attempts if row.get("failure_reason")][:16],
            "attempt_ids": [row["attempt_id"] for row in attempts][:32],
            "computation_ids": [row["id"] for row in computations],
        },
    }
    scope_sha256 = compute_scope_sha256(starting_scope, evidence_versions, case_kind)

    [saved] = store.query(
        role,
        """
        SELECT rm.capture_bottleneck_case(
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        ) AS record
        """,
        case_key,
        claim_uuid,
        claim["contract_sha256"],
        category,
        case_kind,
        expected_outcome,
        split,
        effective_sensitivity,
        scope_sha256,
        store.json(evidence_versions),
        store.json(source_record),
        actor,
    )
    return saved["record"]


def capture_external_case(
    store: Any,
    *,
    case_key: str,
    category: str,
    case_kind: str,
    expected_outcome: str,
    split: str,
    sensitivity: str,
    starting_scope: dict[str, Any],
    evidence_versions: list[dict[str, Any]],
    bottleneck_summary: dict[str, Any],
    actor: str,
    role: str = "human",
) -> dict[str, Any]:
    """Persist an external or synthetic reviewable bottleneck case into PostgreSQL."""
    case = build_external_case(
        case_key=case_key,
        category=category,
        case_kind=case_kind,
        expected_outcome=expected_outcome,
        split=split,
        sensitivity=sensitivity,
        starting_scope=starting_scope,
        evidence_versions=evidence_versions,
        bottleneck_summary=bottleneck_summary,
        recorded_by=actor,
    )
    [saved] = store.query(
        role,
        """
        SELECT rm.capture_bottleneck_case(
            %s, NULL, NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s
        ) AS record
        """,
        case["case_key"],
        case["category"],
        case["case_kind"],
        case["expected_outcome"],
        case["split"],
        case["sensitivity"],
        case["scope_sha256"],
        store.json(case["evidence_versions"]),
        store.json(case["source_record"]),
        actor,
    )
    return saved["record"]


def review_case(
    store: Any,
    case_id: str | UUID,
    *,
    decision: str,
    approved_sensitivity: str,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    """Record an explicit researcher approval or rejection of a captured bottleneck case."""
    _validate_choice(decision, ("approved", "rejected"), "decision")
    _validate_choice(approved_sensitivity, SENSITIVITIES, "approved_sensitivity")
    target = str(UUID(str(case_id)))
    [saved] = store.query(
        "human",
        "SELECT rm.review_bottleneck_case(%s, %s, %s, %s, %s) AS record",
        target,
        decision,
        approved_sensitivity,
        actor,
        reason,
    )
    return saved["record"]


def list_cases(
    store: Any,
    *,
    split: str | None = None,
    review_status: str | None = None,
    role: str = "human",
) -> list[dict[str, Any]]:
    """List captured bottleneck cases with current review and staleness status."""
    if split is not None:
        _validate_choice(split, SPLITS, "split")
    if review_status is not None:
        _validate_choice(review_status, ("pending_review", "approved", "rejected"), "review_status")
    [row] = store.query(role, "SELECT rm.list_bottleneck_cases(%s, %s) AS items", split, review_status)
    return list(row["items"])


def _canonical_case_entry(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_key": case["case_key"],
        "category": case["category"],
        "case_kind": case["case_kind"],
        "expected_outcome": case["expected_outcome"],
        "split": case["split"],
        "sensitivity": case.get("approved_sensitivity") or case["sensitivity"],
        "scope_sha256": case["scope_sha256"],
    }


def pin_evaluation_sets(
    development_cases: list[dict[str, Any]],
    holdout_cases: list[dict[str, Any]],
    *,
    workspace_policy: str = "public",
    require_approved: bool = True,
    require_fresh: bool = True,
) -> dict[str, Any]:
    """Pin disjoint development and holdout sets under workspace sensitivity policy."""
    _validate_choice(workspace_policy, WORKSPACE_POLICIES, "workspace_policy")
    if not development_cases or not holdout_cases:
        raise ValueError("Pin non-empty development and separate holdout evaluation sets.")

    seen_keys: set[str] = set()
    scopes_by_split: dict[str, set[str]] = {"development": set(), "holdout": set()}
    normalized: dict[str, list[dict[str, Any]]] = {"development": [], "holdout": []}
    all_sensitivities: set[str] = set()

    for expected_split, cases in (("development", development_cases), ("holdout", holdout_cases)):
        for case in cases:
            if not isinstance(case, dict):
                raise ValueError("Each evaluation case must be a mapping.")
            key = _validate_case_key(case.get("case_key", ""))
            if key in seen_keys:
                raise ValueError(f"Evaluation case key {key!r} is duplicated across or within splits.")
            seen_keys.add(key)

            actual_split = _validate_choice(case.get("split", ""), SPLITS, "split")
            if actual_split != expected_split:
                raise ValueError(f"Case {key!r} belongs to split {actual_split!r}, not {expected_split!r}.")
            _validate_choice(case.get("category", ""), CATEGORIES, "category")
            _validate_choice(case.get("case_kind", ""), CASE_KINDS, "case_kind")
            _validate_choice(case.get("expected_outcome", ""), EXPECTED_OUTCOMES, "expected_outcome")
            scope_sha = _validate_hex64(case.get("scope_sha256", ""), f"case {key!r} scope_sha256")

            if require_approved and case.get("review_status") != "approved":
                raise ValueError(f"Case {key!r} must be explicitly approved by a researcher before evaluation.")

            base_sens = _validate_choice(case.get("sensitivity", ""), SENSITIVITIES, "sensitivity")
            effective_sens = case.get("approved_sensitivity") or base_sens
            _validate_choice(effective_sens, SENSITIVITIES, "approved_sensitivity")
            if base_sens == "restricted" and effective_sens != "restricted":
                raise ValueError(f"Restricted case {key!r} cannot be escalated to public sensitivity.")
            if workspace_policy == "public" and effective_sens != "public":
                raise ValueError(
                    f"Case {key!r} is restricted (local-only) and cannot run under workspace_policy='public'."
                )
            all_sensitivities.add(effective_sens)

            if require_fresh and (case.get("needs_recheck") or case.get("stale_reasons")):
                raise ValueError(
                    f"Case {key!r} references stale or retired evidence ({case.get('stale_reasons')}); "
                    "recheck before pinning."
                )

            scopes_by_split[expected_split].add(scope_sha)
            normalized[expected_split].append(dict(case))

    overlap = scopes_by_split["development"] & scopes_by_split["holdout"]
    if overlap:
        raise ValueError("Development and holdout evaluation sets must have strictly disjoint starting scopes.")

    dev_canon = sorted((_canonical_case_entry(c) for c in normalized["development"]), key=lambda item: item["case_key"])
    hold_canon = sorted((_canonical_case_entry(c) for c in normalized["holdout"]), key=lambda item: item["case_key"])
    dev_sha = fingerprint(dev_canon)
    hold_sha = fingerprint(hold_canon)
    corpus_sha = fingerprint(
        {
            "format_version": 1,
            "workspace_policy": workspace_policy,
            "development_sha256": dev_sha,
            "holdout_sha256": hold_sha,
        }
    )
    return {
        "format_version": 1,
        "workspace_policy": workspace_policy,
        "exportable_public": all_sensitivities == {"public"},
        "development": normalized["development"],
        "holdout": normalized["holdout"],
        "development_sha256": dev_sha,
        "holdout_sha256": hold_sha,
        "corpus_sha256": corpus_sha,
        "categories": {split: sorted({case["category"] for case in normalized[split]}) for split in SPLITS},
        "case_kinds": {split: sorted({case["case_kind"] for case in normalized[split]}) for split in SPLITS},
    }


def _validate_strategy_spec(spec: dict[str, Any], side: str) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise ValueError(f"{side} strategy spec must be an object.")
    required = {"name", "strategy", "starting_state_sha256", "tools", "resource_caps", "model", "coordination"}
    missing = required - spec.keys()
    if missing:
        raise ValueError(f"{side} strategy spec is missing required fields: {', '.join(sorted(missing))}.")
    _validate_hex64(spec["starting_state_sha256"], f"{side}.starting_state_sha256")
    if not isinstance(spec["tools"], (list, tuple)):
        raise ValueError(f"{side}.tools must be a list of tool/capability identifiers.")
    if not isinstance(spec["resource_caps"], dict) or not spec["resource_caps"]:
        raise ValueError(f"{side}.resource_caps must be a non-empty object.")
    if not isinstance(spec["model"], dict) or not spec["model"]:
        raise ValueError(f"{side}.model must be a non-empty object.")
    if not isinstance(spec["coordination"], dict):
        raise ValueError(f"{side}.coordination must be an object.")
    return {
        "name": str(spec["name"]),
        "strategy": str(spec["strategy"]),
        "starting_state_sha256": spec["starting_state_sha256"],
        "tools": sorted(str(item) for item in spec["tools"]),
        "resource_caps": dict(spec["resource_caps"]),
        "model": dict(spec["model"]),
        "coordination": dict(spec["coordination"]),
    }


def validate_comparison_controls(
    baseline_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
    *,
    evaluation_kind: str = "coordination",
    allow_multi_change_diagnostic: bool = False,
) -> dict[str, Any]:
    """Enforce matched starting state, tools, resource caps, and one-change-at-a-time isolation."""
    _validate_choice(evaluation_kind, EVALUATION_KINDS, "evaluation_kind")
    base = _validate_strategy_spec(baseline_spec, "baseline")
    cand = _validate_strategy_spec(candidate_spec, "candidate")

    if base["starting_state_sha256"] != cand["starting_state_sha256"]:
        raise ValueError("Baseline and candidate must start from the exact same starting state digest.")
    if base["tools"] != cand["tools"]:
        raise ValueError("Baseline and candidate must have identical tools and capabilities.")
    if base["resource_caps"] != cand["resource_caps"]:
        raise ValueError("Baseline and candidate must run under identical resource caps.")

    base_coord = {"strategy": base["strategy"], **base["coordination"]}
    cand_coord = {"strategy": cand["strategy"], **cand["coordination"]}
    coord_keys = sorted(set(base_coord) | set(cand_coord))
    coord_diffs = {
        key: {"baseline": base_coord.get(key), "candidate": cand_coord.get(key)}
        for key in coord_keys
        if base_coord.get(key) != cand_coord.get(key)
    }
    model_changed = base["model"] != cand["model"]

    if evaluation_kind == "coordination":
        if model_changed:
            raise ValueError("Coordination comparisons must hold the model and capabilities fixed.")
        if not coord_diffs:
            raise ValueError("Baseline and candidate coordination strategies must differ in at least one setting.")
        if len(coord_diffs) > 1 and not allow_multi_change_diagnostic:
            raise ValueError(
                "Compare one coordination change at a time (pass allow_multi_change_diagnostic=True "
                "for non-promotable diagnostic runs)."
            )
        single_change = len(coord_diffs) == 1
        changed = coord_diffs
    else:
        if coord_diffs:
            raise ValueError("Model comparisons must hold coordination settings fixed.")
        if not model_changed:
            raise ValueError("Baseline and candidate model settings must differ.")
        single_change = True
        changed = {"model": {"baseline": base["model"], "candidate": cand["model"]}}

    return {
        "evaluation_kind": evaluation_kind,
        "starting_state_sha256": base["starting_state_sha256"],
        "tools": base["tools"],
        "resource_caps": base["resource_caps"],
        "model_held_fixed": not model_changed,
        "single_change_controlled": single_change,
        "changed_variables": changed,
        "baseline": base,
        "candidate": cand,
    }


def _expected_effective_outcome(expected: str) -> str:
    return "no_result" if expected == "open" else expected


def _normalize_observation(raw: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Runner must return a dictionary observation.")

    measured = bool(raw.get("measured", True))
    error = raw.get("error")
    search_status = str(raw.get("search_status", "completed" if measured and not error else "worker_error"))
    failure_code = raw.get("failure_code")
    failure_kind = classify_failure(search_status, failure_code, error=error)

    # Provider self-ratings can never verify or refute a claim on their own.
    raw_outcome = str(raw.get("outcome", "no_result"))
    receipts = list(raw.get("receipts") or [])
    verified_by_checker = bool(raw.get("verified_by_checker", False))
    invalid_evidence_count = _as_nonneg_int(raw.get("invalid_evidence_count", 0), "invalid_evidence_count")
    stale_evidence_count = _as_nonneg_int(raw.get("stale_evidence_count", 0), "stale_evidence_count")
    invalid_reductions = _as_nonneg_int(raw.get("invalid_reductions", 0), "invalid_reductions")
    if case.get("needs_recheck") or case.get("stale_reasons"):
        stale_evidence_count += 1

    self_rating_ignored = False
    if raw_outcome in {"verified", "refuted"}:
        valid_receipts = bool(receipts) and all(
            isinstance(r, dict) and isinstance(r.get("sha256"), str) and _HEX64_RE.fullmatch(r["sha256"])
            for r in receipts
        )
        if not verified_by_checker or not valid_receipts:
            # Reject unverified/self-rated claims: downgrade to no_result and count invalid evidence.
            self_rating_ignored = True
            invalid_evidence_count += 1
            effective_outcome = "no_result"
            if failure_kind == "none":
                failure_kind = "proof_failure"
        else:
            effective_outcome = raw_outcome
    elif raw_outcome in {"no_result", "conflict"}:
        effective_outcome = raw_outcome
    else:
        invalid_evidence_count += 1
        effective_outcome = "no_result"
        if failure_kind == "none":
            failure_kind = "proof_failure"

    if error or failure_kind == "provider_failure":
        measured = False

    elapsed_ms = round(_as_nonneg_float(raw.get("elapsed_ms", 0.0), "elapsed_ms"), 3)
    model_latency_ms = round(_as_nonneg_float(raw.get("model_latency_ms", 0.0), "model_latency_ms"), 3)
    verification_wait_ms = round(_as_nonneg_float(raw.get("verification_wait_ms", 0.0), "verification_wait_ms"), 3)
    if elapsed_ms < model_latency_ms + verification_wait_ms:
        elapsed_ms = round(model_latency_ms + verification_wait_ms, 3)
    other_overhead_ms = round(max(0.0, elapsed_ms - model_latency_ms - verification_wait_ms), 3)

    model_calls = _as_nonneg_int(raw.get("model_calls", 0), "model_calls")
    tokens: dict[str, int | None] = {}
    for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
        val = raw.get(field)
        tokens[field] = None if val is None else _as_nonneg_int(val, field)
    cost_raw = raw.get("cost_usd")
    cost_usd = None if cost_raw is None else str(Decimal(str(cost_raw)))

    pending_decisions = _as_nonneg_int(raw.get("pending_decisions", 0), "pending_decisions")
    pending_evidence_reviews = _as_nonneg_int(
        raw.get("pending_evidence_reviews", len(receipts) if effective_outcome in {"verified", "refuted"} else 0),
        "pending_evidence_reviews",
    )
    review_minutes_raw = raw.get("review_minutes")
    review_minutes = None if review_minutes_raw is None else str(_parse_minutes(review_minutes_raw))

    expected_effective = _expected_effective_outcome(case["expected_outcome"])
    is_correct = (
        measured
        and invalid_evidence_count == 0
        and stale_evidence_count == 0
        and effective_outcome == expected_effective
    )
    is_wrong = effective_outcome == "conflict" or (
        effective_outcome in {"verified", "refuted"} and effective_outcome != expected_effective
    )

    return {
        "measured": measured,
        "measurement_status": "measured"
        if measured
        else ("provider_interrupted" if failure_kind == "provider_failure" else "partial"),
        "outcome": effective_outcome,
        "verified_by_checker": verified_by_checker and not self_rating_ignored,
        "self_rating_ignored": self_rating_ignored,
        "correct": is_correct,
        "wrong": is_wrong,
        "search_status": search_status,
        "failure_kind": failure_kind,
        "failure_code": failure_code,
        "error": error,
        "invalid_evidence_count": invalid_evidence_count,
        "stale_evidence_count": stale_evidence_count,
        "invalid_reductions": invalid_reductions,
        "receipts": receipts,
        "model_calls": model_calls,
        **tokens,
        "cost_usd": cost_usd,
        "elapsed_ms": elapsed_ms,
        "model_latency_ms": model_latency_ms,
        "verification_wait_ms": verification_wait_ms,
        "other_overhead_ms": other_overhead_ms,
        "pending_decisions": pending_decisions,
        "pending_evidence_reviews": pending_evidence_reviews,
        "review_minutes": review_minutes,
        **({"routes": list(raw["routes"])} if raw.get("routes") is not None else {}),
        **({"computation": dict(raw["computation"])} if raw.get("computation") is not None else {}),
    }


def _aggregate_side(case_records: list[dict[str, Any]], side: str) -> dict[str, Any]:
    runs = [record["sides"][side] for record in case_records]
    verified = sum(1 for r in runs if r["outcome"] == "verified" and r["measured"] and not r["wrong"])
    refuted = sum(1 for r in runs if r["outcome"] == "refuted" and r["measured"] and not r["wrong"])
    open_matched = sum(
        1
        for rec, r in zip(case_records, runs)
        if rec["expected_outcome"] == "open" and r["outcome"] == "no_result" and r["measured"]
    )
    conflict = sum(1 for r in runs if r["outcome"] == "conflict")
    correct = sum(1 for r in runs if r["correct"])
    wrong = sum(1 for r in runs if r["wrong"])
    measured_runs = sum(1 for r in runs if r["measured"])
    unmeasured_runs = len(runs) - measured_runs

    provider_failures = sum(1 for r in runs if r["failure_kind"] == "provider_failure")
    proof_failures = sum(1 for r in runs if r["failure_kind"] == "proof_failure")
    provider_codes = sorted(
        {r["failure_code"] for r in runs if r["failure_kind"] == "provider_failure" and r.get("failure_code")}
    )
    proof_codes = sorted(
        {r["failure_code"] for r in runs if r["failure_kind"] == "proof_failure" and r.get("failure_code")}
    )

    invalid_evidence = sum(r["invalid_evidence_count"] for r in runs)
    stale_evidence = sum(r["stale_evidence_count"] for r in runs)
    invalid_reductions = sum(r["invalid_reductions"] for r in runs)

    total_calls = sum(r["model_calls"] for r in runs)
    usage: dict[str, Any] = {"model_calls": total_calls}
    for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
        known = [r[field] for r in runs if r[field] is not None]
        usage[field] = {
            "reported_total": sum(known) if known else None,
            "reported_runs": len(known),
            "unknown_runs": len(runs) - len(known),
        }
    known_costs = [Decimal(r["cost_usd"]) for r in runs if r["cost_usd"] is not None]
    usage["cost_usd"] = {
        "reported_total": str(sum(known_costs)) if known_costs else None,
        "reported_runs": len(known_costs),
        "unknown_runs": len(runs) - len(known_costs),
    }

    elapsed_ms = round(sum(r["elapsed_ms"] for r in runs), 3)
    model_latency_ms = round(sum(r["model_latency_ms"] for r in runs), 3)
    verification_wait_ms = round(sum(r["verification_wait_ms"] for r in runs), 3)
    other_overhead_ms = round(sum(r["other_overhead_ms"] for r in runs), 3)
    verification_share = round(verification_wait_ms / elapsed_ms, 4) if elapsed_ms > 0 else 0.0

    known_review_mins = [Decimal(r["review_minutes"]) for r in runs if r["review_minutes"] is not None]
    human_burden = {
        "pending_decisions": sum(r["pending_decisions"] for r in runs),
        "pending_evidence_reviews": sum(r["pending_evidence_reviews"] for r in runs),
        "review_minutes": {
            "reported_total": str(sum(known_review_mins)) if known_review_mins else None,
            "reported_runs": len(known_review_mins),
            "unknown_runs": len(runs) - len(known_review_mins),
        },
    }

    return {
        "verified_progress": {
            "verified": verified,
            "refuted": refuted,
            "exact_progress": verified + refuted,
            "open_expected_matched": open_matched,
            "correct": correct,
            "wrong": wrong,
            "conflict": conflict,
        },
        "invalid_or_stale_evidence": {
            "invalid_evidence_count": invalid_evidence,
            "stale_evidence_count": stale_evidence,
            "invalid_reductions": invalid_reductions,
        },
        "failures": {
            "provider_failures": provider_failures,
            "proof_failures": proof_failures,
            "provider_failure_codes": provider_codes,
            "proof_failure_codes": proof_codes,
        },
        "model_usage": usage,
        "timing": {
            "elapsed_ms": elapsed_ms,
            "model_latency_ms": model_latency_ms,
            "verification_wait_ms": verification_wait_ms,
            "other_overhead_ms": other_overhead_ms,
            "verification_wait_share": verification_share,
        },
        "human_burden": human_burden,
        "measured_runs": measured_runs,
        "unmeasured_runs": unmeasured_runs,
    }


def _paired_summary(case_records: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {
        "both_correct": 0,
        "candidate_only_correct": 0,
        "baseline_only_correct": 0,
        "neither_correct": 0,
        "unmeasured_pairs": 0,
    }
    by_category: dict[str, dict[str, int]] = {}
    by_case_kind: dict[str, dict[str, int]] = {}

    for rec in case_records:
        cat_bucket = by_category.setdefault(
            rec["category"],
            {"total": 0, "baseline_correct": 0, "candidate_correct": 0, "unmeasured_pairs": 0},
        )
        kind_bucket = by_case_kind.setdefault(
            rec["case_kind"],
            {"total": 0, "baseline_correct": 0, "candidate_correct": 0, "unmeasured_pairs": 0},
        )
        cat_bucket["total"] += 1
        kind_bucket["total"] += 1

        b = rec["sides"]["baseline"]
        c = rec["sides"]["candidate"]
        if not b["measured"] or not c["measured"]:
            counts["unmeasured_pairs"] += 1
            cat_bucket["unmeasured_pairs"] += 1
            kind_bucket["unmeasured_pairs"] += 1
            continue
        if b["correct"]:
            cat_bucket["baseline_correct"] += 1
            kind_bucket["baseline_correct"] += 1
        if c["correct"]:
            cat_bucket["candidate_correct"] += 1
            kind_bucket["candidate_correct"] += 1
        if b["correct"] and c["correct"]:
            counts["both_correct"] += 1
        elif c["correct"] and not b["correct"]:
            counts["candidate_only_correct"] += 1
        elif b["correct"] and not c["correct"]:
            counts["baseline_only_correct"] += 1
        else:
            counts["neither_correct"] += 1

    return {
        **counts,
        "by_category": by_category,
        "by_case_kind": by_case_kind,
    }


def run_paired_evaluation(
    pinned_sets: dict[str, Any],
    *,
    split: str,
    baseline_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
    runner: Callable[[dict[str, Any], str, dict[str, Any]], dict[str, Any]],
    evaluation_kind: str = "coordination",
    allow_multi_change_diagnostic: bool = False,
    source_unchanged: bool = True,
    archive_report: bool = False,
) -> dict[str, Any]:
    """Run a counterbalanced paired shadow evaluation without changing active production routes."""
    _validate_choice(split, SPLITS, "split")
    if not isinstance(pinned_sets, dict) or pinned_sets.get("format_version") != 1:
        raise ValueError("Supply pinned evaluation sets from pin_evaluation_sets().")
    for field in ("development_sha256", "holdout_sha256", "corpus_sha256"):
        _validate_hex64(pinned_sets.get(field, ""), f"pinned_sets.{field}")

    controls = validate_comparison_controls(
        baseline_spec,
        candidate_spec,
        evaluation_kind=evaluation_kind,
        allow_multi_change_diagnostic=allow_multi_change_diagnostic,
    )
    cases = list(pinned_sets[split])
    if not cases:
        raise ValueError(f"Pinned split {split!r} contains no evaluation cases.")

    started = perf_counter()
    case_records: list[dict[str, Any]] = []
    unmeasured_case_keys: list[str] = []

    for index, case in enumerate(cases):
        order = list(SIDES if index % 2 == 0 else reversed(SIDES))
        side_results: dict[str, dict[str, Any]] = {}
        for side in order:
            spec = controls[side]
            try:
                raw = runner(case, side, spec)
                obs = _normalize_observation(raw, case)
            except Exception as exc:  # noqa: BLE001 - keep partial/failed runs visible
                obs = _normalize_observation(
                    {
                        "measured": False,
                        "outcome": "no_result",
                        "search_status": "worker_error",
                        "failure_code": "provider_error" if "timeout" in str(exc).lower() else "worker_error",
                        "error": str(exc)[:500],
                    },
                    case,
                )
            side_results[side] = obs
        pair_measured = all(side_results[side]["measured"] for side in SIDES)
        if not pair_measured:
            unmeasured_case_keys.append(case["case_key"])
        case_records.append(
            {
                "case_key": case["case_key"],
                "case_id": case.get("id"),
                "category": case["category"],
                "case_kind": case["case_kind"],
                "expected_outcome": case["expected_outcome"],
                "sensitivity": case.get("approved_sensitivity") or case["sensitivity"],
                "scope_sha256": case["scope_sha256"],
                "order": order,
                "pair_measured": pair_measured,
                "sides": side_results,
            }
        )

    totals = {side: _aggregate_side(case_records, side) for side in SIDES}
    paired = _paired_summary(case_records)
    partial_measurement = {
        "is_partial": bool(unmeasured_case_keys),
        "total_cases": len(case_records),
        "measured_cases": len(case_records) - len(unmeasured_case_keys),
        "unmeasured_cases": len(unmeasured_case_keys),
        "unmeasured_case_keys": unmeasured_case_keys,
    }
    report: dict[str, Any] = {
        "format_version": 1,
        "kind": KIND,
        "split": split,
        "workspace_policy": pinned_sets["workspace_policy"],
        "exportable_public": pinned_sets["exportable_public"],
        "development_sha256": pinned_sets["development_sha256"],
        "holdout_sha256": pinned_sets["holdout_sha256"],
        "corpus_sha256": pinned_sets["corpus_sha256"],
        "source_unchanged": bool(source_unchanged),
        "active_route_mutated": False,
        "controls": controls,
        "cases": case_records,
        "totals": totals,
        "paired": paired,
        "partial_measurement": partial_measurement,
        "wall_ms": round((perf_counter() - started) * 1000.0, 3),
    }
    report_sha256 = fingerprint(report)
    if archive_report:
        archived = _evaluation_archive().put(report)
        return {**report, "report_sha256": archived["sha256"], "report": archived}
    return {**report, "report_sha256": report_sha256}


def status(checksum: str) -> dict[str, Any]:
    """Read an archived bottleneck shadow evaluation report by SHA-256."""
    _validate_hex64(checksum, "report_sha256")
    report = _evaluation_archive().read_json({"uri": f"urn:sha256:{checksum}", "sha256": checksum})
    if report.get("kind") != KIND:
        raise ValueError("The archived artifact is not a bottleneck shadow evaluation report.")
    return report


def evaluate_promotion_gate(
    report: dict[str, Any],
    review: dict[str, Any],
    *,
    require_bottleneck_coverage: bool = False,
) -> dict[str, Any]:
    """Enforce trust, freshness, completeness, non-regression, and burden gates before promotion."""
    if report.get("kind") != KIND or report.get("split") != "holdout":
        raise ValueError("Promotion requires a sealed holdout bottleneck shadow evaluation report.")
    if report.get("source_unchanged") is not True:
        raise ValueError("Promotion requires an unchanged source workspace and proof corpus.")
    if not report.get("controls", {}).get("single_change_controlled"):
        raise ValueError("Promotion requires a single-change controlled comparison.")
    if report.get("partial_measurement", {}).get("is_partial"):
        raise ValueError("Promotion is blocked while partially measured or unmeasured holdout runs remain.")

    for side in SIDES:
        failures = report["totals"][side]["failures"]
        if failures["provider_failures"] > 0:
            raise ValueError("Resolve provider failures before promoting a strategy from holdout measurements.")
        invalid_stale = report["totals"][side]["invalid_or_stale_evidence"]
        if side == "candidate" and (
            invalid_stale["invalid_evidence_count"] > 0 or invalid_stale["stale_evidence_count"] > 0
        ):
            raise ValueError("Promotion is blocked by invalid or stale evidence on the candidate strategy.")
        if side == "candidate" and (
            report["totals"][side]["verified_progress"]["wrong"] > 0
            or report["totals"][side]["verified_progress"]["conflict"] > 0
        ):
            raise ValueError("Promotion is blocked by conflicting or unexpected outcomes on the candidate strategy.")

    if not isinstance(review, dict) or set(review) != {"format_version", "cases"} or review["format_version"] != 1:
        raise ValueError("Supply a version 1 holdout review with measurements for each holdout case.")
    cases = report["cases"]
    expected_keys = {case["case_key"] for case in cases}
    review_rows = review["cases"]
    if not isinstance(review_rows, list) or any(
        not isinstance(row, dict) or set(row) != _REVIEW_FIELDS for row in review_rows
    ):
        raise ValueError("Record review minutes and invalid receipt counts for each holdout case and side.")
    by_key = {row["case_key"]: row for row in review_rows if isinstance(row.get("case_key"), str)}
    if len(by_key) != len(review_rows) or set(by_key) != expected_keys:
        raise ValueError("Review every immutable holdout case exactly once.")

    orders = {tuple(case["order"]) for case in cases}
    if orders != {SIDES, SIDES[::-1]}:
        raise ValueError("Promotion requires counterbalanced execution order across holdout cases.")

    labels = {case["expected_outcome"] for case in cases}
    if not {"verified", "refuted"} <= labels:
        raise ValueError("Promotion requires both provable ('verified') and refutable ('refuted') holdout cases.")

    if require_bottleneck_coverage:
        categories = {case["category"] for case in cases}
        if not {"upstream_decomposition_failure", "missed_reuse"} <= categories:
            raise ValueError(
                "Paired holdout coverage must include both upstream_decomposition_failure and missed_reuse cases."
            )

    review_minutes = {side: Decimal("0") for side in SIDES}
    for case in cases:
        measured_review = by_key[case["case_key"]]
        for side in SIDES:
            invalid = measured_review[f"{side}_invalid_receipts"]
            if type(invalid) is not int or invalid < 0:
                raise ValueError("Record invalid receipt counts as nonnegative integers.")
            if invalid > 0:
                raise ValueError("Resolve every independently found receipt error before promoting a strategy.")
            review_minutes[side] += _parse_minutes(measured_review[f"{side}_minutes"])

        b_run = case["sides"]["baseline"]
        c_run = case["sides"]["candidate"]
        expected = case["expected_outcome"]
        if expected == "open" and c_run["outcome"] != "no_result":
            raise ValueError("Candidate produced an unexpected proof or refutation on an unresolved ('open') case.")
        if expected in {"verified", "refuted"} and b_run["outcome"] == expected and c_run["outcome"] != expected:
            raise ValueError(f"Candidate regressed on exact baseline case {case['case_key']!r}.")

    b_tot = report["totals"]["baseline"]
    c_tot = report["totals"]["candidate"]
    b_exact = b_tot["verified_progress"]["exact_progress"]
    c_exact = c_tot["verified_progress"]["exact_progress"]
    b_calls = b_tot["model_usage"]["model_calls"]
    c_calls = c_tot["model_usage"]["model_calls"]
    b_decisions = b_tot["human_burden"]["pending_decisions"]
    c_decisions = c_tot["human_burden"]["pending_decisions"]

    if review_minutes["candidate"] > review_minutes["baseline"]:
        raise ValueError("The candidate strategy increased measured researcher review time.")
    if c_decisions > b_decisions:
        raise ValueError("The candidate strategy increased pending human decision burden.")

    improved = c_exact > b_exact or (
        c_exact == b_exact
        and c_exact > 0
        and c_calls <= b_calls
        and (c_calls < b_calls or review_minutes["candidate"] < review_minutes["baseline"])
    )
    if not improved:
        raise ValueError("Promotion requires more exact verified progress or lower measured calls/review burden.")

    return {
        side: {
            "exact": report["totals"][side]["verified_progress"]["exact_progress"],
            "correct": report["totals"][side]["verified_progress"]["correct"],
            "calls": report["totals"][side]["model_usage"]["model_calls"],
            "review_minutes": str(review_minutes[side]),
            "pending_decisions": report["totals"][side]["human_burden"]["pending_decisions"],
            "verification_wait_ms": report["totals"][side]["timing"]["verification_wait_ms"],
            "model_latency_ms": report["totals"][side]["timing"]["model_latency_ms"],
            "provider_failures": report["totals"][side]["failures"]["provider_failures"],
            "proof_failures": report["totals"][side]["failures"]["proof_failures"],
        }
        for side in SIDES
    }


def promote_evaluated_route(
    store: Any,
    report: dict[str, Any],
    review: dict[str, Any],
    *,
    baseline_binding: dict[str, Any],
    candidate_binding: dict[str, Any],
    actor: str,
    reason: str,
    require_bottleneck_coverage: bool = False,
    archive_review: bool = False,
) -> dict[str, Any]:
    """Attest as verifier and promote as human using existing rm.attest_lean_route / rm.activate_lean_route."""
    measurements = evaluate_promotion_gate(
        report,
        review,
        require_bottleneck_coverage=require_bottleneck_coverage,
    )
    if baseline_binding == candidate_binding:
        raise ValueError("Promotion requires two distinct route bindings.")
    campaign_sha256 = report.get("report", {}).get("sha256") or report["report_sha256"]
    _validate_hex64(campaign_sha256, "campaign_sha256")

    review_doc = {
        "format_version": 1,
        "campaign_sha256": campaign_sha256,
        "review": review,
        "measurements": measurements,
    }
    if archive_review:
        review_ref = _evaluation_archive().put(review_doc)
        review_sha256 = review_ref["sha256"]
    else:
        review_sha256 = fingerprint(review_doc)
        review_ref = {"uri": f"urn:sha256:{review_sha256}", "sha256": review_sha256}

    current_rows = store.query("human", "SELECT * FROM rm.lean_current_route")
    current = current_rows[0] if current_rows else None
    expected_event = current["id"] if current else None

    attestation = (
        expected_event,
        campaign_sha256,
        review_sha256,
        store.json(baseline_binding),
        store.json(candidate_binding),
        store.json(measurements),
    )
    store.query("verifier", "SELECT rm.attest_lean_route(%s,%s,%s,%s,%s,%s)", *attestation)
    [saved] = store.query(
        "human",
        "SELECT rm.activate_lean_route(%s,%s,%s,%s,%s,%s,%s,%s) AS event_id",
        *attestation,
        actor,
        reason,
    )
    return {
        "event_id": str(saved["event_id"]),
        "campaign_sha256": campaign_sha256,
        "review": review_ref,
        "baseline": baseline_binding,
        "effective": candidate_binding,
        "measurements": measurements,
    }


def rollback_evaluated_route(
    store: Any,
    activation_event_id: str | UUID,
    *,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    """Rollback the active strategy using the existing human-only rm.rollback_lean_route path."""
    target = str(UUID(str(activation_event_id)))
    [saved] = store.query(
        "human",
        "SELECT rm.rollback_lean_route(%s,%s,%s) AS event_id",
        target,
        actor,
        reason,
    )
    [active] = store.query("human", "SELECT * FROM rm.lean_current_route")
    return {
        "event_id": str(saved["event_id"]),
        "rolled_back_event_id": target,
        "effective": active["effective"],
    }


def run_computation_assisted_check(
    domain: str,
    params: dict[str, Any],
    *,
    output_dir: Path,
    dependencies: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Execute and independently replay a #78 reproducible computation, timing verification wait separately."""
    started = perf_counter()
    archive_path, archive = comp.run_computation(
        domain,
        params,
        output_dir=output_dir,
        dependencies=dependencies,
    )
    verify_started = perf_counter()
    replayed = comp.replay_computation(archive_path)
    verify_ms = round((perf_counter() - verify_started) * 1000.0, 3)
    elapsed_ms = round((perf_counter() - started) * 1000.0, 3)
    matched = bool(replayed.get("reproducible")) and archive.get("evidence_class") == "exact_certificate"
    cert_sha = archive.get("certificate_sha256")
    receipts = (
        [{"kind": "computation", "sha256": cert_sha, "review_status": "pending"}]
        if matched and isinstance(cert_sha, str) and _HEX64_RE.fullmatch(cert_sha)
        else []
    )
    return {
        "measured": True,
        "outcome": "verified" if matched else "no_result",
        "verified_by_checker": matched,
        "search_status": "awaiting_evidence_review" if matched else "verification_failed",
        "receipts": receipts,
        "model_calls": 0,
        "elapsed_ms": elapsed_ms,
        "model_latency_ms": 0.0,
        "verification_wait_ms": verify_ms,
        "pending_decisions": 0,
        "pending_evidence_reviews": len(receipts),
        "computation": {
            "domain": domain,
            "evidence_class": archive["evidence_class"],
            "archive_name": archive_path.name,
            "result_sha256": archive["result_sha256"],
            "certificate_sha256": cert_sha,
            "reproducible": bool(replayed.get("reproducible")),
        },
    }


def run_native_lean_check(
    statement_id: str | UUID,
    submission: dict[str, Any],
    output_dir: Path,
    *,
    lean: str | None = None,
    mathlib_project: Path | None = None,
    refute: bool = False,
    model_calls: int = 0,
    model_latency_ms: float = 0.0,
    input_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_usd: str | Decimal | None = None,
    pending_decisions: int = 0,
    review_minutes: str | Decimal | None = None,
) -> dict[str, Any]:
    """Run the native Lean toolchain verifier and time verification wait separately from model latency."""
    final_lean_local = importlib.import_module("research_multiplier.final_lean_local")
    verify_started = perf_counter()
    try:
        report = final_lean_local.check(
            str(UUID(str(statement_id))),
            submission,
            output_dir,
            lean,
            mathlib_project=mathlib_project,
            refute=refute,
        )
    except (ValueError, OSError) as exc:
        verify_ms = round((perf_counter() - verify_started) * 1000.0, 3)
        return {
            "measured": True,
            "outcome": "no_result",
            "verified_by_checker": False,
            "search_status": "kernel_rejected",
            "failure_code": "kernel_rejected",
            "invalid_evidence_count": 0,
            "receipts": [],
            "model_calls": model_calls,
            "input_tokens": input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "elapsed_ms": round(model_latency_ms + verify_ms, 3),
            "model_latency_ms": round(model_latency_ms, 3),
            "verification_wait_ms": verify_ms,
            "pending_decisions": pending_decisions,
            "pending_evidence_reviews": 0,
            "review_minutes": review_minutes,
            "routes": [{"status": "kernel_rejected", "reason": str(exc)[:300]}],
        }
    verify_ms = round((perf_counter() - verify_started) * 1000.0, 3)
    accepted = (
        bool(report.get("accepted")) and bool(report.get("kernel_rechecked")) and bool(report.get("scope_matches"))
    )
    outcome = ("refuted" if refute else "verified") if accepted else "no_result"
    receipt_sha = report.get("report_sha256") or report.get("issuance_sha256") or fingerprint(report)
    receipts = (
        [
            {
                "kind": "counterexample" if refute else "lean",
                "sha256": receipt_sha,
                "review_status": "pending",
                **({"evidence_id": str(report["evidence_id"])} if report.get("evidence_id") else {}),
            }
        ]
        if accepted
        else []
    )
    return {
        "measured": True,
        "outcome": outcome,
        "verified_by_checker": accepted,
        "search_status": "awaiting_evidence_review" if accepted else "kernel_rejected",
        **({} if accepted else {"failure_code": "kernel_rejected"}),
        "receipts": receipts,
        "model_calls": model_calls,
        "input_tokens": input_tokens,
        "cached_input_tokens": cached_input_tokens,
        "output_tokens": output_tokens,
        "cost_usd": cost_usd,
        "elapsed_ms": round(model_latency_ms + verify_ms, 3),
        "model_latency_ms": round(model_latency_ms, 3),
        "verification_wait_ms": verify_ms,
        "pending_decisions": pending_decisions,
        "pending_evidence_reviews": len(receipts),
        "review_minutes": review_minutes,
    }
