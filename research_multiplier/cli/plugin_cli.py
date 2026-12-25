# SPDX-License-Identifier: Apache-2.0
"""CLI commands for running and reviewing staged workflow/writing plugins (#463)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import plugin_workflow

from ._command import register
from ._output import json_default as _encode


def add_commands(commands):
    group = commands.add_parser(
        "plugin",
        help="Discover, run, and review staged workflow and writing plugins over Plugin Protocol v1.",
    )
    group.set_defaults(_handler=run)
    actions = group.add_subparsers(dest="plugin_action", required=True)

    ls_cmd = register(
        actions, "list", roles=(), workspace=False, help="Discover installed plugins and declared UI slots."
    )
    ls_cmd.add_argument("--dir", required=True, type=Path, dest="plugins_dir")

    run_cmd = register(actions, "run", help="Run one staged workflow plugin in an isolated subprocess.")
    run_cmd.add_argument("plugin_dir", type=Path)
    run_cmd.add_argument("--stage", required=True)
    run_cmd.add_argument("--claim-id", action="append", type=UUID, dest="claim_ids")
    run_cmd.add_argument("--config-id")
    run_cmd.add_argument("--allow-network", action="store_true")
    run_cmd.add_argument("--allow-external-models", action="store_true")
    run_cmd.add_argument("--actor", required=True)

    runs_cmd = register(actions, "runs", help="List recorded plugin workflow runs and their review state.")
    runs_cmd.add_argument("--review-status", choices=("pending_review", "approved", "returned", "failed", "rejected"))

    rev_cmd = register(actions, "review", help="Approve or return a plugin workflow deliverable.")
    rev_cmd.add_argument("run_id", type=UUID)
    rev_cmd.add_argument("--decision", choices=("approve", "return"), required=True)
    rev_cmd.add_argument("--actor", required=True)
    rev_cmd.add_argument("--reason", required=True)
    rev_cmd.add_argument(
        "--accept-reverse-proposals",
        action="store_true",
        help="When approving, offer plugin reverse Research Issue proposals into Work.",
    )


def run(args):
    action = args.plugin_action
    if action == "list":
        result = plugin_workflow.discover_plugins(args.plugins_dir)
    elif action == "run":
        with Store() as store:
            result = plugin_workflow.run_stage(
                store,
                args.plugin_dir,
                stage=args.stage,
                actor=args.actor,
                claim_ids=args.claim_ids,
                config_id=args.config_id,
                allow_network=args.allow_network,
                allow_external_models=args.allow_external_models,
            )
    elif action == "runs":
        with Store() as store:
            result = {"runs": plugin_workflow.list_runs(store, review_status=args.review_status)}
    else:
        with Store() as store:
            result = plugin_workflow.review_run(
                store,
                args.run_id,
                decision=args.decision,
                actor=args.actor,
                reason=args.reason,
                accept_reverse_proposals=args.accept_reverse_proposals,
            )
    print(json.dumps(result, indent=2, ensure_ascii=False, default=_encode))
    return 0
