# SPDX-License-Identifier: Apache-2.0
"""Disposable PostgreSQL 18 + HTTP tests for forced RLS workspace isolation and permissions (#451).

Exercises all 4 acceptance criteria:
1. Forced RLS (ENABLE + FORCE ROW LEVEL SECURITY) and transaction-local verified SET LOCAL context
   under the actual application role (rm_human) for direct SQL, joins, graph, and history reads.
2. Role + audience permission enforcement (view / contribute / review) across keyset pagination,
   direct IDs, proof dependencies, attachments, Work items, reviews, and workspace events against
   an uninvited identity, a second workspace, and a recently revoked session.
3. Strictly read-only single-project PostgreSQL database import verifying counts, frozen versions,
   and immutable digests while keeping the previous single-project local path operational.
4. Denied mutations & retried revoked operations preserve persisted history, plus index-based
   EXPLAIN (FORMAT JSON) plans verified at 100 synthetic workspaces.
"""

from __future__ import annotations

import base64
from hashlib import sha256
import http.client
import json
import os
import time
from typing import Any
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import DatabaseOperationError, Store, bind_workspace
from research_multiplier.workbench.group_server import GroupAuthServer
from research_multiplier.workflows import group_auth as ga, group_isolation as gi, intake
from tests._native_db import disposable_database, disposable_project_logins, project_logins


pytestmark = pytest.mark.postgres

OIDC_SECRET = b"synthetic-rls-oidc-hs256-secret!"
OIDC_PROVIDER = ga.OidcProviderConfig(
    issuer="https://idp.rls.test",
    audience="trellin-rls-pilot",
    hs256_secret=OIDC_SECRET,
)

RLS_PROTECTED_TABLES = (
    "group_claims",
    "group_proof_dependencies",
    "group_attachments",
    "group_work_items",
    "group_reviews",
    "group_workspace_events",
    "group_workspace_imports",
)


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
        conn.request(method, path, body=raw if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def _oidc_signin(server: GroupAuthServer, email: str, sub: str, name: str) -> dict[str, Any]:
    now = int(time.time())
    tok = ga.create_hs256_id_token(
        {
            "iss": OIDC_PROVIDER.issuer,
            "aud": OIDC_PROVIDER.audience,
            "sub": sub,
            "email": email,
            "email_verified": True,
            "name": name,
            "nonce": "rls-n1",
            "iat": now - 5,
            "exp": now + 600,
        },
        OIDC_SECRET,
    )
    st, payload = _http_json(
        server, "POST", "/api/group/v1/auth/oidc/signin", body={"id_token": tok, "nonce": "rls-n1"}
    )
    assert st == 201, payload
    return payload


def _invite_and_signin(
    server: GroupAuthServer,
    owner_token: str,
    workspace_id: str,
    email: str,
    role: str,
    sub: str,
    name: str,
) -> dict[str, Any]:
    st, inv = _http_json(
        server,
        "POST",
        f"/api/group/v1/workspaces/{workspace_id}/invitations",
        token=owner_token,
        body={"recipient_email": email, "role": role, "ttl_seconds": 300},
    )
    assert st == 201, inv
    st, acc = _http_json(
        server,
        "POST",
        "/api/group/v1/invitations/accept",
        body={"invitation_token": inv["invitation_token"], "email": email, "display_name": name},
    )
    assert st == 200, acc
    return _oidc_signin(server, email, sub, name)


def _collect_plan_nodes(plan: dict[str, Any]) -> list[tuple[str, str | None]]:
    nodes: list[tuple[str, str | None]] = [(str(plan.get("Node Type")), plan.get("Relation Name"))]
    for child in plan.get("Plans") or []:
        nodes.extend(_collect_plan_nodes(child))
    return nodes


def _set_env(monkeypatch: pytest.MonkeyPatch, logins: dict[str, str], xdg: str) -> None:
    for name in tuple(os.environ):
        if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
            monkeypatch.delenv(name)
    for name, value in logins.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("XDG_CONFIG_HOME", xdg)


def test_migration_0101_to_0102_enables_forced_rls_on_every_workspace_table():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0101")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.group_claims')").fetchone() == (None,)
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
                (list(RLS_PROTECTED_TABLES),),
            ).fetchall()
            assert len(rows) == len(RLS_PROTECTED_TABLES)
            for relname, rls_on, force_rls in rows:
                assert rls_on is True, f"{relname} missing ENABLE ROW LEVEL SECURITY"
                assert force_rls is True, f"{relname} missing FORCE ROW LEVEL SECURITY"


def test_forced_rls_direct_sql_http_permissions_revocation_and_history_preservation(tmp_path, monkeypatch):
    with disposable_project_logins() as logins:
        _set_env(monkeypatch, logins, str(tmp_path / "xdg-group"))

        with Store() as store:
            alpha = ga.bootstrap_workspace(
                store,
                owner_email="owner-a@rls.test",
                owner_display_name="Owner Alpha",
                org_slug="rls-alpha-org",
                org_name="Alpha Lab",
                workspace_slug="rls-alpha",
                workspace_title="Alpha Isolation Workspace",
            )
            beta = ga.bootstrap_workspace(
                store,
                owner_email="owner-b@rls.test",
                owner_display_name="Owner Beta",
                org_slug="rls-beta-org",
                org_name="Beta Lab",
                workspace_slug="rls-beta",
                workspace_title="Beta Isolation Workspace",
            )
            ws_alpha = alpha["workspace"]["id"]
            ws_beta = beta["workspace"]["id"]

        with GroupAuthServer(oidc_provider=OIDC_PROVIDER) as server:
            owner_a = _oidc_signin(server, "owner-a@rls.test", "sub-owner-a", "Owner Alpha")
            owner_b = _oidc_signin(server, "owner-b@rls.test", "sub-owner-b", "Owner Beta")
            admin_a = _invite_and_signin(
                server, owner_a["session_token"], ws_alpha, "admin-a@rls.test", "admin", "sub-admin-a", "Admin Alpha"
            )
            alice = _invite_and_signin(
                server, owner_a["session_token"], ws_alpha, "alice@rls.test", "member", "sub-alice", "Alice Member"
            )
            bob = _invite_and_signin(
                server, owner_a["session_token"], ws_alpha, "bob@rls.test", "member", "sub-bob", "Bob Member"
            )
            viewer_a = _invite_and_signin(
                server, owner_a["session_token"], ws_alpha, "viewer-a@rls.test", "viewer", "sub-viewer-a", "Viewer A"
            )

            tok_owner_a = owner_a["session_token"]
            tok_owner_b = owner_b["session_token"]
            tok_admin_a = admin_a["session_token"]
            tok_alice = alice["session_token"]
            tok_bob = bob["session_token"]
            tok_viewer = viewer_a["session_token"]
            uninvited_tok = "tok_uninvited_never_existed_000000000000"

            # Seed ws_alpha with claims of ALL THREE audiences (workspace, reviewers, private) + beta claim.
            st, c_ws_1 = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                token=tok_owner_a,
                body={
                    "title": "Alpha Workspace Lemma 1",
                    "domain": "lean-core",
                    "statement": "forall n, n = n",
                    "audience": "workspace",
                },
            )
            assert st == 201, c_ws_1
            st, c_ws_2 = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                token=tok_alice,
                body={
                    "title": "Alpha Workspace Theorem 2",
                    "domain": "lean-core",
                    "statement": "forall a b, a + b = b + a",
                    "audience": "workspace",
                },
            )
            assert st == 201, c_ws_2
            st, c_rev = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                token=tok_alice,
                body={
                    "title": "Alpha Reviewers-Only Draft",
                    "domain": "lean-core",
                    "statement": "reviewers audience proof draft",
                    "audience": "reviewers",
                },
            )
            assert st == 201, c_rev
            st, c_priv = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                token=tok_alice,
                body={
                    "title": "Alice Private Working Note",
                    "domain": "lean-core",
                    "statement": "private audience hypothesis",
                    "audience": "private",
                },
            )
            assert st == 201, c_priv
            st, c_beta = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_beta}/claims",
                token=tok_owner_b,
                body={
                    "title": "Beta Secret Theorem",
                    "domain": "lean-core",
                    "statement": "secret beta theorem statement",
                    "audience": "workspace",
                },
            )
            assert st == 201, c_beta

            # Seed proof dependencies, attachments, Work items, and reviews across audiences.
            dep_sha = sha256(b"dep-alpha-1").hexdigest()
            st, dep_ws = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_2['id']}/dependencies",
                token=tok_alice,
                body={
                    "target_claim_id": c_ws_1["id"],
                    "dependency_key": "lemma:reflexivity",
                    "dependency_sha256": dep_sha,
                    "relation": "lemma_use",
                    "audience": "workspace",
                },
            )
            assert st == 201, dep_ws
            st, dep_priv = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_2['id']}/dependencies",
                token=tok_alice,
                body={
                    "dependency_key": "private:scratch-lemma",
                    "dependency_sha256": sha256(b"dep-priv").hexdigest(),
                    "relation": "basis_premise",
                    "audience": "private",
                },
            )
            assert st == 201, dep_priv
            st, att_ws = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/attachments",
                token=tok_alice,
                body={
                    "claim_id": c_ws_2["id"],
                    "filename": "proof-log.txt",
                    "media_type": "text/plain",
                    "content_text": "verified witness payload",
                    "audience": "workspace",
                },
            )
            assert st == 201, att_ws
            st, att_priv = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/attachments",
                token=tok_alice,
                body={
                    "claim_id": c_priv["id"],
                    "filename": "private-notes.txt",
                    "media_type": "text/plain",
                    "content_text": "alice private scratch",
                    "audience": "private",
                },
            )
            assert st == 201, att_priv
            st, work_ws = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/work",
                token=tok_alice,
                body={
                    "claim_id": c_ws_2["id"],
                    "title": "Check commutativity witness",
                    "question": "Does the witness discharge all subgoals?",
                    "deliverable": "Verified Lean proof artifact",
                    "audience": "workspace",
                },
            )
            assert st == 201, work_ws
            st, work_rev = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/work",
                token=tok_alice,
                body={
                    "claim_id": c_rev["id"],
                    "title": "Reviewer verification checklist",
                    "question": "Check boundary assumptions before release.",
                    "deliverable": "Signed review summary",
                    "audience": "reviewers",
                },
            )
            assert st == 201, work_rev

            # Reviews: admin & owner SUCCEED; member & viewer DENIED (403)!
            st, rev_ok = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/reviews",
                token=tok_admin_a,
                body={
                    "claim_id": c_ws_2["id"],
                    "work_item_id": work_ws["id"],
                    "decision": "approve",
                    "reason": "Checked witness against claim contract.",
                    "evidence_sha256": att_ws["content_sha256"],
                    "audience": "workspace",
                },
            )
            assert st == 201, rev_ok
            st, rev_reviewers = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/reviews",
                token=tok_owner_a,
                body={
                    "claim_id": c_rev["id"],
                    "decision": "return",
                    "reason": "Internal reviewer comment before sharing.",
                    "evidence_sha256": c_rev["contract_sha256"],
                    "audience": "reviewers",
                },
            )
            assert st == 201, rev_reviewers

            # --- AC2: Keyset pagination respects workspace isolation + audience filtering ---
            st, p1 = _http_json(server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=2", token=tok_owner_a)
            assert st == 200 and len(p1["items"]) == 2 and p1["next_cursor"]
            st, p2 = _http_json(
                server,
                "GET",
                f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=2&cursor={p1['next_cursor']}",
                token=tok_owner_a,
            )
            assert st == 200
            owner_claim_ids = {item["id"] for item in [*p1["items"], *p2["items"]]}
            assert owner_claim_ids == {c_ws_1["id"], c_ws_2["id"], c_rev["id"], c_priv["id"]}
            assert c_beta["id"] not in owner_claim_ids

            # Admin sees workspace + reviewers (NOT Alice's private claim!)
            st, admin_claims = _http_json(
                server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=20", token=tok_admin_a
            )
            assert st == 200
            assert {i["id"] for i in admin_claims["items"]} == {c_ws_1["id"], c_ws_2["id"], c_rev["id"]}
            st, _ = _http_json(
                server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_priv['id']}", token=tok_admin_a
            )
            assert st == 404

            # Alice (author) sees her own private + reviewers + workspace claims!
            st, alice_claims = _http_json(
                server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=20", token=tok_alice
            )
            assert st == 200
            assert {i["id"] for i in alice_claims["items"]} == {c_ws_1["id"], c_ws_2["id"], c_rev["id"], c_priv["id"]}

            # Bob (non-author member) & Viewer see ONLY workspace audience across claims, deps, attachments, work, reviews, events!
            for restricted_tok in (tok_bob, tok_viewer):
                st, r_claims = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=20", token=restricted_tok
                )
                assert st == 200 and {i["id"] for i in r_claims["items"]} == {c_ws_1["id"], c_ws_2["id"]}
                # Direct IDs for private & reviewers return 404 (RLS hides row existence!)
                st, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_priv['id']}", token=restricted_tok
                )
                assert st == 404
                st, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_rev['id']}", token=restricted_tok
                )
                assert st == 404
                st, r_deps = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_2['id']}/dependencies",
                    token=restricted_tok,
                )
                assert st == 200 and [d["id"] for d in r_deps["items"]] == [dep_ws["id"]]
                st, r_att = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_alpha}/attachments/{att_ws['id']}",
                    token=restricted_tok,
                )
                assert st == 200 and base64.b64decode(r_att["content_b64"]) == b"verified witness payload"
                st, _ = _http_json(
                    server,
                    "GET",
                    f"/api/group/v1/workspaces/{ws_alpha}/attachments/{att_priv['id']}",
                    token=restricted_tok,
                )
                assert st == 404
                st, r_work = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/work", token=restricted_tok
                )
                assert st == 200 and [w["id"] for w in r_work["items"]] == [work_ws["id"]]
                st, _ = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/work/{work_rev['id']}", token=restricted_tok
                )
                assert st == 404
                st, r_revs = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/reviews", token=restricted_tok
                )
                assert st == 200 and [r["id"] for r in r_revs["items"]] == [rev_ok["id"]]
                st, r_events = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/events", token=restricted_tok
                )
                assert st == 200 and all(ev["audience"] == "workspace" for ev in r_events["items"])

            # --- AC2: Uninvited identity & second workspace (owner_beta) denied on EVERY resource ---
            for path in (
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_1['id']}",
                f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_2['id']}/dependencies",
                f"/api/group/v1/workspaces/{ws_alpha}/attachments/{att_ws['id']}",
                f"/api/group/v1/workspaces/{ws_alpha}/work",
                f"/api/group/v1/workspaces/{ws_alpha}/work/{work_ws['id']}",
                f"/api/group/v1/workspaces/{ws_alpha}/reviews",
                f"/api/group/v1/workspaces/{ws_alpha}/events",
            ):
                st_uninv, _ = _http_json(server, "GET", path, token=uninvited_tok)
                assert st_uninv == 401
                st_beta, _ = _http_json(server, "GET", path, token=tok_owner_b)
                assert st_beta == 403

            # Cross-workspace direct-ID fishing (owner_beta asks for ws_alpha's claim/attachment/work IDs under ws_beta): 404!
            for cross_path in (
                f"/api/group/v1/workspaces/{ws_beta}/claims/{c_ws_1['id']}",
                f"/api/group/v1/workspaces/{ws_beta}/attachments/{att_ws['id']}",
                f"/api/group/v1/workspaces/{ws_beta}/work/{work_ws['id']}",
            ):
                st_cross, _ = _http_json(server, "GET", cross_path, token=tok_owner_b)
                assert st_cross == 404

            # --- AC4: Snapshot persisted counts & event history before denied mutations + revoked retries ---
            def _history_snapshot() -> dict[str, int]:
                st_e, ev_resp = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/events?limit=200", token=tok_owner_a
                )
                assert st_e == 200
                st_c, cl_resp = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/claims?limit=100", token=tok_owner_a
                )
                assert st_c == 200
                st_w, wk_resp = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/work?limit=100", token=tok_owner_a
                )
                assert st_w == 200
                st_r, rv_resp = _http_json(
                    server, "GET", f"/api/group/v1/workspaces/{ws_alpha}/reviews", token=tok_owner_a
                )
                assert st_r == 200
                return {
                    "claims": len(cl_resp["items"]),
                    "work": len(wk_resp["items"]),
                    "reviews": len(rv_resp["items"]),
                    "events": len(ev_resp["items"]),
                    "cursor": ev_resp["cursor"],
                }

            before_denied = _history_snapshot()

            # Viewer cannot contribute (403 on claims, dependencies, attachments, work, reviews)
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims",
                token=tok_viewer,
                body={"title": "Denied", "domain": "lean-core", "statement": "nope"},
            )
            assert st == 403
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_1['id']}/dependencies",
                token=tok_viewer,
                body={"dependency_key": "x", "dependency_sha256": dep_sha},
            )
            assert st == 403
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/attachments",
                token=tok_viewer,
                body={"filename": "x.txt", "content_text": "nope"},
            )
            assert st == 403
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/work",
                token=tok_viewer,
                body={"title": "Denied", "question": "Q", "deliverable": "D"},
            )
            assert st == 403
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/reviews",
                token=tok_viewer,
                body={
                    "claim_id": c_ws_1["id"],
                    "decision": "approve",
                    "reason": "viewer cannot review",
                    "evidence_sha256": dep_sha,
                },
            )
            assert st == 403

            # Member (Alice) cannot review (403)!
            st, _ = _http_json(
                server,
                "POST",
                f"/api/group/v1/workspaces/{ws_alpha}/reviews",
                token=tok_alice,
                body={
                    "claim_id": c_ws_1["id"],
                    "decision": "approve",
                    "reason": "member cannot review",
                    "evidence_sha256": dep_sha,
                },
            )
            assert st == 403

            # Revoke Bob's session -> retried reads & writes immediately fail with 401 session.revoked!
            st, rev_bob = _http_json(
                server,
                "POST",
                f"/api/group/v1/sessions/{bob['session']['id']}/revoke",
                token=tok_owner_a,
                body={"reason": "Testing immediate RLS session revocation."},
            )
            assert st == 200 and rev_bob["ok"] is True

            for method, path, payload in (
                ("GET", f"/api/group/v1/workspaces/{ws_alpha}/claims", None),
                ("GET", f"/api/group/v1/workspaces/{ws_alpha}/claims/{c_ws_1['id']}", None),
                ("GET", f"/api/group/v1/workspaces/{ws_alpha}/events", None),
                (
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha}/claims",
                    {"title": "Revoked Write", "domain": "lean-core", "statement": "must fail"},
                ),
                (
                    "POST",
                    f"/api/group/v1/workspaces/{ws_alpha}/work",
                    {"title": "Revoked Work", "question": "Q", "deliverable": "D"},
                ),
            ):
                st_r, err_r = _http_json(server, method, path, token=tok_bob, body=payload)
                assert st_r == 401 and err_r["error"]["code"] == "session.revoked"

            # Persisted history & row counts are 100% unchanged after every denied mutation & revoked retry!
            assert _history_snapshot() == before_denied

        # --- AC1: Direct SQL, joins, graph, history reads & spoofed SET LOCAL under actual rm_human role ---
        with Store() as store:
            # 1a. Raw spoofed SET LOCAL rm.ctx_workspace_id WITHOUT valid session token -> 0 rows!
            def _spoof_ws_only() -> dict[str, int]:
                store.query("human", "SELECT set_config('rm.ctx_workspace_id', %s, true)", ws_alpha)
                store.query("human", "SELECT set_config('rm.ctx_token_sha256', %s, true)", "0" * 64)
                return {
                    "claims": store.query("human", "SELECT count(*) AS n FROM rm.group_claims")[0]["n"],
                    "deps": store.query("human", "SELECT count(*) AS n FROM rm.group_proof_dependencies")[0]["n"],
                    "attachments": store.query("human", "SELECT count(*) AS n FROM rm.group_attachments")[0]["n"],
                    "work": store.query("human", "SELECT count(*) AS n FROM rm.group_work_items")[0]["n"],
                    "reviews": store.query("human", "SELECT count(*) AS n FROM rm.group_reviews")[0]["n"],
                    "events": store.query("human", "SELECT count(*) AS n FROM rm.group_workspace_events")[0]["n"],
                }

            assert store.transaction("human", _spoof_ws_only) == {
                "claims": 0,
                "deps": 0,
                "attachments": 0,
                "work": 0,
                "reviews": 0,
                "events": 0,
            }

            # 1b. Verified SET LOCAL context for Owner Alpha: direct SQL join, graph & history reads see ONLY ws_alpha!
            def _direct_sql_reads() -> dict[str, Any]:
                token_hash = ga.hash_secret("session", tok_owner_a)
                [ctx] = store.query(
                    "human", "SELECT rm.group_enter_workspace_context(%s, %s) AS ctx", token_hash, UUID(ws_alpha)
                )
                assert ctx["ctx"]["ok"] is True
                # Direct SQL without WHERE workspace_id: RLS filters out ws_beta automatically!
                direct_claims = store.query("human", "SELECT id::text, workspace_id::text FROM rm.group_claims")
                join_graph = store.query(
                    "human",
                    """
                    SELECT src.id::text AS src_id, tgt.id::text AS tgt_id, d.relation, a.filename
                    FROM rm.group_proof_dependencies d
                    JOIN rm.group_claims src ON src.id = d.source_claim_id
                    LEFT JOIN rm.group_claims tgt ON tgt.id = d.target_claim_id
                    LEFT JOIN rm.group_attachments a ON a.claim_id = src.id
                    ORDER BY d.id
                    """,
                )
                history = store.query(
                    "human",
                    """
                    SELECT r.decision, e.event_type
                    FROM rm.group_reviews r
                    JOIN rm.group_workspace_events e ON e.resource_id = r.id
                    ORDER BY e.seq
                    """,
                )
                return {"claims": direct_claims, "join_graph": join_graph, "history": history}

            direct_res = store.transaction("human", _direct_sql_reads)
            assert all(r["workspace_id"] == ws_alpha for r in direct_res["claims"])
            assert len(direct_res["claims"]) == 4
            assert any(r["src_id"] == c_ws_2["id"] and r["tgt_id"] == c_ws_1["id"] for r in direct_res["join_graph"])
            assert len(direct_res["history"]) == 2

            # 1c. Transaction-local SET LOCAL automatically clears on the very next transaction (pool safety)!
            def _after_commit_no_context() -> int:
                return store.query("human", "SELECT count(*) AS n FROM rm.group_claims")[0]["n"]

            assert store.transaction("human", _after_commit_no_context) == 0

            # 1d. Viewer calling group_append_resource_event OR direct UPDATE/DELETE under rm_human -> 42501!
            def _viewer_event_abuse() -> None:
                token_hash = ga.hash_secret("session", tok_viewer)
                [ctx] = store.query(
                    "human", "SELECT rm.group_enter_workspace_context(%s, %s) AS ctx", token_hash, UUID(ws_alpha)
                )
                assert ctx["ctx"]["ok"] is True
                store.query(
                    "human",
                    "SELECT rm.group_append_resource_event(%s, 'claim.created', 'claim', %s, 'workspace', %s, '{}'::jsonb)",
                    UUID(ws_alpha),
                    uuid4(),
                    UUID(viewer_a["user"]["id"]),
                )

            with pytest.raises(DatabaseOperationError) as exc_ev:
                store.transaction("human", _viewer_event_abuse)
            assert exc_ev.value.state == "42501"

            def _direct_delete_attempt() -> None:
                token_hash = ga.hash_secret("session", tok_owner_a)
                store.query("human", "SELECT rm.group_enter_workspace_context(%s, %s)", token_hash, UUID(ws_alpha))
                store.query("human", "DELETE FROM rm.group_reviews")

            with pytest.raises(DatabaseOperationError) as exc_del:
                store.transaction("human", _direct_delete_attempt)
            assert exc_del.value.state == "42501"


def test_readonly_single_project_import_preserves_digests_and_original_local_path(tmp_path, monkeypatch):
    import psycopg

    # 1. Build a real single-project disposable PostgreSQL database + local project path.
    with disposable_database() as src_dsn, disposable_database() as dst_dsn:
        upgrade(src_dsn)
        upgrade(dst_dsn)
        with project_logins(src_dsn) as src_logins, project_logins(dst_dsn) as dst_logins:
            local_project_path = paths.initialize_workspace(tmp_path / "previous-single-project")
            _set_env(monkeypatch, src_logins, str(tmp_path / "xdg-src"))
            with paths.use_workspace(local_project_path, strict=True):
                bind_workspace(local_project_path)
                with Store() as src_store:
                    local_user = src_store.local_user()
                    assert local_user is not None
                    actor = local_user["display_name"]

                    def _freeze_with_basis(title: str, stmt: str, premise: str) -> dict[str, Any]:
                        doc = json.dumps(
                            {
                                "title": title,
                                "domain": "lean-core",
                                "sensitivity": "public",
                                "statement": stmt,
                                "formal": {"lean": {"proposition": stmt}},
                            }
                        ).encode("utf-8")
                        pv = intake.preview_target(src_store, doc)
                        fz = intake.freeze_target(src_store, doc, pv["target_sha256"], actor, f"Freeze {title}.")
                        basis_doc = json.dumps(
                            {
                                "items": [
                                    {
                                        "kind": "hypothesis",
                                        "natural": premise,
                                        "formal": {"lean": {"proposition": "True"}},
                                    }
                                ]
                            }
                        ).encode("utf-8")
                        dr = intake.draft(src_store, basis_doc, target_id=fz["id"])
                        intake.confirm(
                            src_store,
                            dr["id"],
                            dr["intake_sha256"],
                            {"i1": {"action": "accept", "reason": "Accept frozen basis premise."}},
                            actor,
                            "Confirm basis.",
                        )
                        return intake.target(src_store, fz["id"])

                    t1 = _freeze_with_basis("Single Project Base Lemma", "True ∨ False", "Trusted premise P1")
                    t2 = _freeze_with_basis("Single Project Main Theorem", "True ∧ True", "Trusted premise P2")

                    # Add a claim dependency edge, an evidence receipt, and a human approve decision in source DB!
                    c1_id = UUID(str(t1["claim_id"]))
                    c2_id = UUID(str(t2["claim_id"]))
                    art_sha = sha256(b"single-project-verified-certificate").hexdigest()
                    rev_sha = sha256(b"single-project-verifier-rev").hexdigest()
                    with psycopg.connect(src_dsn, autocommit=True) as owner_conn:
                        c1_sha = owner_conn.execute(
                            "SELECT contract_sha256 FROM rm.claims WHERE id = %s", (c1_id,)
                        ).fetchone()[0]
                        c2_sha = owner_conn.execute(
                            "SELECT contract_sha256 FROM rm.claims WHERE id = %s", (c2_id,)
                        ).fetchone()[0]
                        basis_rows = owner_conn.execute(
                            """
                            SELECT fv.version_sha256
                            FROM rm.packet_basis_items b
                            JOIN rm.formal_item_versions fv ON fv.id = b.version_id
                            """
                        ).fetchall()
                        basis_shas = {r[0] for r in basis_rows}
                        expected_dep_count = len(basis_rows) + 1  # basis versions + 1 claim edge
                        assert len(basis_shas) >= 1
                        owner_conn.execute(
                            "INSERT INTO rm.claim_edges (source_id, target_id, kind) VALUES (%s, %s, 'depends_on')",
                            (c2_id, c1_id),
                        )
                        job_id = owner_conn.execute(
                            """
                            INSERT INTO rm.jobs (
                                claim_id, contract_sha256, kind, payload, budget, status,
                                lease_generation, lease_owner, lease_until
                            )
                            VALUES (
                                %s, %s, 'small_case', '{}'::jsonb, '{}'::jsonb, 'running',
                                1, 'local-worker', now() + interval '1 hour'
                            )
                            RETURNING id
                            """,
                            (c2_id, c2_sha),
                        ).fetchone()[0]
                        attempt_id = owner_conn.execute(
                            """
                            INSERT INTO rm.attempts (
                                job_id, claim_id, contract_sha256, lease_generation, submitted_by, lease_owner,
                                submission_sha256, role, context_sha256, harness_version, finding,
                                artifact_uri, artifact_sha256
                            ) VALUES (%s, %s, %s, 1, 'rm_agent', 'local-worker', %s, 'small_case', %s, '1.0', 'numeric_observation',
                                      'artifact://single-project-cert', %s)
                            RETURNING id
                            """,
                            (job_id, c2_id, c2_sha, art_sha, rev_sha, art_sha),
                        ).fetchone()[0]
                        ev_id = owner_conn.execute(
                            """
                            INSERT INTO rm.evidence (
                                claim_id, contract_sha256, attempt_id, kind, verdict, diff_status, audit_mode,
                                artifact_uri, artifact_sha256, verifier_name, verifier_version,
                                code_revision, environment_sha256, result
                            ) VALUES (%s, %s, %s, 'numeric', 'inconclusive', 'undetermined', 'none',
                                      'artifact://single-project-cert', %s, 'exact-checker', '1',
                                      %s, %s, '{"verified_bound": 2}'::jsonb)
                            RETURNING id
                            """,
                            (c2_id, c2_sha, attempt_id, art_sha, rev_sha, rev_sha),
                        ).fetchone()[0]
                    src_store.query(
                        "human", "SELECT rm.review_evidence(%s, 'return', %s, %s)", ev_id, actor, "Needs formal proof."
                    )

            def _snapshot_source_db() -> str:
                with psycopg.connect(src_dsn) as conn:
                    claims = conn.execute(
                        "SELECT id::text, contract_sha256, status::text FROM rm.claims ORDER BY id"
                    ).fetchall()
                    edges = conn.execute(
                        "SELECT source_id::text, target_id::text, kind::text FROM rm.claim_edges ORDER BY 1,2,3"
                    ).fetchall()
                    evs = conn.execute("SELECT id::text, artifact_sha256 FROM rm.evidence ORDER BY id").fetchall()
                    decs = conn.execute("SELECT id::text, action, reason FROM rm.decisions ORDER BY id").fetchall()
                    return sha256(json.dumps([claims, edges, evs, decs], sort_keys=True).encode()).hexdigest()

            source_digest_before = _snapshot_source_db()

            # 2. Switch to target group DB, bootstrap workspaces, and run read-only import.
            _set_env(monkeypatch, dst_logins, str(tmp_path / "xdg-dst"))
            with Store() as dst_store:
                alpha = ga.bootstrap_workspace(
                    dst_store,
                    owner_email="imp-owner@rls.test",
                    owner_display_name="Import Owner",
                    org_slug="imp-org",
                    org_name="Import Org",
                    workspace_slug="imp-alpha",
                    workspace_title="Imported Workspace Alpha",
                )
                beta = ga.bootstrap_workspace(
                    dst_store,
                    owner_email="imp-beta@rls.test",
                    owner_display_name="Beta Owner",
                    org_slug="imp-beta-org",
                    org_name="Beta Org",
                    workspace_slug="imp-beta",
                    workspace_title="Isolated Workspace Beta",
                )
                ws_alpha = alpha["workspace"]["id"]
                ws_beta = beta["workspace"]["id"]

                # Issue sessions for owner, member, and beta owner.
                owner_code = ga.request_email_code(dst_store, email="imp-owner@rls.test")["code"]
                owner_tok = ga.verify_email_code_signin(dst_store, email="imp-owner@rls.test", code=owner_code)[
                    "session_token"
                ]
                beta_code = ga.request_email_code(dst_store, email="imp-beta@rls.test")["code"]
                beta_tok = ga.verify_email_code_signin(dst_store, email="imp-beta@rls.test", code=beta_code)[
                    "session_token"
                ]

                inv = ga.create_invitation(
                    dst_store,
                    actor_session_token=owner_tok,
                    workspace_id=ws_alpha,
                    recipient_email="imp-member@rls.test",
                    role="member",
                )
                ga.accept_invitation(
                    dst_store, invitation_token=inv["invitation_token"], recipient_email="imp-member@rls.test"
                )
                mem_code = ga.request_email_code(dst_store, email="imp-member@rls.test")["code"]
                mem_tok = ga.verify_email_code_signin(dst_store, email="imp-member@rls.test", code=mem_code)[
                    "session_token"
                ]

                # Member cannot import (owner/admin only)!
                with pytest.raises(ga.GroupAuthError) as exc_mem:
                    gi.import_single_project_database(
                        dst_store,
                        source_dsn=src_dsn,
                        actor_session_token=mem_tok,
                        target_workspace_id=ws_alpha,
                    )
                assert exc_mem.value.code == "permission.denied"

                # Owner runs read-only import and verifies exact counts & immutable digests!
                receipt = gi.import_single_project_database(
                    dst_store,
                    source_dsn=src_dsn,
                    actor_session_token=owner_tok,
                    target_workspace_id=ws_alpha,
                )
                assert receipt["verified"] is True
                assert receipt["claim_count"] == 2
                assert receipt["dependency_count"] == expected_dep_count
                assert receipt["attachment_count"] == 1
                assert receipt["review_count"] == 1
                assert len(receipt["manifest_sha256"]) == 64

                # Verify imported frozen claims, frozen basis versions, edges, and reviews exist in ws_alpha only!
                alpha_claims = gi.list_claims(dst_store, session_token=owner_tok, workspace_id=ws_alpha)["items"]
                assert len(alpha_claims) == 2
                assert {c["contract_sha256"] for c in alpha_claims} == {c1_sha, c2_sha}
                imported_c2 = next(c for c in alpha_claims if c["source_claim_id"] == str(c2_id))
                deps = gi.list_proof_dependencies(
                    dst_store, session_token=owner_tok, workspace_id=ws_alpha, claim_id=imported_c2["id"]
                )
                dep_digests = {d["dependency_sha256"] for d in deps}
                assert c1_sha in dep_digests
                assert dep_digests & basis_shas
                revs = gi.list_reviews(
                    dst_store, session_token=owner_tok, workspace_id=ws_alpha, claim_id=imported_c2["id"]
                )
                assert len(revs) == 1 and revs[0]["decision"] == "return" and revs[0]["evidence_sha256"] == art_sha
                assert gi.list_claims(dst_store, session_token=beta_tok, workspace_id=ws_beta)["items"] == []

            # 3. Verify source single-project DB is 100% untouched AND opens through its original local path!
            assert _snapshot_source_db() == source_digest_before
            _set_env(monkeypatch, src_logins, str(tmp_path / "xdg-src"))
            with paths.use_workspace(local_project_path, strict=True):
                assert paths.active_workspace() == local_project_path
                with Store() as src_store:
                    doc3 = json.dumps(
                        {
                            "title": "Post-Import Local Claim",
                            "domain": "lean-core",
                            "sensitivity": "public",
                            "statement": "1 + 1 = 2",
                            "formal": {"lean": {"proposition": "1 + 1 = 2"}},
                        }
                    ).encode("utf-8")
                    p3 = intake.preview_target(src_store, doc3)
                    c3 = intake.freeze_target(
                        src_store,
                        doc3,
                        p3["target_sha256"],
                        src_store.local_user()["display_name"],
                        "Local path intact.",
                    )
                    assert c3["id"]


def test_workspace_scale_100_workspaces_uses_index_based_plans_under_rm_human(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins:
            _set_env(monkeypatch, logins, str(tmp_path / "xdg-scale"))

            # Seed 100 synthetic workspaces x 15 claims, 10 work items, 15 events = 4,000 workspace-scoped rows.
            with psycopg.connect(dsn, autocommit=True) as owner_conn:
                user_id = owner_conn.execute(
                    "INSERT INTO rm.group_users (email, display_name) VALUES ('scale-owner@rls.test', 'Scale Owner') RETURNING id"
                ).fetchone()[0]
                org_id = owner_conn.execute(
                    "INSERT INTO rm.group_organizations (slug, name, created_by) VALUES ('scale-org', 'Scale Org', %s) RETURNING id",
                    (user_id,),
                ).fetchone()[0]

                ws_ids: list[UUID] = []
                dummy_sha = "a" * 64
                for i in range(100):
                    ws_id = owner_conn.execute(
                        """
                        INSERT INTO rm.group_workspaces (org_id, slug, title, created_by)
                        VALUES (%s, %s, %s, %s) RETURNING id
                        """,
                        (org_id, f"ws-{i:03d}", f"Synthetic Workspace {i:03d}", user_id),
                    ).fetchone()[0]
                    ws_ids.append(ws_id)
                    owner_conn.execute(
                        "INSERT INTO rm.group_memberships (workspace_id, user_id, role, granted_by) VALUES (%s, %s, 'owner', %s)",
                        (ws_id, user_id, user_id),
                    )
                    owner_conn.execute(
                        """
                        INSERT INTO rm.group_claims (
                            workspace_id, title, domain, statement, contract_sha256, status, audience, author_user_id
                        )
                        SELECT %s, 'Claim ' || g, 'lean-core', 'Statement ' || g, %s, 'open', 'workspace', %s
                        FROM generate_series(1, 15) AS g
                        """,
                        (ws_id, dummy_sha, user_id),
                    )
                    owner_conn.execute(
                        """
                        INSERT INTO rm.group_work_items (
                            workspace_id, title, question, deliverable, spec_sha256, audience, author_user_id
                        )
                        SELECT %s, 'Work ' || g, 'Question ' || g, 'Deliverable ' || g, %s, 'workspace', %s
                        FROM generate_series(1, 10) AS g
                        """,
                        (ws_id, dummy_sha, user_id),
                    )
                    owner_conn.execute(
                        "INSERT INTO rm.group_workspace_event_heads (workspace_id, last_seq) VALUES (%s, 15)",
                        (ws_id,),
                    )
                    owner_conn.execute(
                        """
                        INSERT INTO rm.group_workspace_events (
                            workspace_id, seq, event_type, resource_kind, resource_id, audience, actor_user_id
                        )
                        SELECT %s, g, 'claim.created', 'claim', gen_random_uuid(), 'workspace', %s
                        FROM generate_series(1, 15) AS g
                        """,
                        (ws_id, user_id),
                    )
                owner_conn.execute("ANALYZE rm.group_claims")
                owner_conn.execute("ANALYZE rm.group_work_items")
                owner_conn.execute("ANALYZE rm.group_workspace_events")

            target_ws = ws_ids[50]
            with Store() as store:
                code = ga.request_email_code(store, email="scale-owner@rls.test")["code"]
                session_tok = ga.verify_email_code_signin(
                    store, email="scale-owner@rls.test", code=code, workspace_id=target_ws
                )["session_token"]
                token_hash = ga.hash_secret("session", session_tok)

                def _explain_all() -> dict[str, list[tuple[str, str | None]]]:
                    [ctx] = store.query(
                        "human", "SELECT rm.group_enter_workspace_context(%s, %s) AS ctx", token_hash, target_ws
                    )
                    assert ctx["ctx"]["ok"] is True

                    queries = {
                        "claims_paginated": (
                            """
                            EXPLAIN (FORMAT JSON)
                            SELECT id, title, created_at
                            FROM rm.group_claims
                            WHERE workspace_id = %s
                            ORDER BY created_at DESC, id DESC
                            LIMIT 25
                            """,
                            (target_ws,),
                        ),
                        "claims_rls_only": (
                            """
                            EXPLAIN (FORMAT JSON)
                            SELECT id, title, created_at
                            FROM rm.group_claims
                            ORDER BY created_at DESC, id DESC
                            LIMIT 25
                            """,
                            (),
                        ),
                        "work_paginated": (
                            """
                            EXPLAIN (FORMAT JSON)
                            SELECT id, title, created_at
                            FROM rm.group_work_items
                            WHERE workspace_id = %s
                            ORDER BY created_at DESC, id DESC
                            LIMIT 25
                            """,
                            (target_ws,),
                        ),
                        "events_stream": (
                            """
                            EXPLAIN (FORMAT JSON)
                            SELECT seq, event_type
                            FROM rm.group_workspace_events
                            WHERE workspace_id = %s AND seq > 0
                            ORDER BY seq ASC
                            LIMIT 50
                            """,
                            (target_ws,),
                        ),
                    }
                    plans: dict[str, list[tuple[str, str | None]]] = {}
                    for label, (sql, params) in queries.items():
                        [row] = store.query("human", sql, *params)
                        plan_root = row["QUERY PLAN"][0]["Plan"]
                        plans[label] = _collect_plan_nodes(plan_root)
                    return plans

                plans = store.transaction("human", _explain_all)
                index_node_types = {"Index Scan", "Index Only Scan", "Bitmap Index Scan"}
                for label, nodes in plans.items():
                    node_types = {nt for nt, _ in nodes}
                    assert node_types & index_node_types, f"{label} did not use an index scan: {nodes}"
                    seq_scans = [(nt, rel) for nt, rel in nodes if nt == "Seq Scan"]
                    assert not seq_scans, f"{label} unexpectedly used Seq Scan at 100 workspaces: {nodes}"
