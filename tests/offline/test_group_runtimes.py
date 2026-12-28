# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for remote runtime eligibility, HTTPS validation, CLI, and Lean input verification (#452)."""

from __future__ import annotations

import hashlib
import json
import shutil
from uuid import uuid4

import pytest

from research_multiplier.cli import build_parser
from research_multiplier.protocol import verification_plugins
from research_multiplier.workflows import group_runtimes as gr, group_worker_client as gwc


pytestmark = pytest.mark.offline


def test_runtime_eligibility_matrix():
    advertised = {
        "domains": ["lean-core", "linear-program"],
        "lean_version": "4.19.0",
        "mathlib_sha256": "a" * 64,
        "plugins": ["lean-core", "exact-lp"],
        "model_clis": ["codex"],
    }
    ok = gr.check_runtime_eligibility(
        advertised,
        {
            "domain": "lean-core",
            "lean_version": "4.19.0",
            "mathlib_sha256": "a" * 64,
            "plugins": ["lean-core"],
            "model_clis": ["codex"],
        },
        active_leases=0,
        max_concurrency=2,
    )
    assert ok == {"eligible": True, "reason_codes": []}

    bad = gr.check_runtime_eligibility(
        advertised,
        {
            "domain": "semidefinite-program",
            "lean_version": "4.20.0",
            "mathlib_sha256": "b" * 64,
            "plugins": ["missing-plugin"],
            "model_clis": ["missing-cli"],
        },
        active_leases=2,
        max_concurrency=2,
        revoked=True,
    )
    assert bad["eligible"] is False
    assert set(bad["reason_codes"]) == {
        "runtime.revoked",
        "runtime.at_capacity",
        "capability.domain_mismatch",
        "capability.lean_version_mismatch",
        "capability.mathlib_mismatch",
        "capability.plugin_missing",
        "capability.model_cli_missing",
    }


def test_worker_client_enforces_https_only_outbound_url():
    host, port, prefix = gwc.validate_https_server_url("https://group.example.test:8443/sub/")
    assert (host, port, prefix) == ("group.example.test", 8443, "/sub")

    for bad_url in ("http://127.0.0.1:8080", "ftp://example.test", "https://", "not-a-url"):
        with pytest.raises(ValueError):
            gwc.validate_https_server_url(bad_url)


def test_immutable_input_digest_tampering_rejected():
    scope = {"source_files": [{"path": "Lemma.lean", "sha256": "0" * 64, "text": "theorem ok : True := trivial\n"}]}
    digest = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    gwc.verify_immutable_input_digest({"input_scope": scope, "input_sha256": digest})

    with pytest.raises(ValueError, match="digest mismatch"):
        gwc.verify_immutable_input_digest({"input_scope": {**scope, "extra": 1}, "input_sha256": digest})


def test_worker_and_group_runtime_cli_parsers():
    parser = build_parser()
    w_args = parser.parse_args(
        [
            "worker",
            "connect",
            "--server",
            "https://host.example.test:8443",
            "--pairing-token",
            "rmp_demo",
            "--heartbeat-seconds",
            "15",
            "--once",
        ]
    )
    assert w_args.command == "worker"
    assert w_args.worker_action == "connect"
    assert w_args.server == "https://host.example.test:8443"
    assert w_args.once is True

    ws_id = uuid4()
    p_args = parser.parse_args(
        [
            "group",
            "pair-runtime",
            "--session-token",
            "tok_browser",
            "--workspace-id",
            str(ws_id),
            "--label",
            "Lab Lean Box",
            "--scopes",
            "register",
            "heartbeat",
            "lease",
        ]
    )
    assert p_args.group_action == "pair-runtime"
    assert p_args.scopes == ["register", "heartbeat", "lease"]


def test_lean_plugin_remote_input_rejects_sorry_and_verifies_when_lean_installed():
    plugin = verification_plugins.get("lean-core")
    assert plugin.verify_remote_input is not None
    lean_exe = shutil.which("lean")
    if lean_exe is None:
        pytest.skip("lean binary not on PATH in offline test environment")

    bad_scope = {"lean_code": "theorem cheat : True := by sorry\n"}
    bad_sha = hashlib.sha256(json.dumps(bad_scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    bad_res = plugin.verify_remote_input(bad_scope, input_sha256=bad_sha, lean_bin=lean_exe)
    assert bad_res["verified"] is False
    assert "sorry" in bad_res["receipt"]["stderr"]

    ok_scope = {"lean_code": "theorem exact_check : True := trivial\n"}
    ok_sha = hashlib.sha256(json.dumps(ok_scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    ok_res = plugin.verify_remote_input(ok_scope, input_sha256=ok_sha, lean_bin=lean_exe)
    assert ok_res["verified"] is True
    assert ok_res["receipt"]["input_sha256"] == ok_sha
    assert len(ok_res["receipt"]["receipt_sha256"]) == 64
