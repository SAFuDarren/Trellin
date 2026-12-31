"""Offline tests for workspace Skills library, instruction history, and runtime presence (#250)."""

from datetime import datetime, timedelta, timezone

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import workbench_agents, workbench_skills


class _FakeRegistry:
    def __init__(self, connections):
        self._connections = connections

    def list(self):
        return list(self._connections)


def _setup(tmp_path, monkeypatch, name="ws-alpha"):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    ws = tmp_path / name
    paths.initialize_workspace(ws)
    return ws, workbench_agents.AgentProfiles(ws), workbench_skills.SkillsLibrary(ws)


def test_agent_instruction_history_and_skills_binding(tmp_path, monkeypatch):
    _ws, agents, skills = _setup(tmp_path, monkeypatch)
    conn_id = "11111111-1111-4111-8111-111111111111"
    registry = _FakeRegistry(
        [{"id": conn_id, "name": "Local Codex", "provider": "codex", "status": "connected", "fingerprint": "abc"}]
    )

    saved_skill = skills.save(
        {
            "name": "Counterexample Check",
            "description": "Test small finite structures before proving.",
            "body": "# Counterexample Check\nAlways try n=1,2,3 first.",
            "source_type": "manual",
            "source_ref": "manual",
        }
    )["skill"]

    agent_id = "22222222-2222-4222-8222-222222222222"
    v1 = agents.save(
        {
            "id": agent_id,
            "revision": 0,
            "connection_id": conn_id,
            "name": "Prover",
            "description": "Formal proof assistant",
            "avatar": "spark",
            "instructions": "Version 1 instructions.",
            "starters": ["Check the goal"],
            "skills": [saved_skill["slug"]],
        },
        registry,
    )
    assert v1["revision"] == 1
    assert v1["skills"] == [saved_skill["slug"]]

    v2 = agents.save(
        {
            **v1,
            "instructions": "Version 2 instructions with explicit counterexample step.",
        },
        registry,
    )
    assert v2["revision"] == 2

    history = agents.instruction_history(agent_id)
    assert history["agent_id"] == agent_id
    assert [entry["revision"] for entry in history["versions"]] == [2, 1]
    assert history["versions"][0]["instructions"] == "Version 2 instructions with explicit counterexample step."
    assert history["versions"][1]["instructions"] == "Version 1 instructions."

    listed = skills.list(agents=agents.list())["skills"]
    assert len(listed) == 1
    assert listed[0]["used_by_agents"] == [{"id": agent_id, "name": "Prover"}]


def test_skill_folder_and_url_preview_safety_and_workspace_isolation(tmp_path, monkeypatch):
    _ws_a, _agents_a, skills_a = _setup(tmp_path, monkeypatch, "ws-a")
    ws_b = tmp_path / "ws-b"
    paths.initialize_workspace(ws_b)
    skills_b = workbench_skills.SkillsLibrary(ws_b)

    # Local folder Agent Skills SKILL.md preview must NOT save automatically
    skill_dir = tmp_path / "my-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: Lean Proof Triage\ndescription: Organize sub-lemmas before invoking tactic search.\n---\n\n"
        "# Lean Proof Triage\n1. Check hypotheses.\n2. Isolate sub-lemmas.\n",
        encoding="utf-8",
    )

    preview = skills_a.preview_import({"source_type": "folder", "source_ref": str(skill_dir)})["preview"]
    assert preview["name"] == "Lean Proof Triage"
    assert preview["slug"] == "lean-proof-triage"
    assert preview["source_type"] == "folder"
    assert len(preview["sha256"]) == 64
    assert skills_a.list()["skills"] == []

    # Save after explicit preview
    saved = skills_a.save(
        {
            "name": preview["name"],
            "slug": preview["slug"],
            "description": preview["description"],
            "body": preview["body"],
            "source_type": preview["source_type"],
            "source_ref": preview["source_ref"],
        }
    )["skill"]
    assert len(skills_a.list()["skills"]) == 1
    assert skills_b.list()["skills"] == []

    # Reject loopback / private URLs (SSRF guard)
    with pytest.raises(workbench_skills.SkillsLibraryError, match="team_skills.unsafe_source"):
        skills_a.preview_import({"source_type": "url", "source_ref": "http://127.0.0.1:8080/SKILL.md"})
    with pytest.raises(workbench_skills.SkillsLibraryError, match="team_skills.unsafe_source"):
        skills_a.preview_import({"source_type": "url", "source_ref": "https://127.0.0.1/SKILL.md"})

    # Public HTTPS preview via stubbed fetcher emits external review warning
    monkeypatch.setattr(workbench_skills, "_validate_public_https_url", lambda url: url)
    url_preview = skills_a.preview_import(
        {"source_type": "url", "source_ref": "https://example.org/skills/review/SKILL.md"},
        url_fetcher=lambda _url: "---\nname: Citation Audit\ndescription: Verify DOIs.\n---\nCheck every DOI.",
    )["preview"]
    assert url_preview["name"] == "Citation Audit"
    assert "external_url_review_required" in url_preview["warnings"]

    # Delete skill
    deleted = skills_a.delete({"id": saved["id"], "revision": saved["revision"]})
    assert deleted == {"deleted": True, "id": saved["id"]}
    assert skills_a.list()["skills"] == []


def test_runtime_presence_online_recently_lost_and_offline(tmp_path, monkeypatch):
    _ws, _agents, skills = _setup(tmp_path, monkeypatch, "ws-rt")
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    r1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    r2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    # Initially r1 is connected (online) and r2 is untested (offline)
    snap1 = skills.runtime_presence(
        _FakeRegistry(
            [
                {"id": r1, "name": "Codex Runtime", "provider": "codex", "status": "connected"},
                {"id": r2, "name": "Backup Model", "provider": "openai", "status": "untested"},
            ]
        ),
        now=t0,
    )
    by_id = {item["id"]: item for item in snap1["runtimes"]}
    assert by_id[r1]["state"] == "online"
    assert by_id[r1]["last_seen_at"] == "2026-12-30T10:00:00Z"
    assert by_id[r2]["state"] == "offline"
    assert by_id[r2]["last_seen_at"] is None

    # 2 hours later, r1 drops -> recently_lost with reason & last_seen_at preserved
    snap2 = skills.runtime_presence(
        _FakeRegistry(
            [
                {
                    "id": r1,
                    "name": "Codex Runtime",
                    "provider": "codex",
                    "status": "error",
                    "last_error": "Local CLI timed out",
                },
                {"id": r2, "name": "Backup Model", "provider": "openai", "status": "untested"},
            ]
        ),
        now=t0 + timedelta(hours=2),
    )
    by_id2 = {item["id"]: item for item in snap2["runtimes"]}
    assert by_id2[r1]["state"] == "recently_lost"
    assert by_id2[r1]["reason"] == "Local CLI timed out"
    assert by_id2[r1]["last_seen_at"] == "2026-12-30T10:00:00Z"

    # 30 hours later, r1 transitions to offline
    snap3 = skills.runtime_presence(
        _FakeRegistry(
            [{"id": r1, "name": "Codex Runtime", "provider": "codex", "status": "error", "last_error": "Still down"}]
        ),
        now=t0 + timedelta(hours=30),
    )
    by_id3 = {item["id"]: item for item in snap3["runtimes"]}
    assert by_id3[r1]["state"] == "offline"
    assert by_id3[r1]["last_seen_at"] == "2026-12-30T10:00:00Z"
