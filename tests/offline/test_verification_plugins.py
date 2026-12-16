# SPDX-License-Identifier: Apache-2.0
"""Verify the A3 VerificationPlugin registry boundary and Lean plugin wiring (#441)."""

from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import Mock, patch

import pytest

from research_multiplier.protocol import verification_plugins
from research_multiplier.protocol.verification_plugins import VerificationPlugin
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import lean_search, runtime


pytestmark = pytest.mark.offline


def test_builtin_lean_core_plugin_loads_and_caches():
    verification_plugins.clear_cache()
    plugin = verification_plugins.get("lean-core")
    assert isinstance(plugin, VerificationPlugin)
    assert plugin.domain == "lean-core"
    assert plugin.theorem_name == "RMTheory.expected"
    assert "pg_locks" in plugin.active_policy_sql
    assert plugin is verification_plugins.get("lean-core")
    sources = plugin.setup_sources()
    assert isinstance(sources, dict) and sources
    assert len(plugin.source_digest(b"fixture")) == 64


def test_unknown_or_invalid_plugin_is_rejected():
    with pytest.raises(ValueError, match="No verification plugin"):
        verification_plugins.get("unknown-formal-domain")
    with pytest.raises(ValueError, match="No verification plugin"):
        verification_plugins.get("")

    verification_plugins.register("broken-domain", lambda: "not-a-plugin")  # type: ignore[arg-type, return-value]
    try:
        with pytest.raises(ValueError, match="invalid plugin"):
            verification_plugins.get("broken-domain")
    finally:
        verification_plugins.unregister("broken-domain")


def test_custom_plugin_registration_isolates_kernel_callers():
    calls = []

    def make_custom():
        return VerificationPlugin(
            domain="synthetic-prover",
            theorem_name="Synthetic.goal",
            active_policy_sql="FALSE",
            setup_sources=lambda: {"toolchain": "a" * 64},
            source_digest=lambda raw: f"len:{len(raw)}",
            prepare_environment=lambda src, dst: calls.append(("prepare", src, dst)),
            validate_statement_syntax=lambda doc: calls.append(("syntax", doc)),
            parse_parameters=lambda formal: calls.append(("params", formal)) or (),
            read_statement=lambda store, role, sid: {"id": sid},
            extract_target=lambda frozen: ("True", ()),
            conjunction_obligations=lambda target, count: None,
            claim_budgeted_job=lambda *a, **kw: None,
            pending_passes=lambda *a, **kw: [],
            hold_pass=lambda store, item: nullcontext(None),
            select_search_strategy=lambda store, needs_model=False: ("ranked", None, None),
            run_search=lambda *a, **kw: {"status": "stopped"},
            derive_lemma_plan=lambda sid, plan, retry=True: {"lemmas": []},
        )

    verification_plugins.register("synthetic-prover", make_custom)
    try:
        plugin = verification_plugins.get("synthetic-prover")
        plugin.validate_statement_syntax({"proposition": "True"})
        assert plugin.source_digest(b"abc") == "len:3"
        assert calls == [("syntax", {"proposition": "True"})]
    finally:
        verification_plugins.unregister("synthetic-prover")


def test_lean_search_propose_resolves_load_model_search_scope_dynamically():
    def run_action(store, artifacts, subject, contract, kind, action, **options):
        unavailable = DatabaseOperationError("verifier", "57P01", retryable=True)
        with patch.object(lean_search, "load_model_search_scope", side_effect=unavailable):
            return action()

    artifacts = Mock()
    artifacts.put.return_value = {"sha256": "abc"}
    statement = {
        "id": "s1",
        "packet_id": "p1",
        "statement_sha256": "h1",
        "body": {"scope": {"principal_packet_sha256": "pp"}},
    }
    config = Mock(provider="test", model="m")
    with (
        patch.object(runtime, "execute", side_effect=run_action),
        pytest.raises(runtime.BeforeDispatchUnavailable),
    ):
        lean_search._propose(
            Mock(), artifacts, "subj", "ctr", statement, config, {"round": 1}, set(), False,
            key="k", route="r", prompt="p", continue_work=None, private=False,
        )
