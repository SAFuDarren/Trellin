# SPDX-License-Identifier: Apache-2.0
"""Disposable PostgreSQL 18 + real HTTPS tests for member runtime pairing, scopes, leases, and file bindings (#452)."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import ssl
import subprocess
from threading import Barrier
import time
from typing import Any
from uuid import UUID

import pytest

from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench.group_server import GroupAuthServer
from research_multiplier.workflows import (
    desktop_source,
    group_auth as ga,
    group_isolation as gi,
    group_runtimes as gr,
    group_worker_client as gwc,
)
from tests._native_db import disposable_database, project_logins


pytestmark = pytest.mark.postgres

OIDC_SECRET = b"synthetic-rt-oidc-hs256-secret!!"
OIDC_PROVIDER = ga.OidcProviderConfig(
    issuer="https://idp.rt.test",
    audience="trellin-rt-pilot",
    hs256_secret=OIDC_SECRET,
)

RUNTIME_RLS_TABLES = (
    "group_runtime_pairings",
    "group_runtimes",
    "group_runtime_credentials",
    "group_runtime_tasks",
    "group_runtime_attempts",
)


def _generate_localhost_tls(tmp_path: Path) -> tuple[Path, ssl.SSLContext]:
    """Generate a portable ephemeral self-signed TLS cert for 127.0.0.1 (works on LibreSSL & OpenSSL 3)."""
    cfg = tmp_path / "openssl.cnf"
    cert = tmp_path / "server.crt"
    key = tmp_path / "server.key"
    cfg.write_text(
        "[req]\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "prompt = no\n"
        "[dn]\n"
        "CN = 127.0.0.1\n"
        "[v3_ext]\n"
        "basicConstraints = CA:TRUE\n"
        "keyUsage = digitalSignature, keyEncipherment, keyCertSign\n"
        "extendedKeyUsage = serverAuth\n"
        "subjectAltName = IP:127.0.0.1\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-config",
            str(cfg),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"openssl failed: {proc.stderr}"
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    server_ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    return cert, server_ctx


def _https_json(
    server: GroupAuthServer,
    ca_file: Path,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    ctx = gwc.build_tls_context(ca_file=ca_file)
    conn = http.client.HTTPSConnection(server.host, server.port, timeout=10, context=ctx)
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
        conn.request(method, path, body=raw if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def _oidc_signin(server: GroupAuthServer, ca_file: Path, email: str, sub: str, name: str) -> dict[str, Any]:
    now = int(time.time())
    tok = ga.create_hs256_id_token(
        {
            "iss": OIDC_PROVIDER.issuer,
            "aud": OIDC_PROVIDER.audience,
            "sub": sub,
            "email": email,
            "email_verified": True,
            "name": name,
            "nonce": "rt-n1",
            "iat": now - 5,
            "exp": now + 600,
        },
        OIDC_SECRET,
    )
    st, payload = _https_json(
        server, ca_file, "POST", "/api/group/v1/auth/oidc/signin", body={"id_token": tok, "nonce": "rt-n1"}
    )
    assert st == 201, payload
    return payload


def _invite_and_signin(
    server: GroupAuthServer,
    ca_file: Path,
    owner_token: str,
    workspace_id: str,
    email: str,
    role: str,
    sub: str,
    name: str,
) -> dict[str, Any]:
    st, inv = _https_json(
        server,
        ca_file,
        "POST",
        f"/api/group/v1/workspaces/{workspace_id}/invitations",
        token=owner_token,
        body={"recipient_email": email, "role": role, "ttl_seconds": 300},
    )
    assert st == 201, inv
    st, acc = _https_json(
        server,
        ca_file,
        "POST",
        "/api/group/v1/invitations/accept",
        body={"invitation_token": inv["invitation_token"], "email": email, "display_name": name},
    )
    assert st == 200, acc
    return _oidc_signin(server, ca_file, email, sub, name)


def _set_env(monkeypatch: pytest.MonkeyPatch, logins: dict[str, str], xdg: str) -> None:
    for name in tuple(os.environ):
        if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
            monkeypatch.delenv(name)
    for name, value in logins.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("XDG_CONFIG_HOME", xdg)


def test_migration_0102_to_0103_enables_forced_rls_on_runtime_tables():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0102")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.group_runtimes')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            rows = conn.execute(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'rm' AND c.relname = ANY(%s)
                ORDER BY c.relname
                """,
                (list(RUNTIME_RLS_TABLES),),
            ).fetchall()
            assert len(rows) == len(RUNTIME_RLS_TABLES)
            for relname, rls_on, force_rls in rows:
                assert rls_on is True, f"{relname} missing ENABLE ROW LEVEL SECURITY"
                assert force_rls is True, f"{relname} missing FORCE ROW LEVEL SECURITY"


def test_https_pairing_scopes_capabilities_two_worker_recovery_and_file_binding(tmp_path, monkeypatch):
    import psycopg

    cert_file, server_tls = _generate_localhost_tls(tmp_path / "tls" if False else tmp_path)

    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins:
            _set_env(monkeypatch, logins, str(tmp_path / "xdg"))

            with Store() as store:
                alpha = ga.bootstrap_workspace(
                    store,
                    owner_email="owner@rt.test",
                    owner_display_name="Workspace Owner",
                    org_slug="rt-org",
                    org_name="Runtime Lab",
                    workspace_slug="rt-alpha",
                    workspace_title="Remote Runtime Workspace",
                )
                ws_id = alpha["workspace"]["id"]

            with GroupAuthServer(oidc_provider=OIDC_PROVIDER, ssl_context=server_tls) as server:
                assert server.base_url.startswith("https://")
                owner = _oidc_signin(server, cert_file, "owner@rt.test", "sub-owner", "Workspace Owner")
                alice = _invite_and_signin(
                    server,
                    cert_file,
                    owner["session_token"],
                    ws_id,
                    "alice@rt.test",
                    "member",
                    "sub-alice",
                    "Alice Member",
                )
                viewer = _invite_and_signin(
                    server,
                    cert_file,
                    owner["session_token"],
                    ws_id,
                    "viewer@rt.test",
                    "viewer",
                    "sub-viewer",
                    "Viewer User",
                )
                tok_owner = owner["session_token"]
                tok_alice = alice["session_token"]
                tok_viewer = viewer["session_token"]

                # --- AC1: Viewer cannot pair runtimes; expired pairing is rejected ---
                st, _ = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_viewer,
                    body={"label": "Viewer Box"},
                )
                assert st == 403

                st, exp_pair = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={"label": "Expiring Box", "pairing_ttl_seconds": 1},
                )
                assert st == 201, exp_pair
                time.sleep(1.15)
                st, exp_err = _https_json(
                    server,
                    cert_file,
                    "POST",
                    "/api/group/v1/runtimes/pair",
                    body={"pairing_token": exp_pair["pairing_token"], "capabilities": {}},
                )
                assert st == 410 and exp_err["error"]["code"] == "pairing.expired"

                # --- AC1: Single-use concurrent pairing race -> EXACTLY ONE succeeds ---
                st, pair_1 = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={
                        "label": "Alice Lean Worker 1",
                        "scopes": ["register", "heartbeat", "lease", "upload", "complete"],
                        "credential_ttl_seconds": 3600,
                    },
                )
                assert st == 201, pair_1
                barrier = Barrier(3)

                def _race_pair(_: int) -> tuple[int, dict[str, Any]]:
                    barrier.wait(timeout=10)
                    return _https_json(
                        server,
                        cert_file,
                        "POST",
                        "/api/group/v1/runtimes/pair",
                        body={
                            "pairing_token": pair_1["pairing_token"],
                            "hostname": "worker-1.local",
                            "capabilities": {
                                "domains": ["lean-core"],
                                "lean_version": "4.19.0",
                                "plugins": ["lean-core"],
                            },
                            "max_concurrency": 1,
                        },
                    )

                with ThreadPoolExecutor(max_workers=3) as pool:
                    race = list(pool.map(_race_pair, range(3)))
                ok_pair = [r for r in race if r[0] == 201]
                consumed_pair = [r for r in race if r[0] == 409 and r[1]["error"]["code"] == "pairing.consumed"]
                assert len(ok_pair) == 1 and len(consumed_pair) == 2
                w1_token = ok_pair[0][1]["runtime_token"]
                w1_id = ok_pair[0][1]["runtime"]["id"]

                # --- AC1: Strict browser/worker credential separation ---
                # Browser token CANNOT call worker runtime endpoints!
                st, err_b2w = _https_json(
                    server, cert_file, "POST", "/api/group/v1/runtimes/heartbeat", token=tok_alice, body={}
                )
                assert st == 401 and err_b2w["error"]["code"] == "runtime.unauthorized"
                # Worker runtime credential CANNOT call browser workspace endpoints!
                st, err_w2b = _https_json(
                    server, cert_file, "GET", f"/api/group/v1/workspaces/{ws_id}/runtimes", token=w1_token
                )
                assert st == 401 and err_w2b["error"]["code"] == "session.unauthorized"

                # --- AC1: Scoped runtime credential enforcement on register/heartbeat/lease/upload/complete ---
                st, narrow_pair = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={"label": "Heartbeat-Only Monitor", "scopes": ["register", "heartbeat"]},
                )
                assert st == 201
                narrow_client = gwc.GroupWorkerClient(server.base_url, ca_file=cert_file)
                narrow_client.pair(pairing_token=narrow_pair["pairing_token"], capabilities={"domains": ["analysis"]})
                # register + heartbeat succeed:
                narrow_client.register(capabilities={"domains": ["analysis"]}, max_concurrency=1)
                narrow_client.heartbeat()
                # lease, upload, complete DENIED with 403 runtime.scope_denied!
                with pytest.raises(gwc.WorkerProtocolError) as exc_l:
                    narrow_client.lease()
                assert exc_l.value.status == 403 and exc_l.value.code == "runtime.scope_denied"
                with pytest.raises(gwc.WorkerProtocolError) as exc_u:
                    narrow_client.upload(
                        attempt_id="00000000-0000-0000-0000-000000000001",
                        lease_generation=1,
                        filename="x.json",
                        media_type="application/json",
                        output_bytes=b"{}",
                        receipt={},
                    )
                assert exc_u.value.status == 403 and exc_u.value.code == "runtime.scope_denied"
                with pytest.raises(gwc.WorkerProtocolError) as exc_c:
                    narrow_client.complete(
                        attempt_id="00000000-0000-0000-0000-000000000001",
                        lease_generation=1,
                        result_sha256="0" * 64,
                    )
                assert exc_c.value.status == 403 and exc_c.value.code == "runtime.scope_denied"

                # Verify expiring runtime credential is rejected after expiry (simulate via SQL backdate).
                st, exp_cred_pair = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={"label": "Short-Lived Worker", "credential_ttl_seconds": 60},
                )
                assert st == 201
                short_client = gwc.GroupWorkerClient(server.base_url, ca_file=cert_file)
                short_paired = short_client.pair(pairing_token=exp_cred_pair["pairing_token"], capabilities={})
                with psycopg.connect(dsn, autocommit=True) as admin:
                    admin.execute(
                        "UPDATE rm.group_runtime_credentials SET expires_at = clock_timestamp() - interval '1 second' WHERE id = %s",
                        (UUID(short_paired["credential"]["id"]),),
                    )
                with pytest.raises(gwc.WorkerProtocolError) as exc_exp:
                    short_client.heartbeat()
                assert exc_exp.value.status == 401 and exc_exp.value.code == "runtime.expired"

                # --- AC2 & AC4: User file binding -> immutable input scope -> capability match + reviewable Work ---
                # Create a claim & reviewable Work item in workspace Alpha.
                st, claim = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/claims",
                    token=tok_alice,
                    body={
                        "title": "Bound File Lean Lemma",
                        "domain": "lean-core",
                        "statement": "theorem bound_ok : True := trivial",
                    },
                )
                assert st == 201, claim
                st, work_item = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/work",
                    token=tok_alice,
                    body={
                        "claim_id": claim["id"],
                        "title": "Verify bound Lean file remotely",
                        "question": "Does the approved bound Lean file verify cleanly?",
                        "deliverable": "Verified receipt linked to this work item",
                    },
                )
                assert st == 201, work_item

                # Real local user folder containing an approved bound file AND an unapproved secret sibling file!
                user_folder = tmp_path / "researcher-notes"
                user_folder.mkdir()
                approved_file = user_folder / "ApprovedLemma.lean"
                approved_text = "theorem bound_ok : True := trivial\n"
                approved_file.write_text(approved_text, encoding="utf-8")
                secret_file = user_folder / "SecretUnapprovedDraft.txt"
                secret_file.write_text("TOP SECRET UNAPPROVED NOTES NEVER TRANSMIT", encoding="utf-8")

                folder_identity = desktop_source.source_identity(user_folder)
                assert folder_identity is not None
                approved_sha = sha256(approved_text.encode("utf-8")).hexdigest()

                with Store() as store:
                    task = gr.create_runtime_task_from_file_binding(
                        store,
                        session_token=tok_alice,
                        workspace_id=ws_id,
                        work_item_id=work_item["id"],
                        claim_id=claim["id"],
                        source_root=user_folder,
                        expected_identity=folder_identity,
                        selected_files=[{"path": "ApprovedLemma.lean", "sha256": approved_sha}],
                        task_kind="lean_verify",
                        required_capabilities={
                            "domain": "lean-core",
                            "lean_version": "4.19.0",
                            "plugins": ["lean-core"],
                        },
                        max_attempts=2,
                        lease_seconds=2,
                    )
                task_id = task["id"]

                # Pair an INELIGIBLE runtime (wrong domain & no lean_version) -> CANNOT claim the Lean task!
                st, inelig_pair = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={"label": "CPU-Only Ineligible Box"},
                )
                assert st == 201
                inelig_client = gwc.GroupWorkerClient(server.base_url, ca_file=cert_file)
                inelig_client.pair(
                    pairing_token=inelig_pair["pairing_token"],
                    capabilities={"domains": ["linear-program"], "plugins": ["exact-lp"]},
                )
                assert inelig_client.lease()["leased"] is False

                # Pair Worker 2 (eligible Lean 4.19.0 runtime) alongside Worker 1.
                st, pair_2 = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/pairings",
                    token=tok_alice,
                    body={"label": "Alice Lean Worker 2"},
                )
                assert st == 201
                w1_client = gwc.GroupWorkerClient(server.base_url, runtime_token=w1_token, ca_file=cert_file)
                w2_client = gwc.GroupWorkerClient(server.base_url, ca_file=cert_file)
                w2_paired = w2_client.pair(
                    pairing_token=pair_2["pairing_token"],
                    hostname="worker-2.local",
                    capabilities={"domains": ["lean-core"], "lean_version": "4.19.0", "plugins": ["lean-core"]},
                    max_concurrency=1,
                )
                w2_id = w2_paired["runtime"]["id"]

                # --- AC3: Worker 1 leases generation 1, then gets INTERRUPTED mid-lease ---
                w1_lease = w1_client.lease()
                assert w1_lease["leased"] is True
                w1_att = w1_lease["attempt"]
                w1_task = w1_lease["task"]
                assert w1_att["lease_generation"] == 1
                assert w1_task["id"] == task_id

                # AC4 check: verify remote runtime received ONLY the approved immutable bound file!
                gwc.verify_immutable_input_digest(w1_task)
                received_files = w1_task["input_scope"]["source_files"]
                assert [f["path"] for f in received_files] == ["ApprovedLemma.lean"]
                assert received_files[0]["sha256"] == approved_sha
                assert "SecretUnapprovedDraft" not in json.dumps(w1_task)

                # AC2 workbench view: owner, status ('busy' for w1, 'online' for w2), active_leases, last_heartbeat_at!
                st, rt_list = _https_json(
                    server, cert_file, "GET", f"/api/group/v1/workspaces/{ws_id}/runtimes", token=tok_owner
                )
                assert st == 200
                by_id = {r["id"]: r for r in rt_list["items"]}
                assert by_id[w1_id]["owner_email"] == "alice@rt.test"
                assert by_id[w1_id]["status"] == "busy" and by_id[w1_id]["active_leases"] == 1
                assert by_id[w1_id]["last_heartbeat_at"]
                assert by_id[w2_id]["status"] == "online" and by_id[w2_id]["active_leases"] == 0

                # Worker 1 is interrupted (does not upload/complete). Wait for lease_seconds=2 to expire.
                time.sleep(2.2)

                # Worker 2 recovers the task under retry policy (max_attempts=2) -> generation 2!
                def _deterministic_exec(leased_task: dict[str, Any]) -> dict[str, Any]:
                    gwc.verify_immutable_input_digest(leased_task)
                    receipt_doc = {
                        "domain": "lean-core",
                        "lean_version": "4.19.0",
                        "input_sha256": leased_task["input_sha256"],
                        "verified": True,
                        "work_item_id": leased_task["work_item_id"],
                    }
                    raw = json.dumps(receipt_doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    out_sha = sha256(raw).hexdigest()
                    return {
                        "filename": "ApprovedLemma-receipt.json",
                        "media_type": "application/json",
                        "output_bytes": raw,
                        "output_sha256": out_sha,
                        "receipt": {**receipt_doc, "output_sha256": out_sha},
                    }

                w2_outcome = gwc.run_worker_once(w2_client, executor=_deterministic_exec)
                assert w2_outcome["leased"] is True
                assert w2_outcome["attempt"]["lease_generation"] == 2
                completed = w2_outcome["completed"]
                assert completed["work_item_id"] == work_item["id"]
                result_att_id = completed["result_attachment_id"]
                result_sha = completed["result_sha256"]

                # --- AC3: Stale Worker 1 returns and tries to upload/complete obsolete generation 1 -> REJECTED! ---
                with pytest.raises(gwc.WorkerProtocolError) as exc_stale_up:
                    w1_client.upload(
                        attempt_id=w1_att["id"],
                        lease_generation=1,
                        filename="stale.json",
                        media_type="application/json",
                        output_bytes=b'{"stale":true}',
                        receipt={"stale": True},
                    )
                assert exc_stale_up.value.status == 409 and exc_stale_up.value.code == "lease.stale"

                with pytest.raises(gwc.WorkerProtocolError) as exc_stale_done:
                    w1_client.complete(
                        attempt_id=w1_att["id"],
                        lease_generation=1,
                        result_sha256=sha256(b'{"stale":true}').hexdigest(),
                    )
                assert exc_stale_done.value.status == 409 and exc_stale_done.value.code == "lease.stale"

                # Verify task completed EXACTLY ONCE (attempt 1 expired, attempt 2 completed) & output links to Work!
                st, task_view = _https_json(
                    server,
                    cert_file,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_id}/runtime-tasks/{task_id}",
                    token=tok_owner,
                )
                assert st == 200
                assert task_view["status"] == "completed"
                assert task_view["work_item_id"] == work_item["id"]
                assert task_view["result_attachment_id"] == result_att_id
                assert [(a["lease_generation"], a["status"]) for a in task_view["attempts"]] == [
                    (1, "expired"),
                    (2, "completed"),
                ]

                # Verify shared output attachment is readable by workspace reviewers and reviewable against Work item!
                st, att_view = _https_json(
                    server,
                    cert_file,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_id}/attachments/{result_att_id}",
                    token=tok_owner,
                )
                assert st == 200 and att_view["content_sha256"] == result_sha
                att_json = json.loads(base64.b64decode(att_view["content_b64"]).decode("utf-8"))
                assert att_json["work_item_id"] == work_item["id"] and att_json["verified"] is True

                st, review = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/reviews",
                    token=tok_owner,
                    body={
                        "claim_id": claim["id"],
                        "work_item_id": work_item["id"],
                        "decision": "approve",
                        "reason": "Verified remote runtime receipt against bound Lean input.",
                        "evidence_sha256": result_sha,
                    },
                )
                assert st == 201 and review["work_item_id"] == work_item["id"]

                # --- AC3: Revoked worker cannot authorize a new lease OR finalize an obsolete attempt ---
                st, task2 = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtime-tasks",
                    token=tok_alice,
                    body={
                        "work_item_id": work_item["id"],
                        "claim_id": claim["id"],
                        "task_kind": "analysis",
                        "required_capabilities": {"domain": "lean-core"},
                        "input_scope": {"note": "revocation recovery check"},
                        "max_attempts": 2,
                        "lease_seconds": 60,
                    },
                )
                assert st == 201, task2
                w2_lease_2 = w2_client.lease()
                assert w2_lease_2["leased"] is True and w2_lease_2["task"]["id"] == task2["id"]

                # Revoke Worker 2 mid-lease!
                st, rev_res = _https_json(
                    server,
                    cert_file,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_id}/runtimes/{w2_id}/revoke",
                    token=tok_owner,
                    body={"reason": "Compromised worker laptop."},
                )
                assert st == 200 and rev_res["released_tasks"] == 1

                # Revoked Worker 2 CANNOT lease, upload, or complete!
                with pytest.raises(gwc.WorkerProtocolError) as exc_rev_l:
                    w2_client.lease()
                assert exc_rev_l.value.status == 401 and exc_rev_l.value.code == "runtime.revoked"
                with pytest.raises(gwc.WorkerProtocolError) as exc_rev_u:
                    w2_client.upload(
                        attempt_id=w2_lease_2["attempt"]["id"],
                        lease_generation=1,
                        filename="revoked.json",
                        media_type="application/json",
                        output_bytes=b"{}",
                        receipt={},
                    )
                assert exc_rev_u.value.status == 401 and exc_rev_u.value.code == "runtime.revoked"
                with pytest.raises(gwc.WorkerProtocolError) as exc_rev_c:
                    w2_client.complete(
                        attempt_id=w2_lease_2["attempt"]["id"],
                        lease_generation=1,
                        result_sha256="0" * 64,
                    )
                assert exc_rev_c.value.status == 401 and exc_rev_c.value.code == "runtime.revoked"

                # Healthy Worker 1 immediately picks up the released task and completes it once!
                w1_recovery = gwc.run_worker_once(w1_client, executor=_deterministic_exec)
                assert w1_recovery["leased"] is True and w1_recovery["attempt"]["lease_generation"] == 2
                st, rt_after = _https_json(
                    server, cert_file, "GET", f"/api/group/v1/workspaces/{ws_id}/runtimes", token=tok_owner
                )
                assert st == 200
                assert next(r for r in rt_after["items"] if r["id"] == w2_id)["status"] == "revoked"
