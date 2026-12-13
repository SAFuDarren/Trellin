# SPDX-License-Identifier: Apache-2.0

import json
import os
from uuid import uuid4

import pytest

from research_multiplier.storage import paths, project_archive
from research_multiplier.workflows import research_handoff


pytestmark = pytest.mark.offline


def test_export_preserves_exact_scope_and_treats_user_text_as_literal(tmp_path, monkeypatch):
    workspace = paths.initialize_workspace(tmp_path / "project")
    target = workspace / "exports" / "handoff"
    digest = "a" * 64
    hostile_text = "Hypothesis.&\n```\n</pre><script>launch()</script>"
    document = {"scope": "claims", "workspace_id": str(paths.workspace_id(workspace)), "claims": [{
        "graph": {"claim": {"title": "A local proof", "statement": "Example statement", "status": "proved"},
                  "nodes": [], "edges": [], "blockers": []},
        "reference": {"claim_id": str(uuid4())},
        "scope": {"hypotheses": [{"label": "h", "statement": hostile_text,
                                    "formal": {"lean": {"proposition": "Nat.zero = 0"}}}], "basis_reviewed": True,
                  "conclusion": "Distinct exact conclusion", "formal_target": {"lean": "True → True"},
                  "lean_proposition": None},
        "evidence": [], "notes": {"guidance": [{"text": hostile_text}], "understanding": []},
        "decisions": [], "decision_limit_reached": False, "next": {"message": "Read the recorded result."},
        "sources": [{"title": "Source", "url": "https://arxiv.org/abs/2401.01234v1"}],
    }]}
    monkeypatch.setattr(research_handoff, "capture", lambda *_args, **_kw: {"snapshot_sha256": digest, "snapshot": document})
    with paths.use_workspace(workspace, strict=True):
        with pytest.raises(ValueError, match="Preview again"):
            research_handoff.handoff(None, claims=None, out=target, confirm="stale")
        assert not target.exists()
        alias = target.with_name("unrelated-link")
        alias.symlink_to(target, target_is_directory=True)
        with pytest.raises(ValueError, match="symbolic link"):
            research_handoff.handoff(None, claims=None, out=alias, confirm=digest)
        assert alias.is_symlink() and not target.exists()
        result = research_handoff.handoff(None, claims=None, out=target, confirm=digest)
        with pytest.raises(FileExistsError):
            research_handoff.handoff(None, claims=None, out=target, confirm=digest)

    assert result["files"] == ["handoff.html", "handoff.md"]
    html, markdown = [(target / name).read_text() for name in result["files"]]
    for rendered in (html, markdown):
        assert digest in rendered and result["captured_at"] in rendered
        assert "True → True" in rendered and "Distinct exact conclusion" in rendered
        assert "Read the recorded result." in rendered and "https://arxiv.org/abs/2401.01234v1" in rendered
    assert "<script>launch()" not in html and "&lt;script&gt;launch()" in html
    assert "@media print" in html and "default-src 'none'" in html
    assert "**Exact formal statement**" in markdown
    assert "**h**" in markdown and "Nat.zero = 0" in markdown
    assert html.index("Example statement") < html.index("Snapshot SHA-256")
    assert "````text\n" + hostile_text + "\n````" in markdown


def test_latest_backup_skips_corrupt_and_foreign_archives(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "project")
    database_id = uuid4()
    paths.bind_database(workspace, database_id)
    files = {"database.dump": b"test-only dump", f"project/{paths.WORKSPACE_FILE}": b'{"format_version":1}',
             f"project/{paths.WORKSPACE_ID_FILE}": str(paths.workspace_id(workspace)).encode(),
             f"project/{paths.DATABASE_FILE}": str(database_id).encode()}

    def archive(name, timestamp, *, foreign=False, corrupt=False):
        root = workspace / "backups" / name
        (root / "project").mkdir(parents=True)
        for relative, content in files.items():
            (root / relative).write_bytes(content)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"format_version": 1, "database_id": str(uuid4() if foreign else database_id),
                                        "workspace_id": str(paths.workspace_id(workspace)), "schema_revision": "0077",
                                        "files": {name: project_archive._fingerprint(root / name) for name in files}}))
        os.utime(manifest, (timestamp, timestamp))
        if corrupt:
            (root / "database.dump").write_bytes(b"changed")
        return root

    expected = archive("older-verified", 1)
    archive("newer-corrupt", 2, corrupt=True)
    archive("foreign", 3, foreign=True)
    with paths.use_workspace(workspace, strict=True):
        latest = project_archive.latest()
    assert latest["archive"]["directory"] == str(expected)
    assert latest["unusable_archives"] == 1


def _milestone_snapshot(workspace, *, needs_recheck=False, source_status="confirmed",
                        basis_reviewed=False, review_status="current"):
    evidence_id = str(uuid4())
    claim_id = str(uuid4())
    scope = {
        "frozen": True,
        "basis_reviewed": basis_reviewed,
        "hypotheses": [{"label": "H1", "statement": "n > 0", "formal": {"lean": {"proposition": "0 < n"}}}],
        "conclusion": "n + 0 = n",
        "formal_target": {"lean": "∀ n : Nat, 0 < n → n + 0 = n"},
        "lean_proposition": "∀ n : Nat, 0 < n → n + 0 = n",
    }
    evidence = [{
        "id": evidence_id,
        "kind": "lean",
        "status": "needs_recheck" if needs_recheck else "verified",
        "needs_recheck": needs_recheck,
        "verdict": "verified",
        "diff_status": "exact",
        "verifier": "lean",
        "adopted": True,
    }]
    sources = [{
        "id": str(uuid4()),
        "title": "Prior Literature Benchmark",
        "status": source_status,
        "url": "https://arxiv.org/abs/2401.01234v1",
    }]
    reviews = [{
        "id": str(uuid4()),
        "assessment": "distinct",
        "status": review_status,
        "search_scope": "Formalpedia and arXiv math.LO (2026-12)",
        "actor_ref": "researcher-1",
        "recorded_at": "2026-12-13T00:00:00Z",
    }]
    decisions = [{"kind": "confirm_scope", "question": "Confirm whether n > 0 narrows the source statement."}]
    assurance = research_handoff._assurance(scope, evidence, sources, reviews, decisions)
    routes = [
        {
            "kind": "reduction",
            "id": "route-1",
            "status": "awaiting_obligations",
            "reason": None,
            "obligations": [
                {"proposition": "lemma_base", "verified": True, "status": "verified"},
                {"proposition": "lemma_step", "verified": False, "status": "open"},
            ],
        },
        {
            "kind": "route",
            "id": "route-2",
            "title": "Shortcut route",
            "status": "refuted",
            "reason": "Counterexample at n = 0 falsifies the intermediate bound.",
        },
    ]
    return {
        "format_version": 1,
        "workspace_id": str(paths.workspace_id(workspace)),
        "scope": "claims",
        "claims": [{
            "graph": {
                "claim": {"title": "Positive sum identity", "statement": "Sum law for positive n", "status": "open"},
                "nodes": [], "edges": [], "blockers": [],
            },
            "reference": {"claim_id": claim_id},
            "scope": scope,
            "assurance": assurance,
            "routes": routes,
            "evidence": evidence,
            "literature_reviews": reviews,
            "decisions": decisions,
            "decision_limit_reached": False,
            "next": {"message": "Resolve lemma_step and confirm source scope."},
            "sources": sources,
            "notes": {"guidance": [], "understanding": []},
        }],
    }


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_milestone_handoff_separates_proof_fidelity_novelty_and_routes_bilingually(tmp_path, monkeypatch, language):
    workspace = paths.initialize_workspace(tmp_path / f"handoff-{language}")
    doc = _milestone_snapshot(workspace)
    assurance = doc["claims"][0]["assurance"]
    # Passing Lean check never promotes source fidelity or universal novelty.
    assert assurance["machine_verification"]["status"] == "verified"
    assert assurance["source_fidelity"]["status"] == "pending"
    assert assurance["novelty"]["status"] == "no_match_in_search_scope"
    assert assurance["novelty"]["search_scope"] == "Formalpedia and arXiv math.LO (2026-12)"

    digest = "c" * 64
    monkeypatch.setattr(
        research_handoff, "capture",
        lambda *_args, **_kw: {"snapshot_sha256": digest, "snapshot": doc},
    )
    target = workspace / "exports" / f"milestone-{language}"
    with paths.use_workspace(workspace, strict=True):
        exported = research_handoff.handoff(None, claims=None, language=language, out=target, confirm=digest)

    html = (target / "handoff.html").read_text(encoding="utf-8")
    md = (target / "handoff.md").read_text(encoding="utf-8")
    for rendered in (html, md):
        assert digest in rendered
        assert "no_match_in_search_scope" in rendered
        assert "Counterexample at n = 0" in rendered
        assert "lemma_step" in rendered
        assert "Resolve lemma_step and confirm source scope." in rendered
        if language == "zh-CN":
            assert "机器核验、来源忠实度与新颖性" in rendered
            assert "证明路线与开放义务" in rendered
        else:
            assert "Verification, source fidelity and novelty" in rendered
            assert "Proof routes and open obligations" in rendered
    assert exported["snapshot_sha256"] == digest


def test_withdrawing_source_or_evidence_marks_new_handoff_recheck_without_overwriting_prior(tmp_path, monkeypatch):
    workspace = paths.initialize_workspace(tmp_path / "handoff-withdraw")
    snap_v1 = _milestone_snapshot(workspace, needs_recheck=False, source_status="confirmed", basis_reviewed=True)
    snap_v2 = _milestone_snapshot(
        workspace, needs_recheck=True, source_status="withdrawn", basis_reviewed=True, review_status="needs_recheck",
    )
    assert snap_v2["claims"][0]["assurance"]["machine_verification"]["status"] == "needs_recheck"
    assert snap_v2["claims"][0]["assurance"]["source_fidelity"]["status"] == "needs_recheck"
    assert snap_v2["claims"][0]["assurance"]["novelty"]["status"] == "needs_recheck"

    d1, d2 = "1" * 64, "2" * 64
    current = {"snapshot_sha256": d1, "snapshot": snap_v1}
    monkeypatch.setattr(research_handoff, "capture", lambda *_args, **_kw: current)

    out_v1 = workspace / "exports" / "milestone-v1"
    out_v2 = workspace / "exports" / "milestone-v2"
    with paths.use_workspace(workspace, strict=True):
        first = research_handoff.handoff(None, claims=None, out=out_v1, confirm=d1)
        v1_md_before = (out_v1 / "handoff.md").read_text(encoding="utf-8")
        current = {"snapshot_sha256": d2, "snapshot": snap_v2}
        second = research_handoff.handoff(None, claims=None, out=out_v2, confirm=d2)

    assert first["snapshot_sha256"] == d1 and second["snapshot_sha256"] == d2
    assert (out_v1 / "handoff.md").read_text(encoding="utf-8") == v1_md_before
    assert d1 in v1_md_before and '"status": "needs_recheck"' not in v1_md_before
    v2_md = (out_v2 / "handoff.md").read_text(encoding="utf-8")
    assert d2 in v2_md and '"status": "needs_recheck"' in v2_md and "withdrawn" in v2_md
