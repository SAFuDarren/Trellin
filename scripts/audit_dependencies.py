# SPDX-License-Identifier: Apache-2.0
"""Verify GitHub Actions SHA pins and run pip-audit with a dated exception policy."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import sys


_DEFAULT_POLICY = Path(".github/pip-audit-ignore.json")
_DEFAULT_WORKFLOWS = Path(".github/workflows")
_REQUIRED_EXCEPTION_KEYS = frozenset({"id", "package", "reason", "expires", "owner"})
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_USES_LINE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
_PINNED_ACTION = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
_NORMALIZE = re.compile(r"[-_.]+")


class AuditPolicyError(ValueError):
    """Raised when the exception file is malformed or holds an expired entry."""


@dataclass(frozen=True)
class AuditException:
    id: str
    package: str
    reason: str
    expires: date
    owner: str


@dataclass(frozen=True)
class Finding:
    package: str
    version: str
    id: str
    fix_versions: tuple[str, ...]
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class AuditOutcome:
    audited_packages: int
    findings: tuple[Finding, ...]
    skipped: tuple[tuple[str, str], ...]
    applied_exceptions: tuple[AuditException, ...]
    unused_exceptions: tuple[AuditException, ...]


def normalize_package(name: str) -> str:
    return _NORMALIZE.sub("-", name.strip()).lower()


def load_exceptions(path: Path, *, today: date | None = None) -> tuple[AuditException, ...]:
    reference_day = today or date.today()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AuditPolicyError(f"Could not read exception policy {path}: {error}") from error
    if not isinstance(raw, dict) or set(raw.keys()) != {"exceptions"} or not isinstance(raw["exceptions"], list):
        raise AuditPolicyError(f"{path} must be a JSON object with a single 'exceptions' list.")
    seen_ids: set[str] = set()
    entries: list[AuditException] = []
    expired: list[str] = []
    for index, item in enumerate(raw["exceptions"]):
        if not isinstance(item, dict) or set(item.keys()) != _REQUIRED_EXCEPTION_KEYS:
            raise AuditPolicyError(
                f"{path} exceptions[{index}] must have exact keys {sorted(_REQUIRED_EXCEPTION_KEYS)}."
            )
        for key in _REQUIRED_EXCEPTION_KEYS:
            value = item[key]
            if not isinstance(value, str) or not value.strip():
                raise AuditPolicyError(f"{path} exceptions[{index}].{key} must be a non-empty string.")
        advisory_id = item["id"].strip()
        if advisory_id in seen_ids:
            raise AuditPolicyError(f"{path} has duplicate exception id {advisory_id!r}.")
        seen_ids.add(advisory_id)
        expiry_text = item["expires"].strip()
        if not _ISO_DATE.fullmatch(expiry_text):
            raise AuditPolicyError(f"{path} exceptions[{index}].expires must use YYYY-MM-DD.")
        try:
            expires = date.fromisoformat(expiry_text)
        except ValueError as error:
            raise AuditPolicyError(f"{path} exceptions[{index}].expires is not a valid date: {expiry_text}") from error
        entry = AuditException(
            id=advisory_id,
            package=item["package"].strip(),
            reason=item["reason"].strip(),
            expires=expires,
            owner=item["owner"].strip(),
        )
        if expires < reference_day:
            expired.append(f"{entry.id} ({entry.package}, expired {entry.expires.isoformat()}, owner {entry.owner})")
        entries.append(entry)
    if expired:
        raise AuditPolicyError("Expired dependency audit exceptions: " + "; ".join(expired))
    return tuple(entries)


def verify_workflow_pins(workflows_dir: Path) -> list[str]:
    violations: list[str] = []
    files = sorted(path for path in workflows_dir.iterdir() if path.suffix in {".yml", ".yaml"} and path.is_file())
    if not files:
        raise AuditPolicyError(f"No workflow files found under {workflows_dir}.")
    actions_dir = workflows_dir.parent / "actions"
    if actions_dir.is_dir():
        files.extend(
            sorted(path for path in actions_dir.rglob("*") if path.suffix in {".yml", ".yaml"} and path.is_file())
        )
    for file in files:
        label = str(file.relative_to(workflows_dir.parent)) if file.is_relative_to(workflows_dir.parent) else file.name
        if file.parent == workflows_dir:
            label = file.name
        for line_number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            match = _USES_LINE.match(line)
            if not match:
                continue
            target = match.group(1).strip("'\"")
            if target.startswith("./"):
                continue
            if not _PINNED_ACTION.fullmatch(target):
                violations.append(f"{label}:{line_number}: unpinned action reference {target!r}")
    return violations


def evaluate_report(
    report: dict,
    exceptions: tuple[AuditException, ...],
    *,
    allow_skipped: tuple[str, ...] = ("research-multiplier",),
) -> AuditOutcome:
    if not isinstance(report, dict) or not isinstance(report.get("dependencies"), list):
        raise AuditPolicyError("pip-audit report must be a JSON object with a 'dependencies' list.")
    allowed_skip = {normalize_package(name) for name in allow_skipped}
    used_ids: set[str] = set()
    findings: list[Finding] = []
    skipped: list[tuple[str, str]] = []
    audited = 0
    for dependency in report["dependencies"]:
        if not isinstance(dependency, dict) or not isinstance(dependency.get("name"), str):
            raise AuditPolicyError("Malformed dependency entry in pip-audit report.")
        package = dependency["name"]
        normalized = normalize_package(package)
        if "skip_reason" in dependency:
            if normalized not in allowed_skip:
                skipped.append((package, str(dependency["skip_reason"])))
            continue
        audited += 1
        version = str(dependency.get("version", ""))
        for vuln in dependency.get("vulns", ()):
            vuln_id = str(vuln["id"])
            aliases = tuple(str(alias) for alias in vuln.get("aliases", ()))
            identifiers = {vuln_id, *aliases}
            matched = next(
                (entry for entry in exceptions if normalize_package(entry.package) == normalized and entry.id in identifiers),
                None,
            )
            if matched is not None:
                used_ids.add(matched.id)
                continue
            findings.append(Finding(
                package=package,
                version=version,
                id=vuln_id,
                fix_versions=tuple(str(item) for item in vuln.get("fix_versions", ())),
                aliases=aliases,
            ))
    applied = tuple(entry for entry in exceptions if entry.id in used_ids)
    unused = tuple(entry for entry in exceptions if entry.id not in used_ids)
    return AuditOutcome(
        audited_packages=audited,
        findings=tuple(findings),
        skipped=tuple(skipped),
        applied_exceptions=applied,
        unused_exceptions=unused,
    )


def _run_pip_audit(command: list[str]) -> dict:
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit code {completed.returncode}"
        raise AuditPolicyError(f"pip-audit failed to produce JSON output: {detail}") from error
    if completed.returncode not in (0, 1):
        detail = completed.stderr.strip() or f"exit code {completed.returncode}"
        raise AuditPolicyError(f"pip-audit exited unexpectedly ({completed.returncode}): {detail}")
    return report


def _parse_today(raw: str | None) -> date | None:
    if raw is None:
        return None
    if not _ISO_DATE.fullmatch(raw):
        raise AuditPolicyError("--today must use YYYY-MM-DD.")
    return date.fromisoformat(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    policy_cmd = subparsers.add_parser("check-policy", help="Validate workflow SHA pins and exception policy offline.")
    policy_cmd.add_argument("--policy", type=Path, default=_DEFAULT_POLICY)
    policy_cmd.add_argument("--workflows", type=Path, default=_DEFAULT_WORKFLOWS)
    policy_cmd.add_argument("--today", help="Override UTC/local date (YYYY-MM-DD) for deterministic checks.")

    audit_cmd = subparsers.add_parser("audit", help="Run pip-audit and enforce the dated exception policy.")
    audit_cmd.add_argument("--policy", type=Path, default=_DEFAULT_POLICY)
    audit_cmd.add_argument("--input", type=Path, help="Evaluate a saved pip-audit JSON report instead of running pip-audit.")
    audit_cmd.add_argument("--today", help="Override date (YYYY-MM-DD) for deterministic exception expiry checks.")
    audit_cmd.add_argument(
        "--strict-unused",
        action="store_true",
        help="Fail when the exception policy contains entries that did not match any vulnerability.",
    )

    args = parser.parse_args(argv)
    try:
        today = _parse_today(args.today)
        exceptions = load_exceptions(args.policy, today=today)
        if args.command == "check-policy":
            violations = verify_workflow_pins(args.workflows)
            if violations:
                for line in violations:
                    print(line, file=sys.stderr)
                return 1
            print(f"Policy OK: all workflow actions are SHA-pinned; {len(exceptions)} active exception(s).")
            return 0

        if args.input is not None:
            report = json.loads(args.input.read_text(encoding="utf-8"))
        else:
            report = _run_pip_audit([sys.executable, "-m", "pip_audit", "--format", "json", "--skip-editable"])
        outcome = evaluate_report(report, exceptions)
    except (AuditPolicyError, OSError, json.JSONDecodeError) as error:
        print(f"Dependency audit error: {error}", file=sys.stderr)
        return 1

    if outcome.skipped:
        for package, reason in outcome.skipped:
            print(f"Unexpected skipped dependency: {package} ({reason})", file=sys.stderr)
        return 1
    if outcome.unused_exceptions:
        for entry in outcome.unused_exceptions:
            print(
                f"Warning: unused dependency audit exception: {entry.id} "
                f"({entry.package}, expires {entry.expires.isoformat()}, owner {entry.owner})",
                file=sys.stderr,
            )
    if outcome.findings:
        for finding in outcome.findings:
            fixes = ", ".join(finding.fix_versions) if finding.fix_versions else "none"
            print(f"Vulnerability: {finding.package}=={finding.version} {finding.id} (fix: {fixes})", file=sys.stderr)
        return 1
    if outcome.unused_exceptions and args.strict_unused:
        return 1
    print(
        f"Dependency audit passed: {outcome.audited_packages} packages audited, "
        f"0 unexcused vulnerabilities, {len(outcome.applied_exceptions)} exception(s) applied."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
