# SPDX-License-Identifier: Apache-2.0
"""Exercise the device pin store with synthetic revision metadata and concurrent sessions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.workflows import workbench_proof_note_pins as pins


pytestmark = pytest.mark.offline


@pytest.fixture
def bound(tmp_path, monkeypatch):
    claim = str(uuid4())
    revisions = {f"fixture-{i}": str(uuid4()) for i in range(3)}
    source = SimpleNamespace(workspace_id=uuid4(), local_user=lambda: {"id": "fixture-author"})
    monkeypatch.setattr(pins, "settings_directory", lambda: tmp_path)
    monkeypatch.setattr(pins.workbench_proof_drafts, "installed", lambda _: True)
    monkeypatch.setattr(pins.proof_graph, "visible_claim_ids", lambda _, ids: set(ids) & {claim})
    monkeypatch.setattr(pins.proof_graph, "snapshots", lambda _, ids: {
        key: {"claim": {"title": "Synthetic"}, "nodes": [{"id": node, "title": "Same title"} for node in revisions]}
        for key in ids
    })

    def query(role, sql, claims, nodes, versions, workspace):
        assert role == "human" and "SELECT pin.claim" in sql and workspace == source.workspace_id
        return [{"claim": key, "node": node} for key, node, revision in zip(claims, nodes, versions)
                if revisions.get(node) == revision]

    source.query = query
    return source, [{"claim_id": claim, "node_id": node, "revision": revision} for node, revision in revisions.items()], revisions


def test_concurrent_preferences_reopen_without_other_authors_or_workspaces(bound, tmp_path):
    source, references, _ = bound
    assert pins.snapshot(source) == {"available": True, "visible": False, "pins": []}
    assert not list(tmp_path.iterdir())
    operations = [{"action": "pin", **reference} for reference in references] + [{"action": "visibility", "visible": True}]
    barrier = Barrier(len(operations), timeout=5)

    def write(document):
        barrier.wait()
        return pins.apply(source, document)

    with ThreadPoolExecutor(max_workers=len(operations)) as workers:
        list(workers.map(write, operations))
    saved = pins.snapshot(source)
    assert saved["visible"] and [item["revision"] for item in saved["pins"]] == [x["revision"] for x in references]
    assert (tmp_path / "proof-note-pins.sqlite3").stat().st_mode & 0o077 == 0
    for other in (SimpleNamespace(workspace_id=uuid4(), local_user=source.local_user),
                  SimpleNamespace(workspace_id=source.workspace_id, local_user=lambda: {"id": "other-author"})):
        assert pins.snapshot(other) == {"available": True, "visible": False, "pins": []}
        with pytest.raises(pins.NotePinError, match=r"\.missing$"):
            pins.note(other, references[0])


def test_stale_unpin_cannot_remove_replacement_or_fall_back_to_other_node(bound):
    source, (reference, *others), revisions = bound
    pins.apply(source, {"action": "pin", **reference})
    revisions.pop(reference["node_id"])
    stale, = pins.snapshot(source)["pins"]
    assert stale == {**reference, "node_title": None, "claim_title": "Synthetic", "status": "stale"}
    with pytest.raises(pins.NotePinError, match=r"\.stale$"):
        pins.note(source, reference)
    new = {**reference, "revision": str(uuid4())}
    revisions[new["node_id"]] = new["revision"]
    pins.apply(source, {"action": "pin", **new})
    with pytest.raises(pins.NotePinError, match=r"\.stale$"):
        pins.apply(source, {"action": "unpin", **reference})
    assert pins.snapshot(source)["pins"][0]["revision"] == new["revision"]
    for unpinned in (reference, others[0]):
        with pytest.raises(pins.NotePinError, match=r"\.missing$"):
            pins.note(source, unpinned)
    assert pins.apply(source, {"action": "unpin", **new})["pins"] == []


def test_old_schema_and_malformed_actions(bound, monkeypatch):
    source, (ref, *_), _ = bound
    for document in (None, {"action": []}, {"action": "visibility", "visible": 1},
                     {"action": "pin", **ref, "extra": True}, {"action": "pin", **ref, "node_id": "\ud800"},
                     {"action": "unpin", **ref, "revision": ["malformed"]}):
        with pytest.raises(pins.NotePinError, match=r"\.invalid$"):
            pins.apply(source, document)
    monkeypatch.setattr(pins.workbench_proof_drafts, "installed", lambda _: False)
    assert pins.snapshot(source) == {"available": False, "visible": False, "pins": []}
    with pytest.raises(pins.NotePinError, match=r"\.unavailable$"):
        pins.apply(source, {"action": "pin", **ref})
    with pytest.raises(pins.NotePinError, match=r"\.unavailable$"):
        pins.note(source, ref)


def test_concurrent_repin_and_old_unpin_keep_new_revision(bound):
    source, (old, *_), revisions = bound
    pins.apply(source, {"action": "pin", **old})
    new = {**old, "revision": str(uuid4())}
    revisions[new["node_id"]] = new["revision"]
    barrier = Barrier(2, timeout=5)

    def apply(action, locator):
        barrier.wait()
        try:
            return pins.apply(source, {"action": action, **locator})
        except pins.NotePinError as error:
            assert action == "unpin" and str(error) == "proof_note_pins.stale"

    with ThreadPoolExecutor(max_workers=2) as workers:
        new_pin, old_unpin = workers.submit(apply, "pin", new), workers.submit(apply, "unpin", old)
        new_pin.result()
        old_unpin.result()
    assert [row["revision"] for row in pins.snapshot(source)["pins"]] == [new["revision"]]


def test_large_pin_read_batches_only_authorized_revision_metadata(bound):
    source, (ref, *_), revisions = bound
    locators = []
    for index in range(150):
        node, revision = f"many-{index}", str(uuid4())
        revisions[node] = revision
        locators.append((ref["claim_id"], node, revision))
    sizes = []
    query = source.query

    def count(role, sql, claims, nodes, versions, workspace):
        sizes.append(len(nodes))
        return query(role, sql, claims, nodes, versions, workspace)

    source.query = count
    items = pins._entries(source, locators)
    assert len(items) == len(locators)
    assert [row["revision"] for row in items] == [key[2] for key in locators]
    assert max(sizes) <= pins._BATCH_SIZE and len(sizes) == 3
