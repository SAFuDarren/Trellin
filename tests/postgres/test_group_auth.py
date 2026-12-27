# SPDX-License-Identifier: Apache-2.0
"""Disposable PostgreSQL 18 + HTTP tests for self-hosted group auth, invitations, and sessions (#450)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from threading import Barrier
import time

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workbench.group_server import GroupAuthServer
from research_multiplier.workflows import group_auth as ga, intake
from tests._native_db import disposable_database, disposable_project_logins


pytestmark = pytest.mark.postgres

OIDC_SECRET = b"synthetic-group-oidc-hs256-secret!"
OIDC_PROVIDER = ga.OidcProviderConfig(
    issuer="https://idp.group.test",
    audience="trellin-group-pilot",
    hs256_secret=OIDC_SECRET,
)


def _http_json(
    server: GroupAuthServer,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict, dict]:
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
        conn.request(method, path, body=raw if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        resp_headers = dict(resp.getheaders())
        payload = json.loads(resp.read().decode("utf-8"))
        return resp.status, payload, resp_headers
    finally:
        conn.close()


def _oidc_token(email: str, sub: str, name: str, *, nonce: str = "n1") -> str:
    now = int(time.time())
    return ga.create_hs256_id_token(
        {
            "iss": OIDC_PROVIDER.issuer,
            "aud": OIDC_PROVIDER.audience,
            "sub": sub,
            "email": email,
            "email_verified": True,
            "name": name,
            "nonce": nonce,
            "iat": now - 5,
            "exp": now + 600,
        },
        OIDC_SECRET,
    )


def test_migration_0100_to_0101_and_two_workspace_group_auth_invitations_revocation_and_local_compat(
    tmp_path, monkeypatch
):
    import psycopg

    # 1. Verify 0100 -> 0101 migration creates all 9 group-auth tables cleanly.
    with disposable_database() as dsn:
        upgrade(dsn, "0100")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.group_users')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            for table in (
                "rm.group_users",
                "rm.group_oidc_identities",
                "rm.group_organizations",
                "rm.group_workspaces",
                "rm.group_memberships",
                "rm.group_invitations",
                "rm.group_email_challenges",
                "rm.group_sessions",
                "rm.group_auth_audit_events",
            ):
                assert conn.execute(f"SELECT to_regclass('{table}') IS NOT NULL").fetchone() == (True,)

    sent_codes: dict[str, list[str]] = {}

    def capture_email(email: str, code: str, expires_at: str) -> None:
        sent_codes.setdefault(email, []).append(code)

    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

        # Preserve original local project binding & local principal side-by-side!
        local_ws = paths.initialize_workspace(tmp_path / "local-project")
        with paths.use_workspace(local_ws, strict=True):
            bind_workspace(local_ws)

            # Bootstrap TWO synthetic group workspaces with distinct owners!
            with Store() as store:
                alpha = ga.bootstrap_workspace(
                    store,
                    owner_email="owner-alpha@lab.test",
                    owner_display_name="Owner Alpha",
                    org_slug="alpha-org",
                    org_name="Alpha Group",
                    workspace_slug="alpha-ws",
                    workspace_title="Alpha Theory Workspace",
                    description="Private workspace Alpha",
                )
                beta = ga.bootstrap_workspace(
                    store,
                    owner_email="owner-beta@lab.test",
                    owner_display_name="Owner Beta",
                    org_slug="beta-org",
                    org_name="Beta Group",
                    workspace_slug="beta-ws",
                    workspace_title="Beta Analysis Workspace",
                    description="Private workspace Beta",
                )
                ws_alpha_id = alpha["workspace"]["id"]
                ws_beta_id = beta["workspace"]["id"]

            raw_secrets: list[str] = []

            with GroupAuthServer(oidc_provider=OIDC_PROVIDER, email_sender=capture_email) as server:
                # --- AC1: Email-code sign-in for Owner Alpha (HTTP never echoes plaintext code!) ---
                st, req_body, hdrs = _http_json(
                    server, "POST", "/api/group/v1/auth/email/request", body={"email": "owner-alpha@lab.test"}
                )
                assert st == 202
                assert "code" not in req_body
                assert hdrs.get("X-Request-Id")
                assert hdrs.get("Cache-Control") == "no-store"
                alpha_code = sent_codes["owner-alpha@lab.test"][-1]
                raw_secrets.append(alpha_code)

                st, alpha_login, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/email/verify",
                    body={"email": "owner-alpha@lab.test", "code": alpha_code},
                )
                assert st == 201
                owner_alpha_token = alpha_login["session_token"]
                raw_secrets.append(owner_alpha_token)

                # Code is strictly single-use!
                st, replay_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/email/verify",
                    body={"email": "owner-alpha@lab.test", "code": alpha_code},
                )
                assert st == 401
                assert replay_err["error"]["code"] == "auth.code_consumed"

                # --- AC1: OIDC sign-in for Owner Beta ---
                beta_id_token = _oidc_token("owner-beta@lab.test", "sub-owner-beta", "Owner Beta")
                st, beta_login, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/oidc/signin",
                    body={"id_token": beta_id_token, "nonce": "n1"},
                )
                assert st == 201
                owner_beta_token = beta_login["session_token"]
                raw_secrets.append(owner_beta_token)

                # --- AC4: Cross-workspace boundary between two synthetic workspaces ---
                st, alpha_meta, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=owner_alpha_token
                )
                assert st == 200 and alpha_meta["workspace"]["slug"] == "alpha-ws"
                st, cross_deny, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_beta_id}", token=owner_alpha_token
                )
                assert st == 403 and cross_deny["error"]["code"] == "membership.denied"

                st, beta_meta, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_beta_id}", token=owner_beta_token
                )
                assert st == 200 and beta_meta["workspace"]["slug"] == "beta-ws"
                st, beta_cross_deny, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=owner_beta_token
                )
                assert st == 403 and beta_cross_deny["error"]["code"] == "membership.denied"

                # --- AC3 & AC4: Uninvited identity cannot create a session via email-code OR OIDC ---
                st, _, _ = _http_json(
                    server, "POST", "/api/group/v1/auth/email/request", body={"email": "eve@outside.test"}
                )
                assert st == 202
                eve_code = sent_codes["eve@outside.test"][-1]
                raw_secrets.append(eve_code)
                st, eve_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/email/verify",
                    body={"email": "eve@outside.test", "code": eve_code, "workspace_id": ws_alpha_id},
                )
                assert st == 403 and eve_err["error"]["code"] == "auth.membership_required"

                eve_oidc = _oidc_token("eve@outside.test", "sub-eve", "Eve Outside")
                st, eve_oidc_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/oidc/signin",
                    body={"id_token": eve_oidc, "nonce": "n1", "workspace_id": ws_alpha_id},
                )
                assert st == 403 and eve_oidc_err["error"]["code"] == "auth.membership_required"

                # --- AC2a: Expired invitation is rejected ---
                st, exp_inv, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=owner_alpha_token,
                    body={"recipient_email": "late@lab.test", "role": "viewer", "ttl_seconds": 1},
                )
                assert st == 201
                raw_secrets.append(exp_inv["invitation_token"])
                time.sleep(1.15)
                st, exp_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/invitations/accept",
                    body={"invitation_token": exp_inv["invitation_token"], "email": "late@lab.test"},
                )
                assert st == 410 and exp_err["error"]["code"] == "invitation.expired"

                # --- AC2b: Wrong-recipient acceptance is rejected ---
                st, alice_inv, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=owner_alpha_token,
                    body={"recipient_email": "alice@lab.test", "role": "member", "ttl_seconds": 300},
                )
                assert st == 201
                alice_inv_token = alice_inv["invitation_token"]
                raw_secrets.append(alice_inv_token)

                st, wrong_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/invitations/accept",
                    body={"invitation_token": alice_inv_token, "email": "eve@outside.test"},
                )
                assert st == 403 and wrong_err["error"]["code"] == "invitation.wrong_recipient"

                # --- AC2c: Concurrent acceptance race -> EXACTLY ONE succeeds, 3 get invitation.consumed! ---
                barrier = Barrier(4)

                def race_accept(_: int) -> tuple[int, dict]:
                    barrier.wait(timeout=10)
                    code, payload, _ = _http_json(
                        server,
                        "POST",
                        "/api/group/v1/invitations/accept",
                        body={
                            "invitation_token": alice_inv_token,
                            "email": "alice@lab.test",
                            "display_name": "Alice Member",
                        },
                    )
                    return code, payload

                with ThreadPoolExecutor(max_workers=4) as pool:
                    race_results = list(pool.map(race_accept, range(4)))
                ok_races = [r for r in race_results if r[0] == 200]
                consumed_races = [
                    r for r in race_results if r[0] == 409 and r[1]["error"]["code"] == "invitation.consumed"
                ]
                assert len(ok_races) == 1
                assert len(consumed_races) == 3
                alice_user_id = ok_races[0][1]["user"]["id"]

                # Re-accepting a consumed invitation after the race also fails with invitation.consumed.
                st, again_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/invitations/accept",
                    body={"invitation_token": alice_inv_token, "email": "alice@lab.test"},
                )
                assert st == 409 and again_err["error"]["code"] == "invitation.consumed"

                # --- AC1 & AC3: Alice signs in via BOTH email-code (sess1) and OIDC (sess2) -> same stable user ID ---
                st, _, _ = _http_json(
                    server, "POST", "/api/group/v1/auth/email/request", body={"email": "alice@lab.test"}
                )
                assert st == 202
                alice_code = sent_codes["alice@lab.test"][-1]
                raw_secrets.append(alice_code)
                st, alice_sess1, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/email/verify",
                    body={"email": "alice@lab.test", "code": alice_code, "workspace_id": ws_alpha_id},
                )
                assert st == 201 and alice_sess1["user"]["id"] == alice_user_id
                alice_token_1 = alice_sess1["session_token"]
                alice_sess1_id = alice_sess1["session"]["id"]
                raw_secrets.append(alice_token_1)

                alice_oidc_tok = _oidc_token("alice@lab.test", "sub-alice-oidc", "Alice Member")
                st, alice_sess2, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/oidc/signin",
                    body={"id_token": alice_oidc_tok, "nonce": "n1"},
                )
                assert st == 201 and alice_sess2["user"]["id"] == alice_user_id
                alice_token_2 = alice_sess2["session_token"]
                raw_secrets.append(alice_token_2)

                # Alice (role=member) can read ws_alpha metadata, CANNOT read ws_beta, CANNOT invite, CANNOT read audit!
                st, ws_list, _ = _http_json(server, "GET", "/api/group/v1/workspaces", token=alice_token_1)
                assert st == 200 and [w["id"] for w in ws_list["workspaces"]] == [ws_alpha_id]
                st, ws_a, _ = _http_json(server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=alice_token_1)
                assert st == 200 and ws_a["workspace"]["role"] == "member"
                assert ws_a["members"] == []  # Non-admin does not receive full member roster.
                st, _, _ = _http_json(server, "GET", f"/api/group/v1/workspaces/{ws_beta_id}", token=alice_token_1)
                assert st == 403
                st, _, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=alice_token_1,
                    body={"recipient_email": "someone@lab.test", "role": "viewer"},
                )
                assert st == 403
                st, _, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}/audit", token=alice_token_1
                )
                assert st == 403

                # --- AC3: Revoke session_1 -> earlier session_1 IMMEDIATELY loses access while session_2 works! ---
                st, rev_res, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/sessions/{alice_sess1_id}/revoke",
                    token=owner_alpha_token,
                    body={"reason": "Rotating device credentials."},
                )
                assert st == 200 and rev_res["ok"] is True

                st, rev_err, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=alice_token_1
                )
                assert st == 401 and rev_err["error"]["code"] == "session.revoked"

                st, still_ok, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=alice_token_2
                )
                assert st == 200 and still_ok["workspace"]["id"] == ws_alpha_id

                # --- AC3: Revoke Alice's membership -> remaining session_2 IMMEDIATELY revoked & new login denied! ---
                st, mem_rev, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/members/{alice_user_id}/revoke",
                    token=owner_alpha_token,
                    body={"reason": "Completed pilot collaboration."},
                )
                assert st == 200 and mem_rev["revoked_sessions"] >= 1

                st, after_mem_err, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=alice_token_2
                )
                assert st == 401 and after_mem_err["error"]["code"] == "session.revoked"

                st, resign_err, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/auth/oidc/signin",
                    body={"id_token": alice_oidc_tok, "nonce": "n1", "workspace_id": ws_alpha_id},
                )
                assert st == 403 and resign_err["error"]["code"] == "auth.membership_required"

                # --- AC3: Immutable audit trail records sign-in, invitation, membership, and revocation events ---
                st, audit_resp, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}/audit?limit=200", token=owner_alpha_token
                )
                assert st == 200
                event_types = {ev["event_type"] for ev in audit_resp["events"]}
                for required_event in (
                    "workspace.created",
                    "auth.email_code_issued",
                    "auth.signin_succeeded",
                    "auth.signin_failed",
                    "invitation.created",
                    "invitation.accepted",
                    "invitation.rejected",
                    "membership.granted",
                    "membership.revoked",
                    "session.created",
                    "session.revoked",
                    "session.denied",
                ):
                    assert required_event in event_types, f"Missing audit event {required_event}"

                # Verify NO raw secret token or email code was leaked into any audit event!
                audit_blob = json.dumps(audit_resp["events"])
                for secret_val in raw_secrets:
                    assert secret_val not in audit_blob

                # --- AC1 & P3.2: Exercise admin & viewer roles too (all 4 roles tested end-to-end) ---
                st, admin_inv, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=owner_alpha_token,
                    body={"recipient_email": "admin@lab.test", "role": "admin", "ttl_seconds": 300},
                )
                assert st == 201
                st, admin_acc, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/invitations/accept",
                    body={"invitation_token": admin_inv["invitation_token"], "email": "admin@lab.test"},
                )
                assert st == 200 and admin_acc["membership"]["role"] == "admin"
                admin_oidc = _oidc_token("admin@lab.test", "sub-admin", "Admin User")
                st, admin_login, _ = _http_json(
                    server, "POST", "/api/group/v1/auth/oidc/signin", body={"id_token": admin_oidc, "nonce": "n1"}
                )
                assert st == 201
                admin_token = admin_login["session_token"]

                # Admin cannot invite owner (403), CAN invite viewer (201)!
                st, admin_owner_err, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=admin_token,
                    body={"recipient_email": "newowner@lab.test", "role": "owner"},
                )
                assert st == 403 and admin_owner_err["error"]["code"] == "permission.denied"
                st, viewer_inv, _ = _http_json(
                    server,
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha_id}/invitations",
                    token=admin_token,
                    body={"recipient_email": "viewer@lab.test", "role": "viewer"},
                )
                assert st == 201
                st, viewer_acc, _ = _http_json(
                    server,
                    "POST",
                    "/api/group/v1/invitations/accept",
                    body={"invitation_token": viewer_inv["invitation_token"], "email": "viewer@lab.test"},
                )
                assert st == 200 and viewer_acc["membership"]["role"] == "viewer"
                viewer_oidc = _oidc_token("viewer@lab.test", "sub-viewer", "Viewer User")
                st, viewer_login, _ = _http_json(
                    server, "POST", "/api/group/v1/auth/oidc/signin", body={"id_token": viewer_oidc, "nonce": "n1"}
                )
                assert st == 201
                st, viewer_meta, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha_id}", token=viewer_login["session_token"]
                )
                assert st == 200 and viewer_meta["workspace"]["role"] == "viewer"

            # --- AC1 & AC4: Existing local principal & original local project binding still work untouched! ---
            with Store() as store:
                local_user = store.local_user()
                assert local_user is not None and local_user["display_name"]
                target_doc = json.dumps(
                    {
                        "title": "Original local single-user claim",
                        "domain": "lean-core",
                        "sensitivity": "public",
                        "statement": "True",
                        "formal": {"lean": {"proposition": "True"}},
                    }
                ).encode("utf-8")
                preview = intake.preview_target(store, target_doc)
                frozen = intake.freeze_target(
                    store, target_doc, preview["target_sha256"], local_user["display_name"], "Local path unchanged."
                )
                assert frozen["id"]
