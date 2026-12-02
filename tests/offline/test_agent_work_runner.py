from hashlib import sha256
import os
import shutil
from uuid import UUID

import pytest

from research_multiplier.workflows.agent_work_runner import (
    MAX_PATCH_FILES, build_delivery, build_source_patch, validate_source_patch_base,
)


pytestmark = pytest.mark.offline
REVISION = "a" * 40


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is needed to verify a patch replay.")
def test_implementation_returns_replayed_patch_for_exact_selected_files():
    odd_name = 'science notes/结果 "draft".txt' if os.name != "nt" else "science notes/结果 draft.txt"
    files = {"readme.txt": "", odd_name: "before\r\nlast line", "untouched.txt": "keep\n"}
    inputs = {"revision": REVISION, "files": files}
    changes = [{"path": odd_name, "content": "after\r\nlast line"}, {"path": "readme.txt", "content": "new\n"}]
    result = {"summary": "Proposed change", "changes": changes}

    delivery = build_delivery("implement", inputs, result)

    assert delivery == build_delivery("implement", inputs, {**result, "changes": list(reversed(changes))})
    assert delivery["kind"] == "patch"
    assert delivery["summary"] == "Proposed change"
    assert delivery["checks"] == ["patch_applies"]
    assert 'diff --git "a/readme.txt" "b/readme.txt"' in delivery["body"]
    assert '-before\r\n+after\r\n' in delivery["body"]
    assert '\\ No newline at end of file' in delivery["body"]
    assert "untouched.txt" not in delivery["body"]
    assert files[odd_name] == "before\r\nlast line"


@pytest.mark.parametrize(("updates", "message"), [
    ([{"path": "../outside.txt", "content": "edit"}], "repository-relative"),
    ([{"path": ".GiT/config", "content": "edit"}], "repository-relative"),
    ([{"path": "other.txt", "content": "edit"}], "approved pinned file"),
    ([{"path": "approved.txt", "content": "first"}, {"path": "approved.txt", "content": "second"}], "listed once"),
    ([{"path": "approved.txt", "content": "old"}], "must change"),
    ([{"path": "approved.txt", "content": "binary\0"}], "UTF-8"),
    ([{"path": "approved.txt", "content": "\ud800"}], "UTF-8"),
    ([{"path": "approved.txt", "content": "字" * 35_000}], "bounded UTF-8"),
    ([], "at least one pinned file"),
])
def test_implementation_rejects_invalid_or_unapproved_proposals(updates, message):
    inputs = {"revision": REVISION, "files": {"approved.txt": "old", "also-approved.txt": "old"}}
    with pytest.raises(ValueError, match=message):
        build_delivery("implement", inputs, {"summary": "Proposal", "changes": updates})


@pytest.mark.parametrize("mode", ["review", "draft"])
def test_text_deliveries_are_distinct_from_code_patches(mode):
    assert build_delivery(mode, None, {"summary": "Result", "body": "A report.\nSecond line.\n"}) == {
        "kind": mode,
        "summary": "Result",
        "body": "A report.\nSecond line.\n",
        "checks": [],
    }
    with pytest.raises(ValueError, match="expected fields"):
        build_delivery(mode, None, {"summary": "Result", "body": "Report", "checks": ["patch_applies"]})
    with pytest.raises(ValueError, match="bounded UTF-8"):
        build_delivery(mode, None, {"summary": "Result", "body": "字" * 6_000})



def _linked_file(number, path, text):
    return {
        "reference_id": str(UUID(int=number)),
        "sha256": sha256(text.encode("utf-8")).hexdigest(),
        "text": text,
        "path": path,
        "reference_revision": str(UUID(int=number + 100)),
    }


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is needed to verify a patch replay.")
def test_source_patch_replays_only_selected_references_and_records_their_exact_base():
    unchanged = _linked_file(1, "untouched.txt", "keep")
    notes = _linked_file(2, "实验 notes/notes.txt", "before\r\nlast line")
    readme = _linked_file(3, "README.txt", "")
    source = [unchanged, notes, readme]
    proposal = {"summary": "Proposed change", "changes": [
        {"reference_id": notes["reference_id"], "content": "after\r\nlast line"},
        {"reference_id": readme["reference_id"], "content": "new\n"},
    ]}

    patch = build_source_patch(source, proposal)

    assert patch == build_source_patch(source[::-1], {**proposal, "changes": proposal["changes"][::-1]})
    assert set(patch) == {"kind", "summary", "body", "checks", "base_files"}
    assert patch["kind"] == "patch"
    assert patch["checks"] == ["patch_applies"]
    assert patch["base_files"] == [
        {key: value for key, value in row.items() if key != "text"} for row in [readme, notes]
    ]
    assert '-before\r\n+after\r\n' in patch["body"]
    assert "untouched.txt" not in patch["body"]


@pytest.mark.parametrize(("change", "message"), [
    ({"reference_id": str(UUID(int=3)), "content": "outside"}, "approved pinned file"),
    ({"reference_id": [], "content": "outside"}, "approved pinned file"),
    ({"reference_id": str(UUID(int=1)), "content": "before"}, "must change"),
    ({"reference_id": str(UUID(int=1)), "content": "bad\0text"}, "UTF-8"),
    ({"reference_id": str(UUID(int=1)), "path": "after.txt", "content": "after"}, "one pinned reference"),
])
def test_source_patch_rejects_unapproved_or_malformed_changes(change, message):
    source = [_linked_file(1, "notes.txt", "before")]
    with pytest.raises(ValueError, match=message):
        build_source_patch(source, {"summary": "Proposal", "changes": [change]})


def test_source_patch_rejects_duplicate_replacements():
    source = [_linked_file(1, "notes.txt", "before"), _linked_file(2, "readme.txt", "before")]
    change = {"reference_id": source[0]["reference_id"], "content": "after"}
    with pytest.raises(ValueError, match="listed once"):
        build_source_patch(source, {"summary": "Proposal", "changes": [change, change]})


def test_source_patch_validation_rejects_ambiguous_or_corrupt_frozen_bases_without_git():
    source = _linked_file(1, "notes.txt", "before")
    with pytest.raises(ValueError, match="bounded set"):
        validate_source_patch_base([source] * (MAX_PATCH_FILES + 1))
    with pytest.raises(ValueError, match="appear once"):
        validate_source_patch_base([source, _linked_file(2, source["path"], "other")])
    with pytest.raises(ValueError, match="appear once"):
        validate_source_patch_base([source, {**source, "path": "other.txt"}])
    with pytest.raises(ValueError, match="repository-relative"):
        validate_source_patch_base([{**source, "path": "../outside.txt"}])
    with pytest.raises(ValueError, match="storage-invalid"):
        validate_source_patch_base([{**source, "reference_revision": "not a revision"}])
    with pytest.raises(ValueError, match="line limit"):
        validate_source_patch_base([{**source, "text": "a\n" * 10_001}])
    with pytest.raises(ValueError, match="does not match"):
        validate_source_patch_base([{**source, "text": "after"}])
