# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for the parallel literature-research Squad preset (#402)."""

import pytest

from research_multiplier.workflows import workbench_squads
from research_multiplier.workflows.workbench_literature_squad import (
    LITERATURE_TEMPLATE_ID,
    branch_tokens,
    build_literature_delivery,
    merge_literature_branches,
)


def _source_pins():
    return [
        {"reference_id": "src-alpha", "sha256": "1" * 64, "source_id": "ws-1"},
        {"reference_id": "src-beta", "sha256": "2" * 64, "source_id": "ws-1"},
        {"reference_id": "src-gamma", "sha256": "3" * 64, "source_id": "ws-1"},
    ]


def _synthetic_branches():
    return [
        {
            "branch_key": "subq-a",
            "agent_id": "agent-a",
            "state": "completed",
            "result_sha256": "a" * 64,
            "error": None,
            "usage": {"input_tokens": 120, "output_tokens": 80},
            "payload": {
                "citations": [
                    {"reference_id": "src-alpha", "sha256": "1" * 64, "passage": "Alpha reports +12% gain."},
                    {"reference_id": "src-beta", "sha256": "2" * 64, "passage": "Beta v1 bounds drift by 0.05."},
                ],
                "findings": [
                    {
                        "topic": "Sample Efficiency",
                        "stance": "supports",
                        "claim": "Batch reuse lowers sample complexity under stationary noise.",
                        "citations": [{"reference_id": "src-alpha", "sha256": "1" * 64}],
                    }
                ],
            },
        },
        {
            "branch_key": "subq-b",
            "agent_id": "agent-b",
            "state": "completed",
            "result_sha256": "b" * 64,
            "error": None,
            "usage": {"total_tokens": 150},
            "payload": {
                "citations": [
                    {"reference_id": "src-alpha", "sha256": "1" * 64, "passage": "Alpha reports +12% gain."},
                    {"reference_id": "src-alpha", "sha256": "1" * 64, "passage": "Alpha caveats non-stationary drift."},
                    {"reference_id": "src-beta", "sha256": "9" * 64, "passage": "Beta v2 relaxes drift to 0.12."},
                ],
                "findings": [
                    {
                        "topic": "sample efficiency",
                        "stance": "contradicts",
                        "claim": "Reuse degrades sample complexity when distribution shifts.",
                        "citations": [{"reference_id": "src-beta", "sha256": "9" * 64}],
                    }
                ],
            },
        },
    ]


def test_template_registry_exposes_sequential_and_parallel_presets():
    templates = workbench_squads._templates()
    by_id = {entry["id"]: entry for entry in templates}
    assert set(by_id) == {"execute-and-review", LITERATURE_TEMPLATE_ID}
    lit = by_id[LITERATURE_TEMPLATE_ID]
    assert lit["version"] == 1
    assert lit["max_rework"] == 1
    assert lit["max_concurrency"] == 2
    assert lit["partial_policy"] == "require_all"
    assert [stage["id"] for stage in lit["stages"]] == [
        "gather",
        "join",
        "review",
        "rework",
        "review-rework",
        "report",
    ]


def test_merge_deduplicates_versions_detects_disagreement_and_coverage():
    branches = _synthetic_branches()
    current_sources = [
        {"reference_id": "src-alpha", "sha256": "1" * 64, "status": "available"},
        {"reference_id": "src-beta", "sha256": "9" * 64, "status": "available"},
        {"reference_id": "src-gamma", "sha256": None, "status": "unavailable"},
    ]
    merged = merge_literature_branches(
        branches,
        source_pins=_source_pins(),
        current_sources=current_sources,
    )
    assert merged["join_decision"] == "complete"
    assert merged["partial_result"] is False
    assert merged["total_tokens"] == 350
    assert merged["budget_exceeded"] is False

    # Same (reference_id, sha256) merged into one entry; distinct sha256 kept separate.
    sources = {(entry["reference_id"], entry["sha256"]): entry for entry in merged["sources"]}
    assert len(sources) == 3
    alpha = sources[("src-alpha", "1" * 64)]
    assert alpha["branch_keys"] == ["subq-a", "subq-b"]
    assert alpha["receipt_sha256s"] == ["a" * 64, "b" * 64]
    assert len(alpha["passages"]) == 2
    assert ("src-beta", "2" * 64) in sources
    assert ("src-beta", "9" * 64) in sources

    assert len(merged["disagreements"]) == 1
    conflict = merged["disagreements"][0]
    assert conflict["topic"] == "sample efficiency"
    assert conflict["stances"] == ["contradicts", "supports"]
    assert [entry["agent_id"] for entry in conflict["entries"]] == ["agent-a", "agent-b"]

    assert merged["uncovered_sources"] == ["src-gamma"]
    assert merged["source_issues"] == [
        {
            "reference_id": "src-beta",
            "pinned_sha256": "2" * 64,
            "current_sha256": "9" * 64,
            "status": "changed",
        },
        {
            "reference_id": "src-gamma",
            "pinned_sha256": "3" * 64,
            "current_sha256": None,
            "status": "unavailable",
        },
    ]

    # Reviewer packet mirrors cited versions, disagreements, coverage, and source issues.
    packet = merged["reviewer_packet"]
    assert len(packet["cited_versions"]) == 3
    assert packet["disagreements"] == merged["disagreements"]
    assert packet["uncovered_sources"] == ["src-gamma"]
    assert packet["source_issues"] == merged["source_issues"]

    # Deterministic digest regardless of branch input order.
    reversed_merged = merge_literature_branches(
        list(reversed(branches)),
        source_pins=_source_pins(),
        current_sources=current_sources,
    )
    assert reversed_merged["merged_sha256"] == merged["merged_sha256"]

    delivery = build_literature_delivery(merged)
    assert delivery["kind"] == "draft"
    assert isinstance(delivery["summary"], str) and delivery["summary"]
    assert "Disagreements:" in delivery["body"]
    assert "src-gamma" in delivery["body"]
    assert "deduplicated_sources" in delivery["checks"]
    assert "source_versions_current" not in delivery["checks"]
    assert delivery["reviewer_packet"] == packet


def test_partial_policies_and_run_wide_token_budget():
    completed, _ = _synthetic_branches()
    failed = {
        "branch_key": "subq-b",
        "agent_id": "agent-b",
        "state": "failed",
        "result_sha256": None,
        "error": "provider_timeout",
        "usage": {"input_tokens": 90, "output_tokens": 30},
        "payload": None,
    }
    assert branch_tokens(failed) == 120

    strict = merge_literature_branches([completed, failed], source_pins=_source_pins(), partial_policy="require_all")
    assert strict["join_decision"] == "blocked_incomplete_branches"
    assert strict["partial_result"] is True
    assert strict["total_tokens"] == 320

    partial = merge_literature_branches([completed, failed], source_pins=_source_pins(), partial_policy="allow_partial")
    assert partial["join_decision"] == "partial_result"
    assert partial["partial_result"] is True
    assert partial["completed_branch_keys"] == ["subq-a"]
    assert partial["incomplete_branches"] == [{"branch_key": "subq-b", "state": "failed", "error": "provider_timeout"}]

    all_failed = merge_literature_branches([failed], source_pins=_source_pins(), partial_policy="allow_partial")
    assert all_failed["join_decision"] == "blocked_no_completed_branches"

    over_budget = merge_literature_branches(
        [completed, failed],
        source_pins=_source_pins(),
        partial_policy="allow_partial",
        token_budget=300,
    )
    assert over_budget["budget_exceeded"] is True
    assert over_budget["join_decision"] == "blocked_budget_exceeded"
    assert over_budget["total_tokens"] == 320


def test_merge_rejects_unknown_partial_policy():
    with pytest.raises(ValueError, match="Unsupported partial_policy"):
        merge_literature_branches([], source_pins=[], partial_policy="ignore")
