# SPDX-License-Identifier: Apache-2.0
"""CLI commands for verification-gated multi-route research task dispatch (#365)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import research_dispatch

from ._command import register
from ._output import json_default as _encode


def add_commands(commands):
    group = commands.add_parser(
        "dispatch",
        help="Approve, inspect, pause, resume, and reconcile verification-gated multi-route research runs.",
    )
    group.set_defaults(_handler=run)
    actions = group.add_subparsers(dest="dispatch_action", required=True)

    create_cmd = register(actions, "create", help="Approve and create a multi-route dispatch run from a plan JSON.")
    create_cmd.add_argument("--packet", required=True, type=UUID)
    create_cmd.add_argument("--statement", type=UUID)
    create_cmd.add_argument("--plan", required=True, type=Path)
    create_cmd.add_argument("--actor", required=True)
    create_cmd.add_argument("--reason", required=True)

    list_cmd = register(actions, "list", help="List dispatch runs in the current workspace.")
    list_cmd.add_argument("--status", choices=("active", "paused", "completed", "stopped", "blocked"))

    status_cmd = register(actions, "status", help="Inspect persisted snapshot, tried-route ledger, and replay summary.")
    status_cmd.add_argument("run_id", type=UUID)

    pause_cmd = register(actions, "pause", help="Pause a dispatch run without losing recorded progress.")
    pause_cmd.add_argument("run_id", type=UUID)
    pause_cmd.add_argument("--actor", required=True)
    pause_cmd.add_argument("--reason", required=True)

    resume_cmd = register(actions, "resume", help="Resume a paused dispatch run after rechecking basis currency.")
    resume_cmd.add_argument("run_id", type=UUID)
    resume_cmd.add_argument("--actor", required=True)
    resume_cmd.add_argument("--reason", required=True)

    recheck_cmd = register(actions, "recheck", help="Recheck run tasks and shared results against retired basis items.")
    recheck_cmd.add_argument("run_id", type=UUID)

    resolve_cmd = register(actions, "resolve", help="Resolve an open researcher blocker on a dispatch run.")
    resolve_cmd.add_argument("blocker_id", type=UUID)
    resolve_cmd.add_argument("--action", required=True)
    resolve_cmd.add_argument("--actor", required=True)
    resolve_cmd.add_argument("--reason", required=True)


def run(args):
    action = args.dispatch_action
    with Store() as store:
        if action == "create":
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            result = research_dispatch.create_run(
                store,
                packet_id=args.packet,
                statement_id=args.statement,
                plan=plan,
                approved_by=args.actor,
                approval_reason=args.reason,
            )
        elif action == "list":
            result = {"runs": research_dispatch.list_runs(store, status=args.status)}
        elif action == "status":
            result = research_dispatch.project_map_snapshot(store, args.run_id)
        elif action == "pause":
            result = research_dispatch.pause_run(store, args.run_id, actor=args.actor, reason=args.reason)
        elif action == "resume":
            result = research_dispatch.resume_run(store, args.run_id, actor=args.actor, reason=args.reason)
        elif action == "recheck":
            result = research_dispatch.recheck_basis(store, args.run_id)
        else:
            result = research_dispatch.resolve_blocker(
                store,
                args.blocker_id,
                action=args.action,
                actor=args.actor,
                reason=args.reason,
            )
    print(json.dumps(result, indent=2, ensure_ascii=False, default=_encode))
    return 0
