# SPDX-License-Identifier: Apache-2.0
"""Verify milestone handoff assurance states and snapshot preservation against disposable PostgreSQL (#367)."""

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import research_handoff, research_review
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_claim_withdrawal import frozen_claim


pytestmark = pytest.mark.postgres


def test_postgres_milestone_handoff_tracks_withdrawal_and_preserves_prior_export(tmp_path, monkeypatch):
    workspace = paths.initialize_workspace(tmp_path / "handoff-pg")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    pdf = tmp_path / "synthetic-source.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% synthetic fixture\n")

    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins, paths.use_workspace(workspace, strict=True):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            bind_workspace(workspace)

            with Store() as store:
                claim_id = frozen_claim(store, "Milestone handoff fixture", "∀ n : Nat, n + 0 = n")
                source = research_review.archive_source(
                    store,
                    claim_id,
                    "arXiv:2401.01234v1",
                    {
                        "title": "Synthetic prior note",
                        "locator": "Section 2",
                        "excerpt": "Exact prior excerpt for milestone handoff.",
                        "convention_map": {},
                    },
                    pdf=pdf,
                )
                research_review.confirm_source(
                    store,
                    source["id"],
                    source["source_sha256"],
                    "researcher",
                    "Verified against synthetic source.",
                )

                preview_1 = research_handoff.capture(store, claims=[claim_id], language="en")
                section_1 = preview_1["snapshot"]["claims"][0]
                assert section_1["assurance"]["source_fidelity"]["withdrawn_sources"] == 0
                assert section_1["assurance"]["novelty"]["confirmed_sources"] == 1
                assert section_1["assurance"]["novelty"]["status"] == "pending"

                out_1 = workspace / "exports" / "snapshot-1"
                export_1 = research_handoff.handoff(
                    store, claims=[claim_id], language="en", out=out_1, confirm=preview_1["snapshot_sha256"],
                )
                saved_md_1 = (out_1 / "handoff.md").read_text(encoding="utf-8")

                # Withdraw the source and export a second snapshot.
                store.query(
                    "human",
                    "SELECT rm.retire_verification_input('source', %s, %s)",
                    source["source_sha256"],
                    "Source excerpt no longer applies.",
                )
                preview_2 = research_handoff.capture(store, claims=[claim_id], language="en")
                section_2 = preview_2["snapshot"]["claims"][0]
                assert preview_2["snapshot_sha256"] != preview_1["snapshot_sha256"]
                assert section_2["assurance"]["source_fidelity"]["status"] == "needs_recheck"
                assert section_2["assurance"]["source_fidelity"]["withdrawn_sources"] == 1
                assert section_2["assurance"]["novelty"]["status"] == "needs_recheck"

                out_2 = workspace / "exports" / "snapshot-2"
                research_handoff.handoff(
                    store, claims=[claim_id], language="en", out=out_2, confirm=preview_2["snapshot_sha256"],
                )

            # Prior export retains exact date, digest, and contents unchanged.
            assert (out_1 / "handoff.md").read_text(encoding="utf-8") == saved_md_1
            assert export_1["snapshot_sha256"] in saved_md_1
            assert '"status": "needs_recheck"' in (out_2 / "handoff.md").read_text(encoding="utf-8")
            assert "&quot;status&quot;: &quot;needs_recheck&quot;" in (out_2 / "handoff.html").read_text(encoding="utf-8")
