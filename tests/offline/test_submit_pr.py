# SPDX-License-Identifier: Apache-2.0
"""Preflight catches stale work and safely reads back a submitted PR."""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.offline
UPSTREAM = "owner/Trellin"
SOURCE = "peer/Trellin"
BRANCH = "fix/example"
BASE = "a" * 40
HEAD = "b" * 40


@pytest.fixture
def submission(monkeypatch, tmp_path):
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location("submit_pr", scripts / "submit_pr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    body = tmp_path / "PR body.md"
    body.write_text("Closes #267\n", encoding="utf-8")
    pull = {"number": 4, "base": {"sha": BASE}, "head": {"sha": HEAD, "ref": BRANCH, "repo": {"full_name": SOURCE}}}
    calls, submitted_bodies = [], []
    records = {
        f"repos/{UPSTREAM}/git/ref/heads/main": {"object": {"sha": BASE}},
        f"repos/{SOURCE}/git/ref/heads/{BRANCH}": {"object": {"sha": HEAD}},
        "user": {"login": "peer"},
    }

    def fake_api(path, *args):
        calls.append((path, *args))
        if path == f"repos/{UPSTREAM}/pulls":
            if "POST" in args:
                submitted_bodies.append(Path(args[-1].split("@", 1)[1]).read_text(encoding="utf-8"))
                return pull
            return [[]]
        return records[path]

    monkeypatch.setattr(module, "api", fake_api)
    monkeypatch.setattr(module, "git", lambda *args: None)
    monkeypatch.setattr(module, "check_version", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "check_pull_request", lambda *args: 0)
    return module, body, pull, records, calls, submitted_bodies


def submit(submission, **kwargs):
    module, body, *_ = submission
    return module.submit(UPSTREAM, SOURCE, BRANCH, HEAD, "fix: validate submission", body, None, **kwargs)


@pytest.mark.parametrize("partial", [False, True], ids=["complete", "partial"])
def test_repository_template_submits_one_task(submission, partial):
    _, body, pull, _, _, submitted_bodies = submission
    template = Path(__file__).resolve().parents[2] / ".github" / "pull_request_template.md"
    draft = template.read_text(encoding="utf-8").replace("#N", "#267", 1)
    reason = None
    if partial:
        draft = draft.replace("Closes #267", "Refs #267", 1)
        reason = "The standalone read unblocks a coordinated client rollout."
    body.write_text(draft, encoding="utf-8")

    assert submit(submission, partial_reason=reason) == pull
    (published,) = submitted_bodies
    assert published.splitlines()[0] == ("Refs #267" if partial else "Closes #267")
    assert "## Acceptance evidence\n" in published
    interface = published.partition("## Interface\n")[2].partition("\n## ")[0]
    # Keep the review prompts in both submission paths without fixing their wording.
    for topic in (
        "Researcher task", "Visual hierarchy", "Interaction and recovery", "Performance", "Authorization and retries",
    ):
        assert f"- **{topic}.** " in interface
    assert ("## Partial delivery" in published) is partial


def test_create_after_exact_preflight(submission, monkeypatch):
    module, body, pull, _, calls, submitted_bodies = submission
    versions = []
    monkeypatch.setattr(module, "check_version", lambda *args, **kwargs: versions.append((args, kwargs)))

    assert submit(submission) == pull
    assert versions == [((BASE, HEAD, None), {"mode": "pr", "issue": 267})]
    assert calls[-1][:-1] == (f"repos/{UPSTREAM}/pulls", "--method", "POST", "-f", f"head=peer:{BRANCH}",
                              "-f", "base=main", "-f", "title=fix: validate submission", "-F")
    assert calls[-1][-1].startswith("body=@") and calls[-1][-1] != f"body=@{body}"
    assert submitted_bodies == ["Closes #267\n"]


def test_a_stale_base_rejects_before_create(submission, monkeypatch):
    module, _, _, records, calls, _ = submission

    def advance(*args, **kwargs):
        records[f"repos/{UPSTREAM}/git/ref/heads/main"]["object"]["sha"] = "c" * 40

    monkeypatch.setattr(module, "check_version", advance)
    with pytest.raises(SystemExit, match="moved during preflight"):
        submit(submission)
    assert not any("POST" in call for call in calls)


def test_existing_exact_pr_is_returned_without_creating_again(submission, monkeypatch):
    module, body, pull, _, calls, _ = submission
    body.write_text("Refs #267\n", encoding="utf-8")
    monkeypatch.setattr(module, "existing_pull", lambda *args: pull)
    assert submit(submission) == pull
    assert not any("POST" in call for call in calls)

    pull["head"]["sha"] = "c" * 40
    with pytest.raises(SystemExit, match="different source revision"):
        submit(submission)


def test_uncertain_create_reads_back_once(submission, monkeypatch):
    module, _, pull, _, calls, _ = submission
    api = module.api

    def lost_response(path, *args):
        if "POST" in args:
            calls.append((path, *args))
            raise SystemExit("lost response")
        if path == f"repos/{UPSTREAM}/pulls" and any("POST" in call for call in calls):
            return [[pull]]
        return api(path, *args)

    monkeypatch.setattr(module, "api", lost_response)
    assert submit(submission) == pull
    assert sum("POST" in call for call in calls) == 1


def test_response_from_a_changed_base_reports_the_existing_pr(submission):
    _, _, pull, _, calls, _ = submission
    pull["base"]["sha"] = "c" * 40
    with pytest.raises(SystemExit, match="PR #4 was opened against a newer main"):
        submit(submission)
    assert sum("POST" in call for call in calls) == 1


def test_existing_pr_with_a_stale_base_still_requires_rebase(submission, monkeypatch):
    module, _, pull, _, calls, _ = submission
    pull["base"]["sha"] = "c" * 40
    monkeypatch.setattr(module, "existing_pull", lambda *args: pull)
    with pytest.raises(SystemExit, match="Update the existing PR"):
        submit(submission)
    assert not any("POST" in call for call in calls)


def test_private_text_is_refused_before_mutation(submission, monkeypatch, tmp_path):
    _, body, _, _, calls, _ = submission
    terms = tmp_path / "private terms.txt"
    terms.write_text("sample unreleased fixture phrase\n", encoding="utf-8")
    monkeypatch.setenv("RM_PRIVATE_TERMS_FILE", str(terms))
    body.write_text("Closes #267\n\nInspect sample unreleased fixture phrase\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="Remove local or private details"):
        submit(submission)
    assert not any("POST" in call for call in calls)


def test_create_sends_the_same_body_that_was_checked(submission, monkeypatch):
    module, body, pull, _, _, submitted_bodies = submission

    def check_claim(upstream, candidate):
        assert candidate["body"] == "Closes #267\n"
        body.write_text("This file changed while checking the claim.\n", encoding="utf-8")
        return 0

    monkeypatch.setattr(module, "check_pull_request", check_claim)
    assert submit(submission) == pull

    assert submitted_bodies == ["Closes #267\n"]


def test_partial_delivery_requires_an_explicit_reason_before_pr_creation(submission):
    _, body, _, _, calls, _ = submission
    body.write_text("Refs #267\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="Finish the issue before opening its PR"):
        submit(submission)

    assert not any("POST" in call for call in calls)


def test_partial_delivery_reason_is_checked_and_recorded_in_the_same_body(submission, monkeypatch):
    module, body, pull, _, _, submitted_bodies = submission
    body.write_text("Refs #267\n", encoding="utf-8")
    expected = "Refs #267\n\n## Partial delivery\n\nThe standalone read unblocks a coordinated client rollout.\n"
    reviewed_bodies = []

    def check_claim(upstream, candidate):
        reviewed_bodies.append(candidate["body"])
        return 0

    monkeypatch.setattr(module, "check_pull_request", check_claim)
    assert submit(submission, partial_reason="The standalone read unblocks a coordinated client rollout.") == pull
    assert reviewed_bodies == submitted_bodies == [expected]


def test_partial_delivery_cannot_also_close_an_issue(submission):
    _, body, _, _, calls, _ = submission
    body.write_text("Refs #267\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="Use only a Refs link"):
        submit(submission, partial_reason="Closes #267")

    assert not any("POST" in call for call in calls)


def test_submit_requires_a_task_declaration_before_the_description(submission):
    _, body, _, _, calls, _ = submission
    body.write_text("This could eventually close #267.\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="Start the PR body with a single task link"):
        submit(submission)

    assert not any("POST" in call for call in calls)
