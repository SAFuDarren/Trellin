from threading import Event
from types import SimpleNamespace

import pytest

from research_multiplier.workflows import desktop_source_watch, workbench_research_issues


pytestmark = pytest.mark.offline


def _references(count):
    return [
        {"id": str(index), "revision": "current", "path": f"note-{index}.md", "sha256": "a" * 64}
        for index in range(count)
    ]


def test_observer_batches_observations_and_drops_previous_binding(monkeypatch):
    batches = []
    state = {"status": "available"}

    def check(root, references, *, expected_identity, cache):
        batches.append(len(references))
        assert len(references) <= desktop_source_watch.MAX_FILE_CHECKS
        if state["status"] != "available":
            return {"status": state["status"], "files": []}
        return {"status": "available", "files": [
            {"path": ref["path"], "status": "unchanged", "sha256": ref["sha256"]} for ref in references
        ]}

    monkeypatch.setattr(desktop_source_watch, "check_references", check)
    observer = desktop_source_watch.SourceObserver(None, "linked")
    records = _references(17)
    binding = {"source_root": object(), "source_identity": object()}
    observer._sample("original", binding, records)
    assert observer.snapshot() == {
        "source_id": "linked", "revision": "original", "status": "checking", "files": [], "generation": 1,
    }
    observer._sample("original", binding, records)
    initial = observer.snapshot()
    assert initial["status"] == "available"
    assert len(initial["files"]) == len(records)
    assert set(initial["files"][0]) == {"reference_id", "recorded_sha256", "status", "sha256"}
    observer._sample("original", binding, records)
    assert observer.snapshot() == initial
    observer._sample("replacement", binding, records)
    assert observer.snapshot()["files"] == []
    assert observer.snapshot()["revision"] == "replacement"
    state["status"] = "identity_changed"
    observer._sample("replacement", binding, records)
    assert observer.snapshot()["status"] == "identity_changed"
    assert observer.snapshot()["files"] == []
    assert batches == [16, 1, 16, 16, 1]


def test_stopping_observer_prevents_late_publication():
    entered, resume, completed = Event(), Event(), Event()

    class BlockedLibrary:
        def observe_source_references(self, _project, sample):
            entered.set()
            try:
                assert resume.wait(2)
                sample("late", {}, [])
            finally:
                completed.set()

    observer = desktop_source_watch.SourceObserver(BlockedLibrary(), "linked", interval=0.01)
    try:
        with observer:
            assert entered.wait(2)
    finally:
        resume.set()
    assert completed.wait(2)
    assert observer.snapshot() == {
        "source_id": "linked", "revision": None, "status": "checking", "files": [], "generation": 0,
    }


def test_work_inputs_projects_only_matching_catalog_without_reading_file_content(monkeypatch):
    state = {
        "revision": "binding",
        "binding": {"source_root": object(), "source_identity": object()},
        "records": _references(2),
        "status": "available",
    }

    def observe(_project, consume):
        consume(state["revision"], state["binding"], state["records"])

    def sample(_root, requests, **_options):
        return {"status": "available", "files": [
            {"path": requests[0]["path"], "status": "changed", "sha256": "b" * 64},
            {"path": requests[1]["path"], "status": "missing"},
        ]}

    monkeypatch.setattr(desktop_source_watch, "check_references", sample)
    monkeypatch.setattr(desktop_source_watch, "source_status", lambda *_: state["status"])
    observer = desktop_source_watch.SourceObserver(SimpleNamespace(observe_source_references=observe), "linked")
    unavailable = {"source_id": "linked", "revision": None, "status": "unavailable", "files": []}
    assert observer.work_inputs() == unavailable
    observe("linked", observer._sample)

    def unexpected_check(*_args, **_kwargs):
        pytest.fail("Listing tracked choices must not open or rehash source files.")

    monkeypatch.setattr(desktop_source_watch, "check_references", unexpected_check)
    assert observer.work_inputs() == {
        "source_id": "linked", "revision": "binding", "status": "available", "files": [
            {"reference_id": "0", "path": "note-0.md", "status": "changed", "sha256": "b" * 64},
            {"reference_id": "1", "path": "note-1.md", "status": "missing", "sha256": None},
        ],
    }
    assert observer.current_snapshot() == observer.snapshot()
    assert all("path" not in row for row in observer.snapshot()["files"])

    state["revision"] = "rebound"
    assert observer.work_inputs() == unavailable
    state["revision"] = "binding"
    state["records"] = [{**state["records"][0], "path": "renamed.md", "revision": "repaired"}, state["records"][1]]
    assert observer.work_inputs() == unavailable
    state["records"] = _references(2)
    state["status"] = "identity_changed"
    assert observer.work_inputs() == unavailable


def test_work_inputs_requires_local_researcher_and_the_observer_for_this_workspace():
    def never_read():
        pytest.fail("The observer must not run before author and workspace checks.")

    store = SimpleNamespace(workspace_id="linked", local_user=lambda: None)
    with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match="identity_required"):
        workbench_research_issues.read_work_inputs(store, SimpleNamespace(work_inputs=never_read))

    store.local_user = lambda: {"id": "researcher"}
    assert workbench_research_issues.read_work_inputs(store, None) == {
        "source_id": None, "revision": None, "status": "inactive", "files": [],
    }
    mismatched = SimpleNamespace(project_id="different", work_inputs=never_read)
    with pytest.raises(workbench_research_issues.ResearchIssuePreviewError, match="input_unavailable"):
        workbench_research_issues.read_work_inputs(store, mismatched)
