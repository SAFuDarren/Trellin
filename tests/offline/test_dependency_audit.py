# SPDX-License-Identifier: Apache-2.0
"""Offline checks for GitHub Actions SHA pins and dated pip-audit exception handling."""

from __future__ import annotations

from datetime import date
import importlib.util
import json
from pathlib import Path
import sys

import pytest


pytestmark = pytest.mark.offline
ROOT = Path(__file__).resolve().parents[2]


def _load_audit_module():
    name = "audit_dependencies"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "audit_dependencies.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_repository_workflows_pin_all_actions_and_policy_is_valid():
    audit = _load_audit_module()
    assert audit.verify_workflow_pins(ROOT / ".github" / "workflows") == []
    exceptions = audit.load_exceptions(ROOT / ".github" / "pip-audit-ignore.json")
    assert isinstance(exceptions, tuple)


def test_workflow_pin_verifier_rejects_floating_tags_and_allows_shas_and_local_paths(tmp_path):
    audit = _load_audit_module()
    workflows = tmp_path / "workflows"
    workflows.mkdir()
    (workflows / "ok.yml").write_text(
        "steps:\n"
        "  - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n"
        "  - uses: ./local-action\n"
        "  # uses: actions/checkout@v7\n",
        encoding="utf-8",
    )
    assert audit.verify_workflow_pins(workflows) == []

    (workflows / "bad.yml").write_text(
        "steps:\n"
        "  - uses: actions/checkout@v7\n"
        "  - uses: actions/setup-python@main\n",
        encoding="utf-8",
    )
    violations = audit.verify_workflow_pins(workflows)
    assert len(violations) == 2
    assert "bad.yml:2" in violations[0]
    assert "bad.yml:3" in violations[1]

    actions = tmp_path / "actions" / "demo"
    actions.mkdir(parents=True)
    (actions / "action.yml").write_text(
        "runs:\n  using: composite\n  steps:\n    - uses: actions/cache@v6\n",
        encoding="utf-8",
    )
    violations_with_actions = audit.verify_workflow_pins(workflows)
    assert len(violations_with_actions) == 3
    assert "actions/demo/action.yml:4" in violations_with_actions[2]


def test_audit_cli_detects_synthetic_vulnerability_and_enforces_expiry(tmp_path, capsys):
    audit = _load_audit_module()
    report_path = tmp_path / "report.json"
    policy_path = tmp_path / "policy.json"
    report = {
        "dependencies": [
            {"name": "research-multiplier", "skip_reason": "distribution marked as editable"},
            {
                "name": "Example_Pkg",
                "version": "1.2.3",
                "vulns": [
                    {
                        "id": "PYSEC-2099-0001",
                        "fix_versions": ["1.2.4"],
                        "aliases": ["CVE-2099-0001"],
                    }
                ],
            },
        ]
    }
    report_path.write_text(json.dumps(report), encoding="utf-8")

    # 1. Empty policy fails on a known synthetic vulnerability.
    policy_path.write_text(json.dumps({"exceptions": []}), encoding="utf-8")
    assert audit.main(["audit", "--policy", str(policy_path), "--input", str(report_path), "--today", "2026-12-02"]) == 1
    assert "PYSEC-2099-0001" in capsys.readouterr().err

    # 2. Active exception with reason, owner and future expiry passes (matching via alias and normalized package name).
    policy_path.write_text(
        json.dumps({
            "exceptions": [
                {
                    "id": "CVE-2099-0001",
                    "package": "example-pkg",
                    "reason": "Synthetic test fixture mitigated while awaiting patch release.",
                    "expires": "2026-12-31",
                    "owner": "@SAFuDarren",
                }
            ]
        }),
        encoding="utf-8",
    )
    assert audit.main(["audit", "--policy", str(policy_path), "--input", str(report_path), "--today", "2026-12-02"]) == 0
    assert "1 exception(s) applied" in capsys.readouterr().out

    # 3. Expired exception fails immediately.
    assert audit.main(["audit", "--policy", str(policy_path), "--input", str(report_path), "--today", "2027-01-01"]) == 1
    assert "Expired dependency audit exceptions" in capsys.readouterr().err

    # 4. Exception for a different package does not excuse the finding.
    policy_path.write_text(
        json.dumps({
            "exceptions": [
                {
                    "id": "PYSEC-2099-0001",
                    "package": "other-pkg",
                    "reason": "Different package.",
                    "expires": "2026-12-31",
                    "owner": "@SAFuDarren",
                }
            ]
        }),
        encoding="utf-8",
    )
    assert audit.main(["audit", "--policy", str(policy_path), "--input", str(report_path), "--today", "2026-12-02"]) == 1
    assert "PYSEC-2099-0001" in capsys.readouterr().err


def test_load_exceptions_rejects_missing_reason_or_bad_expiry(tmp_path):
    audit = _load_audit_module()
    policy = tmp_path / "policy.json"
    for payload in (
        {"exceptions": [{"id": "CVE-1", "package": "pkg", "reason": "", "expires": "2026-12-31", "owner": "maintainer"}]},
        {"exceptions": [{"id": "CVE-1", "package": "pkg", "reason": "ok", "expires": "2026/12/31", "owner": "maintainer"}]},
        {"exceptions": [{"id": "CVE-1", "package": "pkg", "reason": "ok"}]},
    ):
        policy.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(audit.AuditPolicyError):
            audit.load_exceptions(policy, today=date(2026, 12, 2))


def test_unexpected_skipped_dependency_fails_audit():
    audit = _load_audit_module()
    report = {
        "dependencies": [
            {"name": "mystery-pkg", "skip_reason": "could not be audited"},
        ]
    }
    outcome = audit.evaluate_report(report, ())
    assert outcome.skipped == (("mystery-pkg", "could not be audited"),)


def test_unused_exception_warns_by_default_and_fails_with_strict_unused(tmp_path, capsys):
    audit = _load_audit_module()
    report_path = tmp_path / "report.json"
    policy_path = tmp_path / "policy.json"
    report_path.write_text(
        json.dumps({"dependencies": [{"name": "clean-pkg", "version": "2.0.0", "vulns": []}]}),
        encoding="utf-8",
    )
    policy_path.write_text(
        json.dumps({
            "exceptions": [
                {
                    "id": "CVE-2099-9999",
                    "package": "clean-pkg",
                    "reason": "Fixed upstream in 2.0.0.",
                    "expires": "2026-12-31",
                    "owner": "@SAFuDarren",
                }
            ]
        }),
        encoding="utf-8",
    )

    assert audit.main(["audit", "--policy", str(policy_path), "--input", str(report_path), "--today", "2026-12-03"]) == 0
    captured = capsys.readouterr()
    assert "Warning: unused dependency audit exception: CVE-2099-9999 (clean-pkg" in captured.err
    assert "0 exception(s) applied" in captured.out

    assert (
        audit.main([
            "audit",
            "--policy",
            str(policy_path),
            "--input",
            str(report_path),
            "--today",
            "2026-12-03",
            "--strict-unused",
        ])
        == 1
    )
    assert "Warning: unused dependency audit exception: CVE-2099-9999" in capsys.readouterr().err
