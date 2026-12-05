"""Retained workspace metadata after retiring original-folder mutation."""

import json
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import source_writeback


pytestmark = pytest.mark.offline


def test_workspace_consent_remains_revocable(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    settings = source_writeback.WritebackConsentStore(workspace)
    assert not settings.read()["enabled"]
    assert settings.update(consented=True, allowed_prefixes=["sub"])["enabled"]
    paused = settings.update(enabled=False)
    assert paused["consented"] and not paused["enabled"]
    assert paused["allowed_prefixes"] == ["sub"]
    assert settings.update(enabled=True)["enabled"]
    assert not settings.update(consented=False)["enabled"]


def test_plain_source_folder_cannot_be_used_as_the_settings_workspace(tmp_path):
    source = tmp_path / "linked-folder"
    source.mkdir()
    with pytest.raises(source_writeback.WritebackError, match="writeback.invalid"):
        source_writeback.WritebackConsentStore(source)
    assert list(source.iterdir()) == []


def test_historical_receipts_remain_readable(tmp_path):
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    receipt = {"request_id": str(uuid4()), "delivery_receipt_sha256": "a" * 64,
               "review_receipt_sha256": "b" * 64, "applied_at": "2026-01-02T03:04:05Z"}
    path = workspace / source_writeback.RECEIPTS_FILENAME
    document = json.dumps({"format_version": 1, "receipts": {receipt["request_id"]: receipt}}).encode()
    path.write_bytes(document)
    history = source_writeback.WritebackReceiptStore(workspace)
    assert history.get(receipt["request_id"]) == receipt
    assert history.list() == [receipt]
    assert path.read_bytes() == document


def test_unverified_paths_and_receipts_have_no_original_folder_apply_entry_point():
    # The retired adapter accepted a caller's root, content and receipt strings.
    for name in ("apply_reviewed_changes", "apply_reviewed_patch"):
        assert not hasattr(source_writeback, name)
