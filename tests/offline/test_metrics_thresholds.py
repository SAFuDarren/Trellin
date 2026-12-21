# SPDX-License-Identifier: Apache-2.0
"""Offline checks for delivery and latency threshold evaluation (#23)."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_metrics_thresholds.py"
SPEC = importlib.util.spec_from_file_location("check_metrics_thresholds", SCRIPT)
metrics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metrics)


def test_checked_in_thresholds_are_valid():
    thresholds = metrics.load_thresholds()
    assert {"atlas_40_claims_p95_ms", "threads_42_claims_p95_ms", "main_checks_median_seconds"} <= set(thresholds)


def test_evaluate_reports_breaches_and_missing_when_required():
    thresholds = {
        "atlas_40_claims_p95_ms": {"baseline": 463.35, "max": 700.0, "unit": "ms"},
        "other": {"baseline": 1, "max": 2},
    }
    assert metrics.evaluate({"atlas_40_claims_p95_ms": 600.0}, thresholds) == []
    assert metrics.evaluate({"atlas_40_claims_p95_ms": 750.0}, thresholds) == [
        "Metric breach: atlas_40_claims_p95_ms=750.0ms exceeds threshold 700.0ms (baseline 463.35ms)."
    ]
    assert metrics.evaluate({"atlas_40_claims_p95_ms": 600.0}, thresholds, require_all=True) == [
        "Missing metric sample: other"
    ]


def test_median_duration_seconds_ignores_non_success_runs():
    runs = [
        {"conclusion": "success", "created_at": 0, "updated_at": 100},
        {"conclusion": "failure", "created_at": 0, "updated_at": 9000},
        {"conclusion": "success", "created_at": 10, "updated_at": 210},
    ]
    assert metrics.median_duration_seconds(runs) == 150.0
