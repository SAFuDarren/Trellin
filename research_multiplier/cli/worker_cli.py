# SPDX-License-Identifier: Apache-2.0
"""CLI entry point for outbound HTTPS member worker runtimes (#452, P3.3)."""

from __future__ import annotations

import json
from pathlib import Path

from research_multiplier.workflows import group_worker_client

from ._command import register
from ._output import json_default as _encode


def add_commands(commands):
    worker = commands.add_parser(
        "worker",
        help="Connect a local member runtime outbound over HTTPS to a private group host.",
    )
    worker.set_defaults(_handler=run)
    actions = worker.add_subparsers(dest="worker_action", required=True)

    connect = register(
        actions,
        "connect",
        roles=(),
        workspace=False,
        help="Authenticate over HTTPS, advertise capabilities, heartbeat, and lease compatible work.",
    )
    connect.add_argument("--server", required=True, help="HTTPS base URL of the private group host.")
    connect.add_argument("--token", help="Existing scoped runtime credential.")
    connect.add_argument("--pairing-token", help="Single-use pairing token issued from a member account.")
    connect.add_argument("--ca-file", type=Path, help="Optional PEM CA bundle for self-hosted TLS.")
    connect.add_argument("--capabilities-json", default="{}", help="Advertised capabilities JSON object.")
    connect.add_argument("--max-concurrency", type=int, default=1)
    connect.add_argument("--heartbeat-seconds", type=float, default=15.0)
    connect.add_argument("--poll-seconds", type=float, default=1.0)
    connect.add_argument("--lean-bin", help="Optional path to a native lean binary.")
    connect.add_argument("--once", action="store_true", help="Lease and process at most one task, then exit.")


def run(args):
    capabilities = json.loads(args.capabilities_json)
    if not isinstance(capabilities, dict):
        raise ValueError("--capabilities-json must be a JSON object.")

    client = group_worker_client.GroupWorkerClient(
        args.server,
        runtime_token=args.token,
        ca_file=args.ca_file,
    )
    paired = None
    if args.pairing_token:
        paired = client.pair(
            pairing_token=args.pairing_token,
            capabilities=capabilities,
            max_concurrency=args.max_concurrency,
            heartbeat_interval_seconds=max(1, int(round(args.heartbeat_seconds))),
        )
    elif not args.token:
        raise ValueError("Supply either --token or --pairing-token.")

    outcomes = group_worker_client.run_worker_loop(
        client,
        capabilities=capabilities,
        max_concurrency=args.max_concurrency,
        heartbeat_interval_seconds=args.heartbeat_seconds,
        poll_interval_seconds=args.poll_seconds,
        lean_bin=args.lean_bin,
        once=args.once,
    )
    reply = {"paired": paired is not None, "completed_count": len(outcomes), "outcomes": outcomes}
    print(json.dumps(reply, indent=2, ensure_ascii=False, default=_encode))
    return 0
