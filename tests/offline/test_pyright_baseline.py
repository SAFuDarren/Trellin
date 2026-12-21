# SPDX-License-Identifier: Apache-2.0
"""Offline checks for the shrinking pyright baseline guard."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_pyright.py"
SPEC = importlib.util.spec_from_file_location("check_pyright", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def test_new_error_fails_and_fixed_error_must_shrink_baseline():
    baseline = {"pkg/a.py": {"reportAttributeAccessIssue": 2, "reportOptionalMemberAccess": 1}}
    current = {"pkg/a.py": {"reportAttributeAccessIssue": 3}, "pkg/new.py": {"reportArgumentType": 1}}
    errors = guard.differences(current, baseline)
    assert errors == [
        "New pyright error(s) in pkg/a.py [reportAttributeAccessIssue]: 3 found, baseline allows 2. Fix the type error instead of expanding scripts/pyright-baseline.json.",
        "Shrink scripts/pyright-baseline.json for pkg/a.py [reportOptionalMemberAccess]: 0 found, baseline lists 1.",
        "New pyright error(s) in pkg/new.py [reportArgumentType]: 1 found, baseline allows 0. Fix the type error instead of expanding scripts/pyright-baseline.json.",
    ]


def test_summarize_counts_only_errors_with_relative_paths(tmp_path):
    target = tmp_path / "pkg" / "mod.py"
    diags = [
        {"file": str(target), "severity": "error", "rule": "reportArgumentType"},
        {"file": str(target), "severity": "error", "rule": "reportArgumentType"},
        {"file": str(target), "severity": "warning", "rule": "reportUnusedVariable"},
    ]
    assert guard.summarize(diags, root=tmp_path) == {"pkg/mod.py": {"reportArgumentType": 2}}


def test_matching_baseline_passes():
    assert guard.differences({"pkg/a.py": {"general": 1}}, {"pkg/a.py": {"general": 1}}) == []
