# SPDX-License-Identifier: Apache-2.0
"""The owner validates current PR metadata and the exact reviewed submission."""

import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
UPSTREAM = "owner/Trellin"
BASE = "b" * 40
HEAD = "a" * 40
PR = f"repos/{UPSTREAM}/pulls/4"
MERGED = "c" * 40
MAIN = f"repos/{UPSTREAM}/git/ref/heads/main"


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("review_merge", SCRIPTS / "review_merge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def candidate(review, monkeypatch):
    pull = {
        "number": 4,
        "body": "Refs #12",
        "state": "open",
        "draft": False,
        "head": {"sha": HEAD, "ref": "fix/demo", "repo": {"full_name": UPSTREAM}},
        "base": {"ref": "main", "repo": {"full_name": UPSTREAM}},
        "user": {"login": "owner"},
    }
    records = {
        "user": {"login": "owner"},
        MAIN: {"object": {"sha": BASE}},
        PR: pull,
        f"{PR}/merge": {"merged": True, "sha": MERGED},
        f"repos/{UPSTREAM}/issues/24": {"state": "open"},
    }
    api_calls = []
    git_calls = []

    def api(path, *flags):
        api_calls.append((path, *flags))
        if path == f"{PR}/merge" and records[path]["merged"]:
            pull.update(state="closed", merged=True, merge_commit_sha=MERGED)
        return records[path]

    def git(*args):
        git_calls.append(args)
        if args[0] == "diff" and args[-1] == "changes":
            return "changes/12.md"
        return {"rev-parse": BASE, "status": "", "diff": "README.md\0", "fetch": ""}[args[0]]

    monkeypatch.setenv("GH_REPO", UPSTREAM)
    monkeypatch.setattr(review, "api", api)
    monkeypatch.setattr(review, "git", git)
    monkeypatch.setattr(review, "repository_name", lambda: UPSTREAM)
    monkeypatch.setattr(review, "check_candidate", lambda *args, **kwargs: None)
    monkeypatch.setattr(review, "required_checks", lambda *args: 12)
    monkeypatch.setattr(review, "privacy_findings", lambda *args: [])
    monkeypatch.setattr(review, "gh", lambda *args: json.dumps({"reviewDecision": ""}))
    monkeypatch.setattr(review, "check_pull_request", lambda *args, **kwargs: 0)
    monkeypatch.setattr(review, "is_release_stamp_commit", lambda *args, **kwargs: ("1.0.221", "patch"))
    monkeypatch.setattr(review, "finish_merged_claim", lambda *args: "OPEN")
    return pull, records, api_calls, git_calls


def test_read_only_preflight_and_explicit_owner_merge(review, candidate, capsys, monkeypatch):
    _, _, api_calls, _ = candidate
    modes = []
    monkeypatch.setattr(review, "check_candidate", lambda *args, **kwargs: modes.append(kwargs.get("mode")))

    assert review.main(["4"]) == 0
    assert not any("--method" in call for call in api_calls)
    assert "12 required checks" in capsys.readouterr().out
    assert modes == ["pr"]

    assert review.main(["4", "--head", HEAD, "--merge"]) == 0
    writes = [call for call in api_calls if "--method" in call]
    assert writes == [(f"{PR}/merge", "--method", "PUT", "-f", "merge_method=squash", "-f", f"sha={HEAD}")]
    assert modes == ["pr", "merge"]
    assert "Issue is open" in capsys.readouterr().out


def test_single_pass_unstamped_pr_merges_directly_without_stamp(review, candidate, monkeypatch, capsys):
    _, _, api_calls, _ = candidate
    finished = []
    monkeypatch.setattr(review, "is_release_stamp_commit", lambda *args, **kwargs: None)
    monkeypatch.setattr(review, "finish_merged_claim", lambda upstream, pull, issue: finished.append((upstream, pull["merge_commit_sha"], issue)) or "CLOSED")

    assert review.main(["4", "--head", HEAD, "--merge"]) == 0
    writes = [call for call in api_calls if "--method" in call]
    assert writes == [(f"{PR}/merge", "--method", "PUT", "-f", "merge_method=squash", "-f", f"sha={HEAD}")]
    assert finished == [(UPSTREAM, MERGED, 12)]
    assert "Issue is closed" in capsys.readouterr().out


@pytest.mark.parametrize("changes", ["", "changes/12.md\nchanges/13.md", "changes/0.md"])
def test_unstamped_pr_merge_requires_exactly_one_issue_change_file(review, candidate, monkeypatch, changes):
    git = review.git
    monkeypatch.setattr(review, "is_release_stamp_commit", lambda *args, **kwargs: None)
    monkeypatch.setattr(review, "git", lambda *args: changes if args[-1] == "changes" else git(*args))
    with pytest.raises(SystemExit, match="exactly one issue change file"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert not any("--method" in call for call in candidate[2])


def test_merge_retry_repairs_closeout_without_merging_again(review, candidate, monkeypatch, capsys):
    pull, _, api_calls, _ = candidate
    pull["body"] = "Closes #12"
    finished = []

    def finish(upstream, latest, issue_number):
        finished.append((upstream, latest["merge_commit_sha"], issue_number))
        if len(finished) == 1:
            raise SystemExit("simulated label write failure")
        return "CLOSED"

    monkeypatch.setattr(review, "finish_merged_claim", finish)
    args = ["4", "--head", HEAD, "--merge"]
    assert review.main(args) == 1
    report = capsys.readouterr()
    assert "Merged #4" in report.out
    assert "issue closeout is pending" in report.err
    assert "--merge" in report.err
    monkeypatch.setattr(review, "required_checks", lambda *_: pytest.fail("a recovery must not rerun preflight"))
    assert review.main(args) == 0
    assert "Issue is closed" in capsys.readouterr().out
    assert finished == [(UPSTREAM, MERGED, 12)] * 2
    assert len([call for call in api_calls if "--method" in call]) == 1
    with pytest.raises(SystemExit, match="does not match the reviewed head"):
        review.main(["4", "--head", "d" * 40, "--merge"])


def test_lost_merge_response_reads_back_exact_result(review, candidate, monkeypatch):
    api = review.api
    writes = []
    finished = []

    def lose_response(path, *flags):
        result = api(path, *flags)
        if path == f"{PR}/merge":
            writes.append(path)
            raise SystemExit("simulated lost response")
        return result

    def finish(upstream, pull, issue_number):
        finished.append((pull["merge_commit_sha"], issue_number))
        return "OPEN"

    monkeypatch.setattr(review, "api", lose_response)
    monkeypatch.setattr(review, "finish_merged_claim", finish)
    assert review.main(["4", "--head", HEAD, "--merge"]) == 0
    assert writes == [f"{PR}/merge"]
    assert finished == [(MERGED, 12)]


@pytest.mark.parametrize("changes", ["", "changes/12.md\nchanges/13.md", "changes/0.md"])
def test_stamp_must_identify_one_issue(review, candidate, monkeypatch, changes):
    git = review.git
    monkeypatch.setattr(review, "git", lambda *args: changes if args[-1] == "changes" else git(*args))
    with pytest.raises(SystemExit, match="exactly one issue"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert not any("--method" in call for call in candidate[2])


def test_stamp_pushes_release_stamp_commit_without_merging(review, candidate, capsys, monkeypatch):
    _, _, api_calls, _ = candidate
    stamped = "f" * 40
    pushed = []
    monkeypatch.setattr(review, "stamp_worktree", lambda *args, **kwargs: (stamped, "1.0.211", "patch"))
    monkeypatch.setattr(review, "push_stamped_head", lambda upstream, pull, sha: pushed.append((upstream, pull["head"]["ref"], sha)))

    assert review.main(["4", "--head", HEAD, "--stamp"]) == 0
    assert not any("--method" in call for call in api_calls)
    assert pushed == [(UPSTREAM, "fix/demo", stamped)]
    out = capsys.readouterr().out
    assert f"Stamped #4 for 1.0.211 (patch) as {stamped}" in out
    assert f"--head {stamped} --merge" in out


def test_merge_requires_the_reviewed_head(review, candidate):
    _, _, api_calls, _ = candidate

    with pytest.raises(SystemExit):
        review.main(["4", "--merge"])
    assert not api_calls
    with pytest.raises(SystemExit, match="head has changed"):
        review.main(["4", "--head", "d" * 40, "--merge"])
    assert not any("--method" in call for call in api_calls)


def test_old_green_checks_cannot_merge_released_claim(review, candidate, monkeypatch):
    _, _, api_calls, _ = candidate
    monkeypatch.setattr(review, "check_pull_request", lambda *args, **kwargs: 1)

    with pytest.raises(SystemExit, match="current issue claim"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert not any("--method" in call for call in api_calls)


def test_main_advancing_after_preflight_stops_the_merge(review, candidate, monkeypatch):
    _, records, api_calls, _ = candidate

    def passed_on_previous_base(*args):
        records[MAIN]["object"]["sha"] = "e" * 40
        return 12

    monkeypatch.setattr(review, "required_checks", passed_on_previous_base)
    with pytest.raises(SystemExit, match="main changed"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert not any("--method" in call for call in api_calls)


def test_non_owner_cannot_merge(review, candidate):
    _, records, api_calls, _ = candidate
    records["user"]["login"] = "peer"

    with pytest.raises(SystemExit, match="repository owner"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert api_calls == [("user",)]


def test_outside_merge_waits_for_license_and_separate_workflow_review(review, candidate, monkeypatch):
    pull, records, api_calls, _ = candidate
    pull["head"]["repo"]["full_name"] = "peer/Trellin"
    pull["user"]["login"] = "peer"
    args = ["4", "--head", HEAD, "--merge"]
    license_review = records[f"repos/{UPSTREAM}/issues/24"]
    license_review.update(state="closed", state_reason="not_planned")
    with pytest.raises(SystemExit, match="license review"):
        review.main(args)

    license_review.update(state_reason="completed")
    git = review.git
    monkeypatch.setattr(review, "git", lambda *args: ".github/workflows/tests.yml\0" if args[:2] == ("diff", "--no-ext-diff") else git(*args))
    with pytest.raises(SystemExit, match="workflow changes"):
        review.main(args)
    assert not any("--method" in call for call in api_calls)

    assert review.main([*args, "--reviewed-workflow-changes"]) == 0


@pytest.mark.parametrize("head,app_id,conclusion", [(BASE, 10, "success"), (HEAD, 20, "success"), (HEAD, 10, "failure")])
def test_required_check_needs_matching_commit_and_app(review, monkeypatch, head, app_id, conclusion):
    rules = [{"type": "required_status_checks", "parameters": {"required_status_checks": [
        {"context": "Check this PR", "integration_id": 10},
    ]}}]
    check = {"head_sha": head, "app": {"id": app_id}, "status": "completed",
             "conclusion": conclusion, "name": "Check this PR"}
    monkeypatch.setattr(review, "api", lambda endpoint, *flags: rules if "/rules/" in endpoint else [{"check_runs": [check]}])

    with pytest.raises(SystemExit, match="Check this PR"):
        review.required_checks(UPSTREAM, HEAD)

    check.update(head_sha=HEAD, conclusion="success", app={"id": 10})
    assert review.required_checks(UPSTREAM, HEAD) == 1


def test_local_details_in_the_pull_request_block_the_merge(review, candidate, monkeypatch, capsys):
    # #307: the repository is public, so a PR that names a contributor's local paths cannot merge.
    monkeypatch.setattr(review, "privacy_findings", lambda *args: ["PR #4:1: home path — write ~/…"])
    with pytest.raises(SystemExit, match="Remove local or private details"):
        review.main(["4", "--head", HEAD, "--merge"])
    assert "home path" in capsys.readouterr().out


@pytest.mark.parametrize("variant", [
    "same-pr", "other-pr", "old-base", "other-workflow", "pending-suite", "failed",
    "wrong-pr-without-duplicate", "pending-without-duplicate", "wrong-repository", "fork-without-association",
])
def test_only_a_newer_verified_suite_can_replace_a_cancelled_check(review, monkeypatch, variant):
    pull = {"number": 4, "base": {"repo": {"id": 100}},
            "head": {"sha": HEAD, "ref": "fix/demo", "repo": {"id": 100, "full_name": UPSTREAM}}}
    subject = {"number": 4, "base": {"ref": "main", "sha": BASE, "repo": {"id": 100}},
               "head": {"ref": "fix/demo", "sha": HEAD, "repo": {"id": 100}}}
    catalog = {"event": "pull_request", "head_sha": HEAD, "head_branch": "fix/demo", "workflow_id": 21,
               "path": ".github/workflows/checks.yml", "head_repository": {"full_name": UPSTREAM}}
    old = dict(catalog, check_suite_id=40, run_number=1, status="completed", conclusion="cancelled", pull_requests=[])
    new = dict(catalog, check_suite_id=50, run_number=2, status="completed", conclusion="success",
               pull_requests=[subject])
    common = {"head_sha": HEAD, "app": {"id": 10, "slug": "github-actions"}, "status": "completed",
              "name": "Release check"}
    cancelled = dict(common, check_suite={"id": 40}, conclusion="cancelled")
    passed = dict(common, check_suite={"id": 50}, conclusion="success")
    workflows = [old, new]
    if variant in {"other-pr", "wrong-pr-without-duplicate"}:
        subject["number"] = 5
    elif variant == "old-base":
        subject["base"]["sha"] = "d" * 40
    elif variant == "other-workflow":
        new["workflow_id"] = 22
    elif variant in {"pending-suite", "pending-without-duplicate"}:
        workflows.append(dict(new, check_suite_id=60, run_number=3, status="in_progress", conclusion=None))
    elif variant == "failed":
        cancelled["conclusion"] = "failure"
    elif variant == "wrong-repository":
        subject["base"]["repo"]["id"] = 200
    elif variant == "fork-without-association":
        pull["head"]["repo"]["full_name"] = "peer/Trellin"
        new["pull_requests"] = []
    checks = [passed] if variant.endswith("without-duplicate") or variant == "fork-without-association" else [cancelled, passed]
    rule = {"type": "required_status_checks", "parameters": {"required_status_checks": [
        {"context": "Release check", "integration_id": 10},
    ]}}
    replies = {
        f"repos/{UPSTREAM}/rules/branches/main": [rule],
        f"repos/{UPSTREAM}/commits/{HEAD}/check-runs?filter=latest&per_page=100": [{"check_runs": checks}],
        f"repos/{UPSTREAM}/actions/runs?event=pull_request&head_sha={HEAD}&per_page=100": [{"workflow_runs": workflows}],
    }
    monkeypatch.setattr(review, "api", lambda endpoint, *flags: replies[endpoint])

    if variant in {"same-pr", "fork-without-association"}:
        assert review.required_checks(UPSTREAM, HEAD, pull, BASE) == 1
    else:
        with pytest.raises(SystemExit, match="Release check"):
            review.required_checks(UPSTREAM, HEAD, pull, BASE)
