# SPDX-License-Identifier: Apache-2.0
"""Classify CI regression scope and run deterministic pytest shards against an installed wheel."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys


# Changes confined to these paths cannot affect the database boundary or proof checking (#169).
SAFE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^web/"),
    re.compile(r"^research_multiplier/workbench/app/"),
    re.compile(r"^docs/"),
    re.compile(r"^brand/"),
    re.compile(r"^desktop/"),
    re.compile(r"^\.github/(ISSUE_TEMPLATE/|pull_request_template\.md$)"),
    re.compile(r"^[^/]+\.md$"),
    re.compile(r"^changes/[1-9][0-9]*\.md$"),
    re.compile(r"^tests/compat_validation/PACKAGE_VERSION$"),
)

# Files under tests/postgres/ that carry pytest.mark.lean and must keep Lean regressions enabled.
LEAN_MARKED_POSTGRES_TESTS: frozenset[str] = frozenset({
    "tests/postgres/test_claim_assurance.py",
    "tests/postgres/test_library_revisions.py",
})

# Fail-closed allowlist of non-SAFE paths that still run PostgreSQL regressions on PRs
# but cannot affect Lean proof checking or tests/lean/.
LEAN_SAFE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^scripts/(?!ci_scope\.py$).+"),
    re.compile(r"^tests/offline/"),
    re.compile(r"^tests/fixtures/"),
    re.compile(r"^\.github/workflows/(?!checks\.yml$).+"),
    re.compile(r"^tests/postgres/"),
    # Non-Lean CLI commands (exclude lean/formalization/doctor/advance/eval/trust CLIs).
    re.compile(
        r"^research_multiplier/cli/(?:"
        r"agent_cli|goal_cli|intake_cli|literature_cli|plan_cli|"
        r"research_cli|review_cli|scope_cli|setup_cli|workbench_cli"
        r")\.py$"
    ),
    # Non-Lean workbench UI, desktop, collaboration, and source-folder workflows.
    re.compile(
        r"^research_multiplier/workflows/workbench_(?:"
        r"agent_work|agents|clarification|conversations|goal_review|"
        r"intake|library|project_canvas|results|review|sections|squads"
        r")\.py$"
    ),
    re.compile(
        r"^research_multiplier/workflows/(?:"
        r"agent_guide|agent_work_git|agent_work_handoffs|agent_work_runner|"
        r"claim_references|claim_withdrawal|"
        r"desktop_intake|desktop_intake_confirm|desktop_intake_draft|"
        r"desktop_library|desktop_pdf|desktop_references|"
        r"desktop_source|desktop_source_watch|desktop_workspace|"
        r"goal_suggestions|handoff_renderers|literature|literature_vectors|"
        r"release_updates|research_handoff|research_metrics|"
        r"research_plans|research_resume|research_review|"
        r"source_run_directory|source_worktree|source_writeback|workspace_events"
        r")\.py$"
    ),
    re.compile(r"^research_multiplier/workbench/(?:desktop|runtime_updates)\.py$"),
)

_VERSION_LINE = re.compile(r'^[+-]version = "[0-9.]+"$')


@dataclass(frozen=True)
class ScopeDecision:
    full: bool
    lean: bool
    full_reason: str
    lean_reason: str


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def is_version_only_pyproject(base: str, head: str, path: str = "pyproject.toml") -> bool:
    """Return True if pyproject.toml only changed its static [project] version line."""
    diff = _git("diff", "--unified=0", base, head, "--", path)
    lines = [
        line
        for line in diff.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    return bool(lines) and all(_VERSION_LINE.fullmatch(line) for line in lines)


def _is_safe(path: str, *, version_only_pyproject: bool) -> bool:
    if path == "pyproject.toml" and version_only_pyproject:
        return True
    return any(pattern.match(path) for pattern in SAFE_PATTERNS)


def _is_lean_safe(path: str, *, version_only_pyproject: bool) -> bool:
    if _is_safe(path, version_only_pyproject=version_only_pyproject):
        return True
    if path in LEAN_MARKED_POSTGRES_TESTS:
        return False
    return any(pattern.match(path) for pattern in LEAN_SAFE_PATTERNS)


def classify_scope(
    event: str,
    changed_files: list[str],
    *,
    version_only_pyproject: bool = False,
) -> ScopeDecision:
    """Determine whether PostgreSQL (`full`) and Lean (`lean`) regressions must run."""
    if event != "pull_request":
        reason = f"{event} runs the full regressions"
        return ScopeDecision(full=True, lean=True, full_reason=reason, lean_reason=reason)

    if not changed_files:
        reason = "empty diff runs the full regressions"
        return ScopeDecision(full=True, lean=True, full_reason=reason, lean_reason=reason)

    non_safe = [path for path in changed_files if not _is_safe(path, version_only_pyproject=version_only_pyproject)]
    if not non_safe:
        reason = "only the interface, documentation and version records changed"
        return ScopeDecision(full=False, lean=False, full_reason=reason, lean_reason=reason)

    full_reason = f"changes outside the interface and records, for example {non_safe[0]}"
    non_lean_safe = [
        path for path in changed_files if not _is_lean_safe(path, version_only_pyproject=version_only_pyproject)
    ]
    if not non_lean_safe:
        return ScopeDecision(
            full=True,
            lean=False,
            full_reason=full_reason,
            lean_reason=(
                "changes stay within non-Lean scripts, CLI/workbench/desktop workflows, "
                "offline/fixture/non-Lean PostgreSQL tests, or non-checks workflows"
            ),
        )
    return ScopeDecision(
        full=True,
        lean=True,
        full_reason=full_reason,
        lean_reason=f"changes can affect Lean verification or proof paths, for example {non_lean_safe[0]}",
    )


class _ShardPlugin:
    def __init__(self, shard_index: int, shard_total: int) -> None:
        self._index = shard_index
        self._total = shard_total

    def pytest_collection_modifyitems(self, config, items: list) -> None:
        selected = []
        deselected = []
        for idx, item in enumerate(items):
            if idx % self._total == self._index:
                selected.append(item)
            else:
                deselected.append(item)
        if deselected:
            config.hook.pytest_deselected(items=deselected)
            items[:] = selected


def _cmd_scope(args: argparse.Namespace) -> int:
    changed_files: list[str] = []
    version_only = False
    if args.event == "pull_request":
        changed_files = _git("diff", "--name-only", args.base, args.head).split()
        if "pyproject.toml" in changed_files:
            version_only = is_version_only_pyproject(args.base, args.head)
    decision = classify_scope(args.event, changed_files, version_only_pyproject=version_only)
    print(f"PostgreSQL regressions: {decision.full} ({decision.full_reason})")
    print(f"Lean regressions: {decision.lean} ({decision.lean_reason})")
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as output:
            output.write(f"full={'true' if decision.full else 'false'}\n")
            output.write(f"lean={'true' if decision.lean else 'false'}\n")
    if args.step_summary:
        with Path(args.step_summary).open("a", encoding="utf-8") as summary:
            summary.write(f"- PostgreSQL regressions: {'run' if decision.full else 'skipped'} ({decision.full_reason}).\n")
            summary.write(f"- Lean regressions: {'run' if decision.lean else 'skipped'} ({decision.lean_reason}).\n")
    return 0


def _cmd_gate() -> int:
    """Check the classifier and the results of its four downstream jobs."""
    if os.environ.get("SCOPE_RESULT") != "success":
        raise SystemExit("Regression scope classification did not succeed.")
    full = os.environ.get("FULL_REQUIRED")
    lean = os.environ.get("LEAN_REQUIRED")
    if full not in ("true", "false") or lean not in ("true", "false"):
        raise SystemExit(f"Invalid regression scope: full={full!r}, lean={lean!r}.")
    if lean == "true" and full == "false":
        raise SystemExit("Lean regressions require PostgreSQL regressions.")

    errors = []
    for name, required, result in (
        ("postgres-inrepo", full, os.environ.get("PG_INREPO_RESULT")),
        ("postgres-compat", full, os.environ.get("PG_COMPAT_RESULT")),
        ("lean-inrepo", lean, os.environ.get("LEAN_INREPO_RESULT")),
        ("lean-compat", lean, os.environ.get("LEAN_COMPAT_RESULT")),
    ):
        allowed = ("success",) if required == "true" else ("success", "skipped")
        if result not in allowed:
            errors.append(f"{name}={result!r} (expected {' or '.join(allowed)})")
    if errors:
        raise SystemExit("Required release regressions failed: " + ", ".join(errors))
    print("All required release regression lanes passed.")
    return 0


def _cmd_run_shard(args: argparse.Namespace) -> int:
    if args.total < 1 or not (1 <= args.shard <= args.total):
        raise SystemExit(f"Invalid shard {args.shard}/{args.total}.")
    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]
    if not pytest_args:
        raise SystemExit("Supply pytest arguments after '--'.")

    # Ensure imports resolve against the installed wheel rather than a workspace checkout.
    if args.workspace:
        workspace = Path(args.workspace).resolve()
        sys.path = [entry for entry in sys.path if not Path(entry or ".").resolve().is_relative_to(workspace)]
        import research_multiplier

        installed = Path(research_multiplier.__file__).resolve()
        if installed.is_relative_to(workspace):
            raise SystemExit(f"Expected installed wheel outside workspace, got {installed}.")

    import pytest

    plugin = _ShardPlugin(args.shard - 1, args.total)
    code = int(pytest.main(pytest_args, plugins=[plugin]))
    if code == 5:
        raise SystemExit(f"Shard {args.shard}/{args.total} collected zero tests.")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    scope_cmd = subparsers.add_parser("scope", help="Compute full and lean regression flags for GitHub Actions.")
    scope_cmd.add_argument("--event", required=True)
    scope_cmd.add_argument("--base", default="HEAD^1")
    scope_cmd.add_argument("--head", default="HEAD")
    scope_cmd.add_argument("--github-output")
    scope_cmd.add_argument("--step-summary")

    subparsers.add_parser("gate", help="Verify regression scope and job results from GitHub Actions.")

    shard_cmd = subparsers.add_parser("run-shard", help="Run one deterministic pytest shard.")
    shard_cmd.add_argument("--shard", type=int, required=True)
    shard_cmd.add_argument("--total", type=int, required=True)
    shard_cmd.add_argument("--workspace", help="Verify research_multiplier is imported from outside this directory.")
    shard_cmd.add_argument("pytest_args", nargs=argparse.REMAINDER)

    args = parser.parse_args(argv)
    if args.command == "scope":
        return _cmd_scope(args)
    if args.command == "gate":
        return _cmd_gate()
    return _cmd_run_shard(args)


if __name__ == "__main__":
    raise SystemExit(main())
