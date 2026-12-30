# SPDX-License-Identifier: Apache-2.0
"""Disposable PostgreSQL 18 integration test for authorized group contribution provenance (#453)."""

from __future__ import annotations

from hashlib import sha256
import http.client
import json
import os
from typing import Any
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench.group_server import GroupAuthServer
from research_multiplier.workflows import (
    group_auth as ga,
    group_isolation as gi,
    group_runtimes as gr,
)
from tests._native_db import disposable_database, project_logins

pytestmark = pytest.mark.postgres


def _http_json(
    server: GroupAuthServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    conn = http.client.HTTPConnection(server.host, server.port, timeout=10)
    try:
        headers: dict[str, str] = {}
        raw = b""
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw))
        elif method == "POST":
            headers["Content-Length"] = "0"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        conn.request(method, path, body=raw if raw else None, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8") or "{}")
        return resp.status, data
    finally:
        conn.close()


def _signin_member(store: Store, owner_token: str, ws_id: str, email: str, name: str, role: str) -> tuple[str, str]:
    inv = ga.create_invitation(
        store,
        actor_session_token=owner_token,
        workspace_id=ws_id,
        recipient_email=email,
        role=role,
    )
    accepted = ga.accept_invitation(
        store,
        invitation_token=inv["invitation_token"],
        recipient_email=email,
        display_name=name,
    )
    code = ga.request_email_code(store, email=email)
    sess = ga.verify_email_code_signin(store, email=email, code=code["code"], workspace_id=ws_id)
    return sess["session_token"], accepted["membership"]["user_id"]


def _set_env(monkeypatch: pytest.MonkeyPatch, logins: dict[str, str], xdg: str) -> None:
    for name in tuple(os.environ):
        if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
            monkeypatch.delenv(name)
    for name, value in logins.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("XDG_CONFIG_HOME", xdg)


def test_contributions_cross_member_delivery_dedup_rls_and_archive_restore(tmp_path, monkeypatch: pytest.MonkeyPatch):
    with disposable_database() as admin_dsn:
        upgrade(admin_dsn)
        with (
            project_logins(admin_dsn) as logins,
        ):
            _set_env(monkeypatch, logins, str(tmp_path / "xdg"))
            with Store() as store, GroupAuthServer(host="127.0.0.1", port=0) as server:
                # Bootstrap Workspace A (Bob = owner) and Workspace B (Eve = owner).
                boot_a = ga.bootstrap_workspace(
                    store,
                    owner_email="bob@group.test",
                    owner_display_name="Bob Reviewer",
                    org_slug="org-a",
                    org_name="Org A",
                    workspace_slug="ws-a",
                    workspace_title="Workspace A",
                )
                ws_a = boot_a["workspace"]["id"]
                bob_id = boot_a["user"]["id"]
                bob_code = ga.request_email_code(store, email="bob@group.test")
                bob_token = ga.verify_email_code_signin(
                    store, email="bob@group.test", code=bob_code["code"], workspace_id=ws_a
                )["session_token"]

                boot_b = ga.bootstrap_workspace(
                    store,
                    owner_email="eve@group.test",
                    owner_display_name="Eve Other",
                    org_slug="org-b",
                    org_name="Org B",
                    workspace_slug="ws-b",
                    workspace_title="Workspace B",
                )
                eve_code = ga.request_email_code(store, email="eve@group.test")
                eve_token = ga.verify_email_code_signin(
                    store, email="eve@group.test", code=eve_code["code"], workspace_id=boot_b["workspace"]["id"]
                )["session_token"]

                alice_token, alice_id = _signin_member(
                    store, bob_token, ws_a, "alice@group.test", "Alice Prover", "member"
                )
                carol_token, _carol_id = _signin_member(
                    store, bob_token, ws_a, "carol@group.test", "Carol Peer", "member"
                )
                viewer_token, _viewer_id = _signin_member(
                    store, bob_token, ws_a, "val@group.test", "Val Viewer", "viewer"
                )

                # Alice creates a shared claim & work item, plus a private claim & work item.
                pub_claim = gi.create_claim(
                    store,
                    session_token=alice_token,
                    workspace_id=ws_a,
                    title="Public lemma",
                    domain="lean-core",
                    statement="theorem pub : True := by trivial",
                    audience="workspace",
                )
                pub_work = gi.create_work_item(
                    store,
                    session_token=alice_token,
                    workspace_id=ws_a,
                    claim_id=pub_claim["id"],
                    title="Prove public lemma",
                    question="Provide checked Lean receipt.",
                    deliverable="Checked proof artifact.",
                    audience="workspace",
                )
                priv_claim = gi.create_claim(
                    store,
                    session_token=alice_token,
                    workspace_id=ws_a,
                    title="Private draft",
                    domain="lean-core",
                    statement="theorem priv : True := by trivial",
                    audience="private",
                )
                priv_work = gi.create_work_item(
                    store,
                    session_token=alice_token,
                    workspace_id=ws_a,
                    claim_id=priv_claim["id"],
                    title="Private work",
                    question="Hidden from peers.",
                    deliverable="Private notes.",
                    audience="private",
                )

                # Alice pairs her runtime and delivers the public task on attempt 2 (attempt 1 expires).
                pairing = gr.create_runtime_pairing(
                    store, session_token=alice_token, workspace_id=ws_a, label="Alice Lean Worker"
                )
                paired = gr.pair_runtime(
                    store,
                    pairing_token=pairing["pairing_token"],
                    capabilities={"domains": ["lean-core"], "plugins": ["lean-core"], "lean_version": "4.19.0"},
                )
                rt_token = paired["runtime_token"]
                rt_id = paired["runtime"]["id"]

                pub_task = gr.create_runtime_task(
                    store,
                    session_token=alice_token,
                    workspace_id=ws_a,
                    work_item_id=pub_work["id"],
                    claim_id=pub_claim["id"],
                    task_kind="lean_verify",
                    required_capabilities={"domain": "lean-core", "plugins": ["lean-core"], "lean_version": "4.19.0"},
                    input_scope={"files": [{"path": "Pub.lean", "sha256": sha256(b"theorem pub").hexdigest()}]},
                    lease_seconds=1,
                    max_attempts=2,
                )
                lease_1 = gr.lease_runtime_task(store, runtime_token=rt_token)
                assert lease_1["leased"] is True
                # Force attempt 1 to expire so retry attempt 2 takes over.
                import psycopg

                with psycopg.connect(admin_dsn, autocommit=True) as conn:
                    conn.execute(
                        "UPDATE rm.group_runtime_tasks SET active_lease_until = now() - interval '5 seconds' WHERE id = %s",
                        (UUID(pub_task["id"]),),
                    )
                lease_2 = gr.lease_runtime_task(store, runtime_token=rt_token)
                assert lease_2["leased"] is True
                assert lease_2["attempt"]["lease_generation"] == 2
                output_bytes = b'{"ok":true,"theorem":"pub"}'
                out_sha = sha256(output_bytes).hexdigest()
                rcpt_sha = sha256(b"lean-receipt-pub").hexdigest()
                receipt_payload = {
                    "receipt_sha256": rcpt_sha,
                    "lean_version": "4.19.0",
                    "input_sha256": pub_task["input_sha256"],
                }
                gr.upload_runtime_result(
                    store,
                    runtime_token=rt_token,
                    attempt_id=lease_2["attempt"]["id"],
                    lease_generation=2,
                    filename="receipt.json",
                    media_type="application/json",
                    output_bytes=output_bytes,
                    receipt=receipt_payload,
                )
                done = gr.complete_runtime_attempt(
                    store,
                    runtime_token=rt_token,
                    attempt_id=lease_2["attempt"]["id"],
                    lease_generation=2,
                    result_sha256=out_sha,
                    receipt=receipt_payload,
                )
                att_id = done.get("attempt_id") or lease_2["attempt"]["id"]

                # Bob (owner) records return then approve reviews on Alice's delivery.
                rev_1 = gi.record_review(
                    store,
                    session_token=bob_token,
                    workspace_id=ws_a,
                    claim_id=pub_claim["id"],
                    work_item_id=pub_work["id"],
                    decision="return",
                    reason="Clarify scope note.",
                    evidence_sha256=out_sha,
                    audience="workspace",
                )
                rev_2 = gi.record_review(
                    store,
                    session_token=bob_token,
                    workspace_id=ws_a,
                    claim_id=pub_claim["id"],
                    work_item_id=pub_work["id"],
                    decision="approve",
                    reason="Exact receipt verified.",
                    evidence_sha256=out_sha,
                    audience="workspace",
                )

                # Record a repeat import manifest twice (owner-only reviewers audience).
                src_db = uuid4()
                src_ws = uuid4()
                manifest_sha = sha256(b"manifest-v1").hexdigest()
                with psycopg.connect(admin_dsn, autocommit=True) as conn:
                    for _ in range(2):
                        conn.execute(
                            """
                            INSERT INTO rm.group_workspace_imports (
                                workspace_id, source_database_id, source_workspace_id,
                                claim_count, dependency_count, attachment_count, review_count,
                                manifest_sha256, imported_by
                            ) VALUES (%s, %s, %s, 1, 0, 1, 1, %s, %s)
                            """,
                            (UUID(ws_a), src_db, src_ws, manifest_sha, UUID(bob_id)),
                        )

                # Private review visible only to owner/author (not Carol/Val).
                priv_rev = gi.record_review(
                    store,
                    session_token=bob_token,
                    workspace_id=ws_a,
                    claim_id=priv_claim["id"],
                    work_item_id=priv_work["id"],
                    decision="return",
                    reason="Private feedback.",
                    evidence_sha256=sha256(b"priv").hexdigest(),
                    audience="private",
                )

                # Owner sees all public + private + deduplicated sharing contributions.
                status, bob_data = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_a}/contributions?group_by=member", token=bob_token
                )
                assert status == 200
                assert bob_data["counts"]["execution"] == 1
                assert bob_data["counts"]["proof_verification"] == 1
                assert bob_data["counts"]["sharing"] == 1  # repeat import deduplicated!
                assert bob_data["counts"]["acceptance"] == 1
                assert bob_data["counts"]["review"] == 3  # rev_1 + rev_2 + priv_rev
                by_id = {item["id"]: item for item in bob_data["items"]}
                assert by_id[f"execution:{att_id}"]["retry_count"] == 1
                assert by_id[f"execution:{att_id}"]["agent"]["runtime_id"] == rt_id
                assert by_id[f"execution:{att_id}"]["member"]["user_id"] == alice_id
                assert by_id[f"review:{rev_1['id']}"]["state"] == "superseded"
                assert by_id[f"review:{rev_2['id']}"]["state"] == "active"
                assert by_id[f"acceptance:{rev_2['id']}"]["member"]["user_id"] == bob_id
                sharing_item = next(i for i in bob_data["items"] if i["kind"] == "sharing")
                assert sharing_item["repeat_count"] == 2
                assert {g["key"] for g in bob_data["groups"]} == {alice_id, bob_id}

                # Exact-version detail opens matching receipt & attachment.
                d_status, detail = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_a}/contributions/proof_verification/{att_id}",
                    token=bob_token,
                )
                assert d_status == 200
                assert detail["evidence"]["attempt"]["receipt"]["receipt_sha256"] == rcpt_sha
                assert detail["evidence"]["attachment"]["content_sha256"] == out_sha

                # Carol (member) and Val (viewer) cannot see private review OR reviewers-only import!
                for tok in (carol_token, viewer_token):
                    s, data = _http_json(server, "GET", f"/api/group/v1/workspaces/{ws_a}/contributions", token=tok)
                    assert s == 200
                    assert data["counts"]["sharing"] == 0
                    assert f"review:{priv_rev['id']}" not in {i["id"] for i in data["items"]}
                    ds, _ = _http_json(
                        server,
                        "GET",
                        f"/api/group/v1/workspaces/{ws_a}/contributions/review/{priv_rev['id']}",
                        token=tok,
                    )
                    assert ds == 404

                # Eve in Workspace B is denied entirely.
                es, _ = _http_json(server, "GET", f"/api/group/v1/workspaces/{ws_a}/contributions", token=eve_token)
                assert es == 403

                # Archive & restore preserves original attribution and review history intact.
                with psycopg.connect(admin_dsn, autocommit=True) as conn:
                    conn.execute(
                        "UPDATE rm.group_claims SET status = 'archived' WHERE id = %s", (UUID(pub_claim["id"]),)
                    )
                s_arch, arch_data = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_a}/contributions?claim_id={pub_claim['id']}",
                    token=bob_token,
                )
                assert s_arch == 200
                assert len(arch_data["items"]) == 5
                assert all(i["state"] == "archived" for i in arch_data["items"])

                with psycopg.connect(admin_dsn, autocommit=True) as conn:
                    conn.execute("UPDATE rm.group_claims SET status = 'open' WHERE id = %s", (UUID(pub_claim["id"]),))
                s_rest, rest_data = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_a}/contributions?claim_id={pub_claim['id']}",
                    token=bob_token,
                )
                assert s_rest == 200
                rest_by_id = {i["id"]: i for i in rest_data["items"]}
                assert rest_by_id[f"review:{rev_1['id']}"]["state"] == "superseded"
                assert rest_by_id[f"review:{rev_2['id']}"]["state"] == "active"
                assert rest_by_id[f"execution:{att_id}"]["member"]["user_id"] == alice_id
