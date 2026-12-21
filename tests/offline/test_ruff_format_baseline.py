# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the shrinking ruff format baseline guard."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_ruff_format.py"
SPEC = importlib.util.spec_from_file_location("check_ruff_format", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def test_new_unformatted_file_fails_and_fixed_file_must_shrink_baseline():
    baseline = {"old/a.py", "old/fixed.py"}
    current = {"old/a.py", "new/bad.py"}
    errors = guard.differences(current, baseline)
    assert errors == [
        "Unformatted file outside baseline: new/bad.py. Run `ruff format new/bad.py` instead of expanding the baseline.",
        "Remove formatted or deleted file from scripts/ruff-format-baseline.txt: old/fixed.py",
    ]


def test_matching_baseline_passes():
    assert guard.differences({"a.py"}, {"a.py"}) == []


def test_load_baseline_ignores_comments_and_blank_lines(tmp_path):
    baseline = tmp_path / "baseline.txt"
    baseline.write_text("# comment\n\n  pkg/a.py  \npkg/b.py\n", encoding="utf-8")
    assert guard.load_baseline(baseline) == {"pkg/a.py", "pkg/b.py"}
