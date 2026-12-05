"""The accepted Squad patch remains exportable when the live source check expires."""

import subprocess
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import desktop_references, desktop_source, workbench_squad_runs as runs
from research_multiplier.workflows.agent_work_git import isolated_git_environment


pytestmark = pytest.mark.offline


def _accepted_run(artifacts, workspace_id, source_file):
    run_id, offer_id, user_id = (str(uuid4()) for _ in range(3))
    pin = {key: source_file[key] for key in ("reference_id", "sha256")}
    pins = [{**pin, "source_id": workspace_id}]
    snapshot = {**runs._snapshot_binding(run_id, offer_id, workspace_id, user_id, patch=True),
                "source_revision": str(uuid4()), "source_files": [source_file]}
    artifacts.put(snapshot)
    run = {"id": run_id, "offer_id": offer_id, "workspace_id": workspace_id, "user_id": user_id,
           "state": "completed", "stage": "report", "outcome": "passed", "steps": [],
           "plan": {"output": "patch", "offer": {"inputs": pins},
                    "source_snapshot": runs._snapshot_metadata(snapshot, pins)}}
    patch = runs.build_source_patch([source_file], {
        "summary": "Revise the synthetic note",
        "changes": [{"reference_id": pin["reference_id"], "content": "Reviewed π\n"}],
    })
    tasks = {}
    predecessor = {"predecessor_id": None, "predecessor_sha256": None}
    review, _ = runs._delivery("review", {"summary": "Reviewed", "body": "Checked the patch.", "decision": "accept"})
    for stage, delivery in (("execute", patch), ("review", review)):
        task_id = str(uuid4())
        context = artifacts.put({"stage": stage})
        attempt = {"workspace_id": workspace_id, "task_id": task_id, "generation": 1, "context": context}
        receipt = runs.publish_delivery(artifacts, attempt, artifacts.put(delivery))["sha256"]
        tasks[task_id] = {"id": task_id, "workspace_id": workspace_id, "user_id": user_id, "generation": 1,
                          "state": "delivered", "spec": {"context_sha256": context["sha256"], **predecessor},
                          "attempt": {"result_sha256": receipt}}
        run["steps"].append({"stage": stage, "task_id": task_id, "generation": 1, "result_sha256": receipt,
                             "verdict": delivery.get("decision"), **predecessor})
        predecessor = {"predecessor_id": task_id, "predecessor_sha256": receipt}

    def query(role, sql, *args):
        assert role == "human"
        if "to_regprocedure" in sql:
            return [{"ok": True}]
        identifier, = args
        if "rm.read_squad_run" in sql:
            return [{"result": run if str(identifier) == run_id else None}]
        assert "rm.read_agent_work" in sql
        return [{"result": tasks.get(str(identifier))}]

    return SimpleNamespace(query=query, workspace_id=UUID(workspace_id)), run, patch


@pytest.mark.parametrize("git_folder", [False, True], ids=["plain-folder", "git-folder"])
def test_editor_save_after_ready_preserves_the_file_and_exact_review(tmp_path, git_folder):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    root = tmp_path.resolve() / "source"
    root.mkdir()
    if git_folder:
        subprocess.run(["git", "init", "--quiet"], cwd=root, env=isolated_git_environment(), check=True, timeout=10)
    note = root / "note.txt"
    note.write_bytes(b"Original\n")
    entries = set(root.iterdir())
    binding = {"source_root": root, "source_identity": desktop_source.source_identity(root)}
    ref = desktop_references.track_reference(workspace, binding, note.name)
    source_file = {"reference_id": ref["id"], "reference_revision": ref["revision"], "path": ref["path"],
                   "sha256": ref["sha256"], "text": note.read_text(encoding="utf-8")}

    def check_source(revision, files):
        return desktop_references.check_pinned_locators(workspace, binding, files)

    engine = runs.SquadRuns(None, None, None, check_source=check_source)
    with paths.use_workspace(workspace, strict=True):
        store, run, patch = _accepted_run(runs.work._artifacts(), str(paths.workspace_id(workspace)), source_file)
        run_id = UUID(run["id"])
        ready = engine.read_reviewed_patch(store, run_id)
        assert ready["source_status"] == "ready" and ready["source_conflicts"] == []
        external = root / "editor-save"
        external.write_bytes(b"External revision\n")
        external.replace(note)
        assert runs.reviewed_patch_bytes(store, run_id) == patch["body"].encode("utf-8")
        assert engine.read_reviewed_patch(store, run_id) == {
            **ready, "source_status": "changed",
            "source_conflicts": [{"reason": "file_changed", "reference_id": ref["id"]}],
        }
        assert ready["patch"] == patch
        assert [ready[key] for key in ("delivery_receipt_sha256", "review_receipt_sha256")] == [
            step["result_sha256"] for step in run["steps"]
        ]
        assert note.read_bytes() == b"External revision\n"
        assert set(root.iterdir()) == entries

        moved = root.with_name("relocated")
        root.rename(moved)
        root.mkdir()
        note.write_bytes(b"Original\n")
        rebound = engine.read_reviewed_patch(store, run_id)
        assert rebound == {**ready, "source_status": "unavailable",
                           "source_conflicts": [{"reason": "source_identity_changed"}]}
        assert runs.reviewed_patch_bytes(store, run_id) == ready["patch"]["body"].encode("utf-8")
        assert set(root.iterdir()) == {note}
        assert note.read_bytes() == b"Original\n" and (moved / note.name).read_bytes() == b"External revision\n"
