# SPDX-License-Identifier: Apache-2.0

import pytest

from research_multiplier.workflows import group_auth, group_contributions

pytestmark = pytest.mark.offline

WS = "11111111-1111-4111-8111-111111111111"
ALICE = "22222222-2222-4222-8222-222222222222"
BOB = "33333333-3333-4333-8333-333333333333"
RT_A = "44444444-4444-4444-8444-444444444444"
CLAIM = "55555555-5555-4555-8555-555555555555"
WORK = "66666666-6666-4666-8666-666666666666"
TASK = "77777777-7777-4777-8777-777777777777"
ATT_1 = "88888888-8888-4888-8888-888888888881"
ATT_2 = "88888888-8888-4888-8888-888888888882"
ATT_ID = "99999999-9999-4999-8999-999999999999"
REV_1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
REV_2 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
IMP_1 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
IMP_2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
SRC_DB = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
SRC_WS = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


def _sample_rows(*, claim_status: str = "open"):
    attempts = [
        {
            "id": ATT_1,
            "task_id": TASK,
            "runtime_id": RT_A,
            "lease_generation": 1,
            "status": "expired",
            "leased_at": "2026-12-30T01:00:00+00:00",
            "completed_at": None,
            "task_kind": "lean_verify",
            "input_sha256": "a" * 64,
            "audience": "workspace",
            "work_item_id": WORK,
            "work_item_title": "Verify lemma",
            "work_item_status": "completed",
            "work_item_spec_sha256": "b" * 64,
            "claim_id": CLAIM,
            "claim_title": "Main theorem",
            "claim_status": claim_status,
            "claim_contract_sha256": "c" * 64,
            "runtime_label": "Alice Lean Box",
            "runtime_capabilities": {"plugins": ["lean-core"]},
            "owner_user_id": ALICE,
            "owner_info": {"user_id": ALICE, "email": "alice@example.org", "display_name": "Alice"},
        },
        {
            "id": ATT_2,
            "task_id": TASK,
            "runtime_id": RT_A,
            "lease_generation": 2,
            "status": "completed",
            "leased_at": "2026-12-30T01:05:00+00:00",
            "completed_at": "2026-12-30T01:06:00+00:00",
            "output_sha256": "d" * 64,
            "result_attachment_id": ATT_ID,
            "receipt": {"receipt_sha256": "e" * 64, "lean_version": "4.19.0"},
            "task_kind": "lean_verify",
            "input_sha256": "a" * 64,
            "audience": "workspace",
            "work_item_id": WORK,
            "work_item_title": "Verify lemma",
            "work_item_status": "completed",
            "work_item_spec_sha256": "b" * 64,
            "claim_id": CLAIM,
            "claim_title": "Main theorem",
            "claim_status": claim_status,
            "claim_contract_sha256": "c" * 64,
            "runtime_label": "Alice Lean Box",
            "runtime_capabilities": {"plugins": ["lean-core"]},
            "owner_user_id": ALICE,
            "owner_info": {"user_id": ALICE, "email": "alice@example.org", "display_name": "Alice"},
        },
    ]
    reviews = [
        {
            "id": REV_1,
            "claim_id": CLAIM,
            "claim_title": "Main theorem",
            "claim_status": claim_status,
            "claim_contract_sha256": "c" * 64,
            "imported": True,
            "work_item_id": WORK,
            "work_item_title": "Verify lemma",
            "work_item_status": "completed",
            "work_item_spec_sha256": "b" * 64,
            "decision": "return",
            "reason": "Missing premise digest.",
            "evidence_sha256": "d" * 64,
            "audience": "workspace",
            "reviewer_user_id": BOB,
            "reviewer_info": {"user_id": BOB, "email": "bob@example.org", "display_name": "Bob"},
            "decided_at": "2026-12-30T01:10:00+00:00",
        },
        {
            "id": REV_2,
            "claim_id": CLAIM,
            "claim_title": "Main theorem",
            "claim_status": claim_status,
            "claim_contract_sha256": "c" * 64,
            "imported": True,
            "work_item_id": WORK,
            "work_item_title": "Verify lemma",
            "work_item_status": "completed",
            "work_item_spec_sha256": "b" * 64,
            "decision": "approve",
            "reason": "Verified receipt matches contract.",
            "evidence_sha256": "d" * 64,
            "audience": "workspace",
            "reviewer_user_id": BOB,
            "reviewer_info": {"user_id": BOB, "email": "bob@example.org", "display_name": "Bob"},
            "decided_at": "2026-12-30T01:15:00+00:00",
        },
    ]
    imports = [
        {
            "id": IMP_1,
            "source_database_id": SRC_DB,
            "source_workspace_id": SRC_WS,
            "claim_count": 1,
            "dependency_count": 0,
            "attachment_count": 1,
            "review_count": 1,
            "manifest_sha256": "f" * 64,
            "imported_by": BOB,
            "importer_info": {"user_id": BOB, "email": "bob@example.org", "display_name": "Bob"},
            "imported_at": "2026-12-30T00:50:00+00:00",
        },
        {
            "id": IMP_2,
            "source_database_id": SRC_DB,
            "source_workspace_id": SRC_WS,
            "claim_count": 1,
            "dependency_count": 0,
            "attachment_count": 1,
            "review_count": 1,
            "manifest_sha256": "f" * 64,
            "imported_by": BOB,
            "importer_info": {"user_id": BOB, "email": "bob@example.org", "display_name": "Bob"},
            "imported_at": "2026-12-30T00:55:00+00:00",
        },
    ]
    return attempts, reviews, imports


def test_projection_distinguishes_kinds_deduplicates_retries_and_imports():
    attempts, reviews, imports = _sample_rows()
    items = group_contributions.build_contribution_projection(
        WS, runtime_attempts=attempts, reviews=reviews, imports=imports
    )
    by_id = {item["id"]: item for item in items}

    # 1 execution + 1 proof_verification + 2 reviews + 1 acceptance + 1 deduplicated sharing = 6
    assert len(items) == 6
    assert set(by_id) == {
        f"execution:{ATT_2}",
        f"proof_verification:{ATT_2}",
        f"review:{REV_1}",
        f"review:{REV_2}",
        f"acceptance:{REV_2}",
        f"sharing:{IMP_1}",
    }
    assert by_id[f"execution:{ATT_2}"]["retry_count"] == 1
    assert by_id[f"execution:{ATT_2}"]["target"]["resource_type"] == "attachment"
    assert by_id[f"execution:{ATT_2}"]["target"]["version_digest"] == "d" * 64
    assert by_id[f"proof_verification:{ATT_2}"]["target"]["version_digest"] == "e" * 64
    assert by_id[f"review:{REV_1}"]["state"] == "superseded"
    assert by_id[f"review:{REV_1}"]["imported"] is True
    assert by_id[f"review:{REV_2}"]["state"] == "active"
    assert by_id[f"acceptance:{REV_2}"]["state"] == "active"
    assert by_id[f"sharing:{IMP_1}"]["repeat_count"] == 2
    assert by_id[f"sharing:{IMP_1}"]["version"]["source_database_id"] == SRC_DB


def test_archive_restore_preserves_attribution_and_filtering_and_grouping():
    attempts, reviews, imports = _sample_rows(claim_status="archived")
    archived = group_contributions.build_contribution_projection(
        WS, runtime_attempts=attempts, reviews=reviews, imports=imports
    )
    # History remains present with archived state and intact imported attribution.
    assert [i for i in archived if i["kind"] == "review" and i["state"] == "archived"]
    assert all(i["imported"] is True for i in archived if i["kind"] in ("review", "acceptance", "sharing"))
    active_only = group_contributions.filter_contributions(archived, include_archived=False)
    assert [i["kind"] for i in active_only] == ["sharing"]

    # Restoring claim returns review history to active/superseded states.
    restored = group_contributions.build_contribution_projection(
        WS,
        runtime_attempts=_sample_rows(claim_status="open")[0],
        reviews=_sample_rows(claim_status="open")[1],
        imports=imports,
    )
    assert len(group_contributions.filter_contributions(restored, include_superseded=False)) == 5
    assert len(group_contributions.filter_contributions(restored, member_id=ALICE)) == 2
    assert len(group_contributions.filter_contributions(restored, runtime_id=RT_A)) == 2
    assert len(group_contributions.filter_contributions(restored, work_item_id=WORK)) == 5

    by_member = group_contributions.group_contributions(restored, "member")
    assert {g["key"]: g["counts"]["total"] for g in by_member} == {BOB: 4, ALICE: 2}
    by_agent = group_contributions.group_contributions(restored, "agent")
    assert {g["key"]: g["counts"]["total"] for g in by_agent} == {"human": 4, RT_A: 2}
    by_work = group_contributions.group_contributions(restored, "work")
    assert {g["key"]: g["counts"]["total"] for g in by_work} == {WORK: 5, "unscoped": 1}

    with pytest.raises(group_auth.GroupAuthError):
        group_contributions.filter_contributions(restored, kind="unknown")
    with pytest.raises(group_auth.GroupAuthError):
        group_contributions.group_contributions(restored, "invalid")
