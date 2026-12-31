"""Offline tests for per-researcher working preferences across conversations (#115)."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_conversations, workbench_preferences
from research_multiplier.workflows.workbench_preferences import PreferenceError, WorkingPreferences


pytestmark = pytest.mark.offline


def _make_workspace(tmp_path: Path, name: str) -> tuple[Path, str]:
    workspace = paths.initialize_workspace(tmp_path / name)
    return workspace, str(paths.workspace_id(workspace))


def test_global_and_project_scope_isolation_and_corrections(tmp_path: Path) -> None:
    ws_a, ws_a_id = _make_workspace(tmp_path, "project-alpha")
    ws_b, _ws_b_id = _make_workspace(tmp_path, "project-beta")
    settings_file = tmp_path / "working-preferences.sqlite3"

    prefs_a = WorkingPreferences(ws_a, settings_file=settings_file)
    prefs_b = WorkingPreferences(ws_b, settings_file=settings_file)

    global_saved = prefs_a.save(
        {
            "scope": "global",
            "category": "evidence",
            "title": "Cite exact lemma receipts",
            "instruction": "Always distinguish verified Lean receipts from conjectures.",
        }
    )["preference"]
    project_saved = prefs_a.save(
        {
            "scope": "project",
            "category": "questioning",
            "title": "Check boundary cases for spectral gap",
            "instruction": "Always test n = 1 and degenerate weights before generalizing.",
        }
    )["preference"]

    assert global_saved["kind"] == "explicit"
    assert global_saved["scope"] == "global"
    assert global_saved["workspace_id"] is None
    assert project_saved["scope"] == "project"
    assert project_saved["workspace_id"] == ws_a_id

    # Project A sees both project-scoped and global preferences (project first).
    ctx_a = prefs_a.for_context()
    assert [item["id"] for item in ctx_a] == [project_saved["id"], global_saved["id"]]

    # Project B sees ONLY the global preference and NEVER inherits Project A's preference,
    # even if Project A's preference ID is explicitly requested.
    listed_b = prefs_b.list()["preferences"]
    assert [item["id"] for item in listed_b] == [global_saved["id"]]
    assert [item["id"] for item in prefs_b.for_context([project_saved["id"], global_saved["id"]])] == [
        global_saved["id"]
    ]

    # Project B cannot edit, toggle, or delete Project A's project-scoped preference.
    with pytest.raises(PreferenceError, match="working_preferences.not_found"):
        prefs_b.set_enabled({"id": project_saved["id"], "enabled": False})
    with pytest.raises(PreferenceError, match="working_preferences.not_found"):
        prefs_b.delete({"id": project_saved["id"]})

    # Correcting the preference increments revision and takes effect immediately.
    corrected = prefs_a.save(
        {
            "id": project_saved["id"],
            "revision": project_saved["revision"],
            "scope": "project",
            "category": "questioning",
            "title": "Check boundary cases first",
            "instruction": "Check n = 0 and n = 1 before stating the general bound.",
        }
    )["preference"]
    assert corrected["revision"] == 2
    assert prefs_a.for_context()[0]["instruction"] == "Check n = 0 and n = 1 before stating the general bound."

    # Stale revision is rejected.
    with pytest.raises(PreferenceError, match="working_preferences.conflict"):
        prefs_a.save(
            {
                "id": project_saved["id"],
                "revision": 1,
                "scope": "project",
                "title": "Stale edit",
                "instruction": "Should fail.",
            }
        )

    # Disabling removes it from active context while keeping it reviewable.
    prefs_a.set_enabled({"id": project_saved["id"], "enabled": False})
    assert [item["id"] for item in prefs_a.for_context()] == [global_saved["id"]]
    assert len(prefs_a.list(include_disabled=True)["preferences"]) == 2


def test_opt_in_learning_inferred_patterns_and_promotion(tmp_path: Path) -> None:
    ws, _ = _make_workspace(tmp_path, "project-learn")
    settings_file = tmp_path / "working-preferences.sqlite3"
    prefs = WorkingPreferences(ws, settings_file=settings_file)
    thread_id = str(uuid4())

    learned = prefs.learn_from_turns(
        [
            "Please always separate unverified heuristics from checked proofs.",
            "Please always separate unverified heuristics from checked proofs.",
        ],
        thread_id=thread_id,
        thread_title="Spectral bound walkthrough",
    )
    assert len(learned) == 1
    inferred = learned[0]
    assert inferred["kind"] == "inferred"
    assert inferred["source_type"] == "conversation"
    assert inferred["source_thread_id"] == thread_id
    assert inferred["source_thread_title"] == "Spectral bound walkthrough"
    assert "separate unverified heuristics" in inferred["source_excerpt"]

    # Promoting to explicit preserves provenance.
    promoted = prefs.save(
        {
            "id": inferred["id"],
            "revision": inferred["revision"],
            "scope": "global",
            "title": inferred["title"],
            "instruction": inferred["instruction"],
            "promote": True,
        }
    )["preference"]
    assert promoted["kind"] == "explicit"
    assert promoted["scope"] == "global"
    assert promoted["source_thread_id"] == thread_id

    # Disabling learning prevents new inferred entries from conversations.
    prefs.set_learning_enabled({"learning_enabled": False})
    assert prefs.learning_enabled() is False
    assert (
        prefs.learn_from_turns(
            ["Always present counterexamples before proofs."],
            thread_id=str(uuid4()),
            thread_title="Counterexample chat",
        )
        == []
    )


def test_conversation_payload_includes_selected_preferences_and_precedence(tmp_path: Path) -> None:
    ws, ws_id = _make_workspace(tmp_path, "project-chat")
    settings_file = tmp_path / "working-preferences.sqlite3"
    prefs = WorkingPreferences(ws, settings_file=settings_file)

    first = prefs.save(
        {
            "scope": "project",
            "category": "communication",
            "title": "Conclusion first",
            "instruction": "Lead with the direct conclusion before derivations.",
        }
    )["preference"]
    second = prefs.save(
        {
            "scope": "global",
            "category": "evidence",
            "title": "List assumptions explicitly",
            "instruction": "Always enumerate every unproved assumption.",
        }
    )["preference"]

    class _FakeStore:
        workspace_id = ws_id

        def query(self, _role, _sql, *_args):
            return []

    current = {"id": uuid4(), "claim_id": None, "statement_id": None, "node_id": None}

    # Conversation 1: all enabled preferences applied with explicit precedence note.
    all_ctx = prefs.for_context()
    payload_all = workbench_conversations._payload(
        _FakeStore(), current, "Explain the lemma", False, applied_preferences=all_ctx
    )
    assert [item["id"] for item in payload_all["user"]["working_preferences"]] == [first["id"], second["id"]]
    assert (
        "new instruction for the current task takes precedence" in payload_all["user"]["preference_precedence"].lower()
    )

    # Conversation 2: researcher selects only the second preference for context.
    selected_ctx = prefs.for_context([second["id"]])
    payload_sel = workbench_conversations._payload(
        _FakeStore(), current, "Use this one", False, applied_preferences=selected_ctx
    )
    assert [item["id"] for item in payload_sel["user"]["working_preferences"]] == [second["id"]]

    # Without preferences, payload has no extra keys (preserves legacy fingerprint).
    payload_plain = workbench_conversations._payload(_FakeStore(), current, "Plain", False)
    assert "working_preferences" not in payload_plain["user"]
    assert "preference_precedence" not in payload_plain["user"]

    # _messages surfaces applied_preferences on assistant replies when present.
    class _FakeReplyStore:
        def query(self, _role, _sql, *_args):
            return [
                {
                    "id": uuid4(),
                    "text": "Explain the lemma",
                    "connection": {"provider": "codex-cli", "model": "gpt-5"},
                    "accepted_at": "2026-08-10T10:00:00Z",
                    "finished_at": "2026-08-10T10:00:05Z",
                    "deadline": "2026-08-10T10:02:00Z",
                    "reply": "Conclusion: holds for all n >= 2.",
                    "model": {
                        "provider": "codex-cli",
                        "id": "gpt-5",
                        "parameters": {"model_id_reported": True, "requested_model": "gpt-5"},
                    },
                    "error_code": None,
                    "payload": payload_all,
                }
            ]

    messages, error = workbench_conversations._messages(_FakeReplyStore(), current["id"])
    assert error is None
    assert len(messages) == 2
    assert [item["title"] for item in messages[1]["applied_preferences"]] == [
        "Conclusion first",
        "List assumptions explicitly",
    ]
    assert json.loads(json.dumps(messages[1]["applied_preferences"]))[0]["scope"] == "project"
