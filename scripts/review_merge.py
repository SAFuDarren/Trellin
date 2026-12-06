# SPDX-License-Identifier: Apache-2.0
"""Recheck a reviewed PR from the upstream checkout, stamp release metadata, or apply an owner squash merge."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from check_package_version import CHANGE_FILE_PATTERN, is_release_stamp_commit, stamp_worktree
from check_privacy import fetch_pull_request, scan_pull_request
from tasks import check_pull_request, finish_merged_claim, gh, label_names, repository_name

ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[0-9a-f]{40}")
REVIEW_SENSITIVE = {"scripts/tasks.py", "scripts/review_merge.py", "scripts/check_package_version.py",
                    "scripts/check_privacy.py", "scripts/submit_pr.py"}


def api(path: str, *flags: str) -> dict | list:
    return json.loads(gh("api", path, *flags))


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def require_main_target(pull: dict, upstream: str) -> None:
    base = pull["base"]
    if base["ref"] != "main" or base["repo"]["full_name"].casefold() != upstream.casefold():
        raise SystemExit(f"The pull request must target {upstream}:main.")


def pull_snapshot(pull: dict, upstream: str) -> tuple[str, bool]:
    if pull["state"] != "open" or pull["draft"]:
        raise SystemExit("Review an open, non-draft pull request.")
    require_main_target(pull, upstream)
    head = pull["head"]
    source = (head.get("repo") or {}).get("full_name")
    if not source or not SHA.fullmatch(head["sha"]):
        raise SystemExit("The pull request has no verifiable source repository and head commit.")
    owner = upstream.split("/", 1)[0]
    outside = source.casefold() != upstream.casefold() or pull["user"]["login"].casefold() != owner.casefold()
    return head["sha"], outside


def workflow_runs(upstream: str, pull: dict, head: str) -> dict[int, dict]:
    pages = api(f"repos/{upstream}/actions/runs?event=pull_request&head_sha={head}&per_page=100", "--paginate", "--slurp")
    source = pull["head"]["repo"]["full_name"].casefold()
    return {
        run["check_suite_id"]: run
        for page in pages for run in page["workflow_runs"]
        if run["event"] == "pull_request" and run["head_sha"] == head and run["head_branch"] == pull["head"]["ref"]
        and (run.get("head_repository") or {}).get("full_name", "").casefold() == source
    }


def check_succeeded(run: dict) -> bool:
    return run["status"] == "completed" and run["conclusion"] == "success"


def workflow_key(run: dict) -> tuple[int, str]:
    return run["workflow_id"], run["path"]


def current_workflows(workflows: dict[int, dict], pull: dict, base: str) -> dict[tuple[int, str], dict]:
    current = {}
    base_repository = pull["base"]["repo"]["id"]
    head_repository = pull["head"]["repo"]["id"]
    for run in sorted(workflows.values(), key=lambda item: item["run_number"]):
        if any(
            pr["number"] == pull["number"] and pr["base"]["ref"] == "main" and pr["base"]["sha"] == base
            and pr["head"]["sha"] == pull["head"]["sha"] and pr["head"]["ref"] == pull["head"]["ref"]
            and (pr["base"].get("repo") or {}).get("id") == base_repository
            and (pr["head"].get("repo") or {}).get("id") == head_repository
            for pr in run.get("pull_requests", [])
        ):
            current[workflow_key(run)] = run
    return current


def suite_id(check: dict) -> int | None:
    return (check.get("check_suite") or {}).get("id")


def required_checks(upstream: str, head: str, pull: dict | None = None, base: str | None = None) -> int:
    rules = api(f"repos/{upstream}/rules/branches/main")
    expected = {
        (check["context"], check.get("integration_id"))
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    }
    if not expected:
        raise SystemExit("No effective required check policy found on main.")
    pages = api(f"repos/{upstream}/commits/{head}/check-runs?filter=latest&per_page=100", "--paginate", "--slurp")
    runs = [run for page in pages for run in page["check_runs"] if run["head_sha"] == head]
    blocked = []
    workflows, current = None, {}
    for context, app_id in expected:
        matches = [run for run in runs
                   if run["name"] == context and (not app_id or (run.get("app") or {}).get("id") == app_id)]
        successes = {suite_id(run) for run in matches if check_succeeded(run)}
        if not successes:
            blocked.append(context)
            continue
        failures = [run for run in matches if not check_succeeded(run)]
        # GitHub supplies PR associations for upstream Actions runs. Fork runs can omit them.
        actions = any((run.get("app") or {}).get("slug") == "github-actions" for run in matches)
        require_association = bool(pull and actions and (
            pull["head"]["repo"]["full_name"].casefold() == upstream.casefold()
            or any(run.get("pull_requests") for run in matches)
        ))
        cancellations = failures and all(run["conclusion"] == "cancelled" for run in failures)
        if app_id and pull and base and (require_association or cancellations):
            if workflows is None:
                workflows = workflow_runs(upstream, pull, head)
                current = current_workflows(workflows, pull, base)
            if require_association:
                relevant = {workflow_key(workflows[suite]) for suite in map(suite_id, matches) if suite in workflows}
                if not relevant or any(key not in current or current[key]["check_suite_id"] not in successes
                                       for key in relevant):
                    blocked.append(context)
                    continue
            # Discard only completed cancellations that can be shown to have been replaced.
            unresolved = []
            for failure in failures:
                prior = workflows.get(suite_id(failure))
                latest = current.get(workflow_key(prior)) if prior else None
                if not (failure["status"] == "completed" and failure["conclusion"] == "cancelled"
                        and latest and latest["run_number"] > prior["run_number"]
                        and latest["check_suite_id"] in successes and check_succeeded(latest)):
                    unresolved.append(failure)
            failures = unresolved
        if failures:
            blocked.append(context)
    if blocked:
        raise SystemExit(f"Required checks without a matching success on {head}: {', '.join(sorted(blocked))}.")
    return len(expected)


def check_version(
    base: str,
    head: str,
    bump: str | None = None,
    *,
    mode: str = "pr",
    issue: int | None = None,
) -> None:
    cmd = [
        sys.executable,
        str(ROOT / "scripts/check_package_version.py"),
        "--base", base,
        "--candidate", head,
        "--mode", mode,
    ]
    if bump is not None:
        cmd.extend(["--bump", bump])
    if issue is not None:
        cmd.extend(["--issue", str(issue)])
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode:
        raise SystemExit("Version and change-file preflight failed. Fix the release metadata and retry.")


def fetch_pull_head(upstream: str, pr: int) -> None:
    git("fetch", "--no-tags", "--no-write-fetch-head", f"https://github.com/{upstream}.git",
        "refs/heads/main", f"refs/pull/{pr}/head")


def stamped_issue(head: str, pull: dict, *, base: str | None = None, merged: str | None = None) -> int | None:
    if "no-issue" in label_names(pull):
        return None
    if is_release_stamp_commit(head, cwd=ROOT):
        changes = git("diff", "--no-renames", "--diff-filter=D", "--name-only", f"{head}^1", head, "--", "changes")
        match = CHANGE_FILE_PATTERN.fullmatch(changes)
        if not match:
            raise SystemExit("The release stamp must consume exactly one issue change file.")
        return int(match.group(1))
    if merged:
        changes = git("diff", "--no-renames", "--diff-filter=AM", "--name-only", f"{merged}^1", merged, "--", "changes")
    elif base:
        changes = git("diff", "--no-renames", "--diff-filter=AM", "--name-only", f"{base}...{head}", "--", "changes")
    else:
        raise SystemExit("Cannot resolve issue change file without base or merge commit.")
    match = CHANGE_FILE_PATTERN.fullmatch(changes)
    if not match:
        raise SystemExit("The pull request must add or update exactly one issue change file.")
    return int(match.group(1))


def finish_merge(upstream: str, pr: int, head: str, merged: str, *, pull: dict | None = None,
                 issue_number: int | None = None) -> int:
    print(f"Merged #{pr} as {merged}.")
    try:
        if pull is None:
            pull = api(f"repos/{upstream}/pulls/{pr}")
        require_main_target(pull, upstream)
        if not pull.get("merged") or pull.get("merge_commit_sha") != merged or not SHA.fullmatch(merged):
            raise SystemExit("GitHub has not confirmed the same merge commit.")
        if pull["head"]["sha"] != head:
            raise SystemExit("The merged pull request does not match the reviewed head.")
        if "no-issue" in label_names(pull) and issue_number is None:
            return 0
        if issue_number is None:
            fetch_pull_head(upstream, pr)
            issue_number = stamped_issue(head, pull, base=pull["base"].get("sha"), merged=merged)
        state = finish_merged_claim(upstream, pull, issue_number)
        print(f"Recorded claim completion on #{issue_number}. Issue is {state.lower()}.")
    except (OSError, SystemExit) as error:
        print(f"Merge succeeded; issue closeout is pending: {error}", file=sys.stderr)
        print(f"Retry with: python scripts/review_merge.py {pr} --head {head} --merge", file=sys.stderr)
        return 1
    return 0


def check_candidate(
    upstream: str,
    pr: int,
    base: str,
    head: str,
    bump: str | None,
    *,
    mode: str = "pr",
) -> None:
    fetch_pull_head(upstream, pr)
    resolved_mode = mode
    if mode == "merge":
        resolved_mode = "stamped" if is_release_stamp_commit(head, cwd=ROOT) else "pr"
    check_version(base, head, bump, mode=resolved_mode)


def push_stamped_head(upstream: str, pull: dict, stamped_sha: str) -> None:
    source = pull["head"]["repo"]["full_name"]
    branch = pull["head"]["ref"]
    remote = "origin" if source.casefold() == upstream.casefold() else f"https://github.com/{source}.git"
    git("push", remote, f"{stamped_sha}:refs/heads/{branch}")


def privacy_findings(upstream: str, pr: int) -> list:
    """The repository is public: the PR's text, commits and identities must hold no local details (#307)."""
    return scan_pull_request(fetch_pull_request(pr, upstream))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pr", type=int)
    parser.add_argument("--head", type=str.lower, help="The full commit SHA reviewed by the owner.")
    parser.add_argument("--stamp", action="store_true", help="Optional: fold pending changes/<issue>.md into the next version and push a signed-off stamp commit to the PR branch.")
    parser.add_argument("--merge", action="store_true", help="Apply the verified squash merge on a task PR (with changes/<issue>.md) or a stamped release PR.")
    parser.add_argument("--bump", choices=("patch", "minor", "major"), default=None)
    parser.add_argument("--reviewed-workflow-changes", action="store_true",
                        help="Confirm separate owner review of an outside PR's workflow or merge-check changes.")
    args = parser.parse_args(argv)
    if args.stamp and args.merge:
        parser.error("Use either --stamp or --merge, not both.")
    if args.pr <= 0 or (args.head and not SHA.fullmatch(args.head)) or ((args.merge or args.stamp) and not args.head):
        parser.error("Use a positive PR number and a full --head SHA. --stamp and --merge require --head.")

    upstream = repository_name()
    owner = upstream.split("/", 1)[0]
    if api("user")["login"].casefold() != owner.casefold():
        raise SystemExit("The repository owner must run this preflight and merge.")
    os.environ["GH_REPO"] = upstream
    endpoint = f"repos/{upstream}/pulls/{args.pr}"
    pull = api(endpoint)
    if args.merge and pull.get("merged"):
        require_main_target(pull, upstream)
        if pull["head"]["sha"] != args.head:
            raise SystemExit("The merged pull request does not match the reviewed head.")
        return finish_merge(upstream, args.pr, args.head, pull.get("merge_commit_sha") or "", pull=pull)

    base_ref = f"repos/{upstream}/git/ref/heads/main"
    base = api(base_ref)["object"]["sha"]
    if (args.merge or args.stamp) and (git("rev-parse", "HEAD") != base or git("status", "--porcelain")):
        raise SystemExit("Run the stamp or merge from a clean checkout of the current upstream main.")

    head, outside = pull_snapshot(pull, upstream)
    if args.head and head != args.head:
        raise SystemExit("The pull request head has changed since the reviewed SHA.")
    if outside:
        license_review = api(f"repos/{upstream}/issues/24")
        if license_review["state"] != "closed" or license_review.get("state_reason") != "completed":
            raise SystemExit("Confirm and close the license review in issue #24 as completed before merging outside work.")
    version_mode = "merge" if args.merge else "pr"
    check_candidate(upstream, args.pr, base, head, args.bump, mode=version_mode)
    if outside and not args.reviewed_workflow_changes:
        changed = git("diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", base, head).split("\0")
        if any(path.startswith((".github/workflows/", ".github/actions/")) or path in REVIEW_SENSITIVE
               for path in changed):
            raise SystemExit("Separately review the outside PR's workflow changes before confirming them.")

    findings = privacy_findings(upstream, args.pr)
    if findings:
        print("\n".join(str(finding) for finding in findings))
        raise SystemExit("Remove local or private details from the PR text, comments or commits before merging.")
    check_base = None if args.stamp else base
    count = required_checks(upstream, head, pull, check_base)
    latest = api(endpoint)
    if pull_snapshot(latest, upstream) != (head, outside) or api(base_ref)["object"]["sha"] != base:
        raise SystemExit("The candidate or main changed during preflight. Review the new state and retry.")
    review = json.loads(gh("pr", "view", str(args.pr), "--json", "reviewDecision"))
    issue_number = stamped_issue(head, latest, base=base) if args.merge else None
    if review["reviewDecision"] == "CHANGES_REQUESTED" or check_pull_request(upstream, latest, issue_number=issue_number):
        raise SystemExit("The review or current issue claim must be resolved before merging.")
    print(f"#{args.pr} {head} passed preflight with {count} required checks on main {base}.")
    if args.stamp:
        stamped_sha, next_version, resolved_bump = stamp_worktree(ROOT, base, head, bump=args.bump)
        push_stamped_head(upstream, latest, stamped_sha)
        print(
            f"Stamped #{args.pr} for {next_version} ({resolved_bump}) as {stamped_sha}. "
            f"After CI passes on {stamped_sha}, run: python scripts/review_merge.py {args.pr} --head {stamped_sha} --merge"
        )
        return 0
    if args.merge:
        try:
            merged = api(f"{endpoint}/merge", "--method", "PUT", "-f", "merge_method=squash", "-f", f"sha={head}")
        except SystemExit:
            # A lost response can follow a committed GitHub merge. Read back its result before retrying.
            after = api(endpoint)
            if not after.get("merged") or after["head"]["sha"] != head:
                raise
            return finish_merge(upstream, args.pr, head, after.get("merge_commit_sha") or "", pull=after,
                                issue_number=issue_number)
        if not merged["merged"]:
            raise SystemExit(f"GitHub declined the merge: {merged['message']}")
        return finish_merge(upstream, args.pr, head, merged["sha"], issue_number=issue_number)
    return 0


if __name__ == "__main__":
    sys.exit(main())
