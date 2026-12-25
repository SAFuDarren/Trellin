# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for bottleneck shadow evaluation cases, controls, and promotion gates (#80)."""

from __future__ import annotations

import pytest

from research_multiplier.evaluations import bottleneck_shadow as bs


pytestmark = pytest.mark.offline

START_SHA = "1" * 64
CFG_SHA = "2" * 64
REC_SHA = "3" * 64
ALT_SHA = "4" * 64


def _spec(
    *,
    name: str,
    strategy: str,
    starting_state_sha256: str = START_SHA,
    tools: list[str] | None = None,
    resource_caps: dict | None = None,
    model: dict | None = None,
    coordination: dict | None = None,
) -> dict:
    return {
        "name": name,
        "strategy": strategy,
        "starting_state_sha256": starting_state_sha256,
        "tools": tools if tools is not None else ["lean-core", "reproducible-computation"],
        "resource_caps": resource_caps
        if resource_caps is not None
        else {
            "max_model_calls": 4,
            "max_output_tokens": 2048,
            "timeout_seconds": 60,
            "max_rounds": 2,
        },
        "model": model
        if model is not None
        else {
            "provider": "fixture",
            "model_id": "fixture-v1",
            "family": "fixture",
            "capabilities": {"structured_output": True, "token_usage_available": True},
            "configuration_sha256": CFG_SHA,
        },
        "coordination": coordination
        if coordination is not None
        else {
            "cross_claim_reuse": False,
            "decomposition_precheck": False,
        },
    }


def _approved_case(
    *,
    case_key: str,
    category: str,
    case_kind: str,
    expected_outcome: str,
    split: str,
    sensitivity: str = "public",
    scope_tag: str | None = None,
    stale_reasons: list[str] | None = None,
) -> dict:
    return bs.build_external_case(
        case_key=case_key,
        category=category,
        case_kind=case_kind,
        expected_outcome=expected_outcome,
        split=split,
        sensitivity=sensitivity,
        starting_scope={"fixture_id": scope_tag or case_key, "domain": "lean-core"},
        evidence_versions=[{"kind": "source", "id": f"src-{scope_tag or case_key}", "sha256": REC_SHA}],
        bottleneck_summary={"repeated_failures": 3, "category": category},
        review_status="approved",
        approved_sensitivity=sensitivity,
        stale_reasons=stale_reasons,
    )


def test_classify_failure_separates_provider_from_proof_failures():
    assert bs.classify_failure("proposal_failed", "timeout") == "provider_failure"
    assert bs.classify_failure("proposal_failed", "http_429") == "provider_failure"
    assert bs.classify_failure("worker_error", "rate_limit") == "provider_failure"
    assert bs.classify_failure("budget_blocked", "budget_blocked") == "provider_failure"
    assert bs.classify_failure("completed", None, error="provider transport timeout") == "provider_failure"

    assert bs.classify_failure("kernel_rejected", "kernel_rejected") == "proof_failure"
    assert bs.classify_failure("rejected", "invalid_reduction") == "proof_failure"
    assert bs.classify_failure("blocked", "proof_blocked") == "proof_failure"
    assert bs.classify_failure("closure_rejected", "scope_drift") == "proof_failure"
    assert bs.classify_failure("awaiting_evidence_review", None) == "none"


def test_pin_evaluation_sets_enforces_disjointness_approval_staleness_and_sensitivity():
    dev = [
        _approved_case(
            case_key="dev-decomp",
            category="upstream_decomposition_failure",
            case_kind="multi_route",
            expected_outcome="verified",
            split="development",
        ),
    ]
    holdout = [
        _approved_case(
            case_key="hold-reuse",
            category="missed_reuse",
            case_kind="proof",
            expected_outcome="verified",
            split="holdout",
        ),
    ]
    pinned = bs.pin_evaluation_sets(dev, holdout, workspace_policy="public")
    assert pinned["exportable_public"] is True
    assert pinned["development_sha256"] != pinned["holdout_sha256"]

    # Overlapping scope across development and holdout is rejected even with distinct keys.
    leaked = [
        _approved_case(
            case_key="hold-leaked",
            category="missed_reuse",
            case_kind="multi_route",
            expected_outcome="verified",
            split="holdout",
            scope_tag="dev-decomp",
        ),
    ]
    with pytest.raises(ValueError, match="disjoint"):
        bs.pin_evaluation_sets(dev, leaked, workspace_policy="public")

    # Unapproved case is rejected.
    pending = dict(holdout[0], review_status="pending_review")
    with pytest.raises(ValueError, match="approved"):
        bs.pin_evaluation_sets(dev, [pending], workspace_policy="public")

    # Stale case is rejected when freshness is required.
    stale = _approved_case(
        case_key="hold-stale",
        category="missed_reuse",
        case_kind="proof",
        expected_outcome="verified",
        split="holdout",
        stale_reasons=["source_retired"],
    )
    with pytest.raises(ValueError, match="stale"):
        bs.pin_evaluation_sets(dev, [stale], workspace_policy="public")

    # Local-only (restricted) case cannot enter public policy, but works under local_only policy.
    restricted = _approved_case(
        case_key="hold-local",
        category="costly_dead_end",
        case_kind="unresolved",
        expected_outcome="open",
        split="holdout",
        sensitivity="restricted",
    )
    with pytest.raises(ValueError, match="local-only"):
        bs.pin_evaluation_sets(dev, [restricted], workspace_policy="public")
    local_pinned = bs.pin_evaluation_sets(dev, [restricted], workspace_policy="local_only")
    assert local_pinned["workspace_policy"] == "local_only"
    assert local_pinned["exportable_public"] is False


def test_validate_comparison_controls_holds_model_fixed_and_single_change():
    base = _spec(name="base", strategy="legacy")
    cand = _spec(name="cand", strategy="ranked")
    controls = bs.validate_comparison_controls(base, cand, evaluation_kind="coordination")
    assert controls["model_held_fixed"] is True
    assert controls["single_change_controlled"] is True
    assert list(controls["changed_variables"]) == ["strategy"]

    # Mismatched starting state, tools, or resource caps are rejected.
    with pytest.raises(ValueError, match="starting state"):
        bs.validate_comparison_controls(base, _spec(name="cand", strategy="ranked", starting_state_sha256=ALT_SHA))
    with pytest.raises(ValueError, match="tools"):
        bs.validate_comparison_controls(base, _spec(name="cand", strategy="ranked", tools=["lean-core"]))
    with pytest.raises(ValueError, match="resource caps"):
        bs.validate_comparison_controls(
            base,
            _spec(name="cand", strategy="ranked", resource_caps={"max_model_calls": 99}),
        )

    # Coordination comparison cannot vary model/capabilities at the same time.
    diff_model = _spec(
        name="cand",
        strategy="ranked",
        model={**base["model"], "model_id": "fixture-v2"},
    )
    with pytest.raises(ValueError, match="hold the model and capabilities fixed"):
        bs.validate_comparison_controls(base, diff_model, evaluation_kind="coordination")

    # Two coordination changes at once are blocked by default and flagged non-promotable when diagnostic.
    two_changes = _spec(
        name="cand",
        strategy="ranked",
        coordination={"cross_claim_reuse": True, "decomposition_precheck": False},
    )
    with pytest.raises(ValueError, match="one coordination change at a time"):
        bs.validate_comparison_controls(base, two_changes, evaluation_kind="coordination")
    diag = bs.validate_comparison_controls(
        base, two_changes, evaluation_kind="coordination", allow_multi_change_diagnostic=True
    )
    assert diag["single_change_controlled"] is False


def test_paired_eval_and_promotion_gates_across_all_case_kinds_and_computation(tmp_path):
    dev_cases = [
        _approved_case(
            case_key="dev-decomp",
            category="upstream_decomposition_failure",
            case_kind="multi_route",
            expected_outcome="verified",
            split="development",
        ),
        _approved_case(
            case_key="dev-reuse",
            category="missed_reuse",
            case_kind="proof",
            expected_outcome="verified",
            split="development",
        ),
    ]
    holdout_cases = [
        _approved_case(
            case_key="hold-decomp",
            category="upstream_decomposition_failure",
            case_kind="multi_route",
            expected_outcome="verified",
            split="holdout",
        ),
        _approved_case(
            case_key="hold-reuse",
            category="missed_reuse",
            case_kind="proof",
            expected_outcome="verified",
            split="holdout",
        ),
        _approved_case(
            case_key="hold-refute",
            category="invalid_reduction",
            case_kind="refutation",
            expected_outcome="refuted",
            split="holdout",
        ),
        _approved_case(
            case_key="hold-open",
            category="costly_dead_end",
            case_kind="unresolved",
            expected_outcome="open",
            split="holdout",
        ),
        _approved_case(
            case_key="hold-chsh",
            category="repeated_attempts",
            case_kind="computation_assisted",
            expected_outcome="verified",
            split="holdout",
        ),
    ]
    pinned = bs.pin_evaluation_sets(dev_cases, holdout_cases, workspace_policy="public")
    base = _spec(name="legacy-route", strategy="legacy")
    cand = _spec(name="ranked-route", strategy="ranked")

    def clean_runner(case, side, spec):
        key = case["case_key"]
        if key == "hold-chsh":
            # Real #78 reproducible computation replay + timing separation!
            obs = bs.run_computation_assisted_check(
                "chsh-rational-lp",
                {"target_value": 2},
                output_dir=tmp_path / f"{key}-{side}",
            )
            obs["model_calls"] = 1 if side == "candidate" else 2
            obs["model_latency_ms"] = 18.0 if side == "candidate" else 42.0
            obs["elapsed_ms"] = round(obs["model_latency_ms"] + obs["verification_wait_ms"], 3)
            obs["input_tokens"] = 120 if side == "candidate" else 260
            obs["output_tokens"] = 40 if side == "candidate" else 90
            obs["cost_usd"] = "0.0010" if side == "candidate" else "0.0025"
            obs["review_minutes"] = "1.0" if side == "candidate" else "1.5"
            return obs
        if key == "hold-open":
            return {
                "outcome": "no_result",
                "verified_by_checker": False,
                "search_status": "budget_exhausted",
                "failure_code": "search_exhausted",
                "model_calls": 1 if side == "candidate" else 2,
                "input_tokens": None,  # Unknown token reporting must stay visible as unknown!
                "output_tokens": None,
                "cost_usd": None,
                "model_latency_ms": 25.0,
                "verification_wait_ms": 5.0,
                "elapsed_ms": 32.0,
                "pending_decisions": 0,
                "review_minutes": "0.5",
            }
        if key == "hold-refute":
            return {
                "outcome": "refuted",
                "verified_by_checker": True,
                "search_status": "awaiting_evidence_review",
                "receipts": [{"kind": "counterexample", "sha256": REC_SHA, "review_status": "pending"}],
                "model_calls": 1,
                "input_tokens": 100,
                "output_tokens": 30,
                "cost_usd": "0.0008",
                "model_latency_ms": 20.0,
                "verification_wait_ms": 14.0,
                "elapsed_ms": 36.0,
                "pending_decisions": 0,
                "review_minutes": "1.0",
            }
        if key == "hold-decomp":
            if side == "baseline":
                return {
                    "outcome": "no_result",
                    "verified_by_checker": False,
                    "search_status": "invalid_reduction",
                    "failure_code": "decomposition_failed",
                    "invalid_reductions": 2,
                    "model_calls": 3,
                    "input_tokens": 400,
                    "output_tokens": 120,
                    "cost_usd": "0.0040",
                    "model_latency_ms": 95.0,
                    "verification_wait_ms": 40.0,
                    "elapsed_ms": 140.0,
                    "pending_decisions": 1,
                    "review_minutes": "2.5",
                    "routes": [
                        {"route": "r1", "status": "invalid_reduction"},
                        {"route": "r2", "status": "blocked"},
                    ],
                }
            return {
                "outcome": "verified",
                "verified_by_checker": True,
                "search_status": "awaiting_evidence_review",
                "receipts": [{"kind": "lean", "sha256": REC_SHA, "review_status": "pending"}],
                "model_calls": 1,
                "input_tokens": 150,
                "output_tokens": 45,
                "cost_usd": "0.0012",
                "model_latency_ms": 30.0,
                "verification_wait_ms": 22.0,
                "elapsed_ms": 55.0,
                "pending_decisions": 0,
                "review_minutes": "1.0",
                "routes": [
                    {"route": "r1", "status": "pruned_invalid_reduction"},
                    {"route": "r2", "status": "verified"},
                ],
            }
        # hold-reuse: baseline misses reuse and fails; candidate reuses verified lemma!
        if side == "baseline":
            return {
                "outcome": "no_result",
                "verified_by_checker": False,
                "search_status": "proof_search_blocked",
                "failure_code": "missed_reuse",
                "model_calls": 2,
                "input_tokens": 240,
                "output_tokens": 80,
                "cost_usd": "0.0022",
                "model_latency_ms": 60.0,
                "verification_wait_ms": 15.0,
                "elapsed_ms": 78.0,
                "pending_decisions": 1,
                "review_minutes": "2.0",
            }
        return {
            "outcome": "verified",
            "verified_by_checker": True,
            "search_status": "awaiting_evidence_review",
            "receipts": [{"kind": "lean", "sha256": ALT_SHA, "review_status": "pending"}],
            "model_calls": 1,
            "input_tokens": 90,
            "output_tokens": 25,
            "cost_usd": "0.0007",
            "model_latency_ms": 15.0,
            "verification_wait_ms": 12.0,
            "elapsed_ms": 29.0,
            "pending_decisions": 0,
            "review_minutes": "1.0",
        }

    report = bs.run_paired_evaluation(
        pinned,
        split="holdout",
        baseline_spec=base,
        candidate_spec=cand,
        runner=clean_runner,
    )
    assert report["active_route_mutated"] is False
    assert report["partial_measurement"]["is_partial"] is False
    assert report["totals"]["baseline"]["verified_progress"]["exact_progress"] == 2
    assert report["totals"]["candidate"]["verified_progress"]["exact_progress"] == 4
    assert report["totals"]["candidate"]["verified_progress"]["open_expected_matched"] == 1
    assert report["totals"]["baseline"]["failures"]["provider_failures"] == 0
    assert report["totals"]["baseline"]["failures"]["proof_failures"] == 3
    assert report["totals"]["candidate"]["model_usage"]["cost_usd"]["unknown_runs"] == 1
    assert report["totals"]["candidate"]["timing"]["verification_wait_ms"] > 0
    assert report["totals"]["candidate"]["timing"]["model_latency_ms"] > 0
    assert report["paired"]["candidate_only_correct"] == 2
    assert report["paired"]["both_correct"] == 3

    review = {
        "format_version": 1,
        "cases": [
            {
                "case_key": c["case_key"],
                "baseline_minutes": "1.5",
                "candidate_minutes": "1.0",
                "baseline_invalid_receipts": 0,
                "candidate_invalid_receipts": 0,
            }
            for c in holdout_cases
        ],
    }
    measurements = bs.evaluate_promotion_gate(report, review, require_bottleneck_coverage=True)
    assert measurements["candidate"]["exact"] == 4
    assert measurements["baseline"]["exact"] == 2

    # Self-rated provider claim without independent checker receipt is rejected as invalid evidence.
    def self_rating_runner(case, side, spec):
        obs = clean_runner(case, side, spec)
        if case["case_key"] == "hold-reuse" and side == "candidate":
            return {
                "outcome": "verified",
                "verified_by_checker": False,
                "self_rating": 0.99,
                "receipts": [],
                "model_calls": 1,
                "model_latency_ms": 10.0,
                "verification_wait_ms": 0.0,
                "elapsed_ms": 10.0,
            }
        return obs

    self_rated = bs.run_paired_evaluation(
        pinned, split="holdout", baseline_spec=base, candidate_spec=cand, runner=self_rating_runner
    )
    reuse_run = next(c for c in self_rated["cases"] if c["case_key"] == "hold-reuse")["sides"]["candidate"]
    assert reuse_run["self_rating_ignored"] is True
    assert reuse_run["outcome"] == "no_result"
    assert reuse_run["invalid_evidence_count"] == 1
    with pytest.raises(ValueError, match="invalid or stale evidence"):
        bs.evaluate_promotion_gate(self_rated, review)

    # Provider timeout stays visible as a partial/provider_failure run (NOT a proof failure) and blocks promotion.
    def provider_outage_runner(case, side, spec):
        if case["case_key"] == "hold-decomp" and side == "candidate":
            return {
                "outcome": "no_result",
                "search_status": "proposal_failed",
                "failure_code": "http_429",
                "error": "rate_limit",
                "model_calls": 1,
                "model_latency_ms": 50.0,
                "verification_wait_ms": 0.0,
                "elapsed_ms": 50.0,
            }
        return clean_runner(case, side, spec)

    partial = bs.run_paired_evaluation(
        pinned, split="holdout", baseline_spec=base, candidate_spec=cand, runner=provider_outage_runner
    )
    assert partial["partial_measurement"]["is_partial"] is True
    assert partial["partial_measurement"]["unmeasured_case_keys"] == ["hold-decomp"]
    assert partial["totals"]["candidate"]["failures"]["provider_failures"] == 1
    assert partial["totals"]["candidate"]["failures"]["proof_failures"] == 1  # only hold-open exhausted
    with pytest.raises(ValueError, match="partially measured"):
        bs.evaluate_promotion_gate(partial, review)

    # Invalid receipt reported in researcher review blocks promotion.
    bad_review = {
        "format_version": 1,
        "cases": [{**review["cases"][0], "candidate_invalid_receipts": 1}, *review["cases"][1:]],
    }
    with pytest.raises(ValueError, match="receipt error"):
        bs.evaluate_promotion_gate(report, bad_review)
