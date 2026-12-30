# SPDX-License-Identifier: Apache-2.0
"""CLI commands for self-hosted group accounts, invitations, sign-in, and session revocation (#450)."""

from __future__ import annotations

import json
from uuid import UUID

from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import group_auth, group_contributions, group_isolation, group_runtimes

from ._command import register
from ._output import json_default as _encode


def add_commands(commands):
    group = commands.add_parser(
        "group",
        help="Manage self-hosted group workspaces, invitations, email-code sign-in, and revocable sessions.",
    )
    group.set_defaults(_handler=run)
    actions = group.add_subparsers(dest="group_action", required=True)

    boot = register(actions, "bootstrap", help="Create a group workspace with its initial owner.")
    boot.add_argument("--owner-email", required=True)
    boot.add_argument("--owner-name", required=True)
    boot.add_argument("--org-slug", required=True)
    boot.add_argument("--org-name", required=True)
    boot.add_argument("--workspace-slug", required=True)
    boot.add_argument("--workspace-title", required=True)
    boot.add_argument("--description", default="")

    req = register(actions, "email-code", help="Issue a single-use expiring email sign-in code.")
    req.add_argument("--email", required=True)
    req.add_argument("--ttl-seconds", type=int, default=600)

    signin = register(actions, "signin-email", help="Verify an email sign-in code and create a session.")
    signin.add_argument("--email", required=True)
    signin.add_argument("--code", required=True)
    signin.add_argument("--workspace-id", type=UUID)
    signin.add_argument("--ttl-seconds", type=int, default=86400)

    inv = register(actions, "invite", help="Create a single-use expiring workspace invitation.")
    inv.add_argument("--session-token", required=True)
    inv.add_argument("--workspace-id", required=True, type=UUID)
    inv.add_argument("--recipient-email", required=True)
    inv.add_argument("--role", choices=group_auth.ROLES, required=True)
    inv.add_argument("--ttl-seconds", type=int, default=86400)

    acc = register(actions, "accept-invite", help="Accept a single-use workspace invitation.")
    acc.add_argument("--invitation-token", required=True)
    acc.add_argument("--recipient-email", required=True)
    acc.add_argument("--display-name")

    ws_list = register(actions, "workspaces", help="List workspaces accessible to a group session.")
    ws_list.add_argument("--session-token", required=True)

    rev_s = register(actions, "revoke-session", help="Revoke a group session immediately.")
    rev_s.add_argument("--session-token", required=True)
    rev_s.add_argument("--target-session-id", required=True, type=UUID)
    rev_s.add_argument("--reason", default="Session revoked.")

    rev_m = register(actions, "revoke-member", help="Revoke a member's workspace access and active sessions.")
    rev_m.add_argument("--session-token", required=True)
    rev_m.add_argument("--workspace-id", required=True, type=UUID)
    rev_m.add_argument("--user-id", required=True, type=UUID)
    rev_m.add_argument("--reason", default="Membership revoked.")

    audit = register(actions, "audit", help="Read immutable group auth audit events (owner/admin).")
    audit.add_argument("--session-token", required=True)
    audit.add_argument("--workspace-id", required=True, type=UUID)
    audit.add_argument("--limit", type=int, default=100)

    imp = register(
        actions,
        "import-project",
        help="Read-only import of a single-project PostgreSQL database into a group workspace.",
    )
    imp.add_argument("--session-token", required=True)
    imp.add_argument("--workspace-id", required=True, type=UUID)
    imp.add_argument("--source-dsn", required=True)

    pair = register(actions, "pair-runtime", help="Issue a single-use scoped pairing token for a member runtime.")
    pair.add_argument("--session-token", required=True)
    pair.add_argument("--workspace-id", required=True, type=UUID)
    pair.add_argument("--label", required=True)
    pair.add_argument("--scopes", nargs="+", choices=group_runtimes.RUNTIME_SCOPES)
    pair.add_argument("--pairing-ttl-seconds", type=int, default=600)
    pair.add_argument("--credential-ttl-seconds", type=int, default=86400)

    rts = register(actions, "runtimes", help="List paired workspace runtimes, capabilities, load, and heartbeat.")
    rts.add_argument("--session-token", required=True)
    rts.add_argument("--workspace-id", required=True, type=UUID)

    rev_rt = register(actions, "revoke-runtime", help="Revoke a paired runtime and release its in-flight leases.")
    rev_rt.add_argument("--session-token", required=True)
    rev_rt.add_argument("--workspace-id", required=True, type=UUID)
    rev_rt.add_argument("--runtime-id", required=True, type=UUID)
    rev_rt.add_argument("--reason", default="Runtime revoked.")

    contrib = register(
        actions,
        "contributions",
        help="List authorized contribution provenance grouped by member, Agent, or Work.",
    )
    contrib.add_argument("--session-token", required=True)
    contrib.add_argument("--workspace-id", required=True, type=UUID)
    contrib.add_argument("--group-by", choices=group_contributions.GROUP_BY_MODES, default="none")
    contrib.add_argument("--kind", choices=group_contributions.CONTRIBUTION_KINDS)
    contrib.add_argument("--member-id", type=UUID)
    contrib.add_argument("--runtime-id", type=UUID)
    contrib.add_argument("--work-item-id", type=UUID)
    contrib.add_argument("--claim-id", type=UUID)
    contrib.add_argument("--exclude-archived", action="store_true")
    contrib.add_argument("--exclude-superseded", action="store_true")


def run(args):
    action = args.group_action
    with Store() as store:
        if action == "bootstrap":
            result = group_auth.bootstrap_workspace(
                store,
                owner_email=args.owner_email,
                owner_display_name=args.owner_name,
                org_slug=args.org_slug,
                org_name=args.org_name,
                workspace_slug=args.workspace_slug,
                workspace_title=args.workspace_title,
                description=args.description,
            )
        elif action == "email-code":
            result = group_auth.request_email_code(store, email=args.email, ttl_seconds=args.ttl_seconds)
        elif action == "signin-email":
            result = group_auth.verify_email_code_signin(
                store,
                email=args.email,
                code=args.code,
                workspace_id=args.workspace_id,
                ttl_seconds=args.ttl_seconds,
            )
        elif action == "invite":
            result = group_auth.create_invitation(
                store,
                actor_session_token=args.session_token,
                workspace_id=args.workspace_id,
                recipient_email=args.recipient_email,
                role=args.role,
                ttl_seconds=args.ttl_seconds,
            )
        elif action == "accept-invite":
            result = group_auth.accept_invitation(
                store,
                invitation_token=args.invitation_token,
                recipient_email=args.recipient_email,
                display_name=args.display_name,
            )
        elif action == "workspaces":
            result = group_auth.list_accessible_workspaces(store, session_token=args.session_token)
        elif action == "revoke-session":
            result = group_auth.revoke_session(
                store,
                actor_session_token=args.session_token,
                target_session_id=args.target_session_id,
                reason=args.reason,
            )
        elif action == "revoke-member":
            result = group_auth.revoke_membership(
                store,
                actor_session_token=args.session_token,
                workspace_id=args.workspace_id,
                target_user_id=args.user_id,
                reason=args.reason,
            )
        elif action == "import-project":
            result = group_isolation.import_single_project_database(
                store,
                source_dsn=args.source_dsn,
                actor_session_token=args.session_token,
                target_workspace_id=args.workspace_id,
            )
        elif action == "pair-runtime":
            result = group_runtimes.create_runtime_pairing(
                store,
                session_token=args.session_token,
                workspace_id=args.workspace_id,
                label=args.label,
                scopes=args.scopes,
                pairing_ttl_seconds=args.pairing_ttl_seconds,
                credential_ttl_seconds=args.credential_ttl_seconds,
            )
        elif action == "runtimes":
            result = {
                "items": group_runtimes.list_workspace_runtimes(
                    store, session_token=args.session_token, workspace_id=args.workspace_id
                )
            }
        elif action == "revoke-runtime":
            result = group_runtimes.revoke_runtime(
                store,
                session_token=args.session_token,
                workspace_id=args.workspace_id,
                runtime_id=args.runtime_id,
                reason=args.reason,
            )
        elif action == "contributions":
            result = group_contributions.list_contributions(
                store,
                session_token=args.session_token,
                workspace_id=args.workspace_id,
                group_by=args.group_by,
                kind=args.kind,
                member_id=args.member_id,
                runtime_id=args.runtime_id,
                work_item_id=args.work_item_id,
                claim_id=args.claim_id,
                include_archived=not args.exclude_archived,
                include_superseded=not args.exclude_superseded,
            )
        else:
            result = group_auth.list_audit_events(
                store,
                actor_session_token=args.session_token,
                workspace_id=args.workspace_id,
                limit=args.limit,
            )
    print(json.dumps(result, indent=2, ensure_ascii=False, default=_encode))
    return 0
