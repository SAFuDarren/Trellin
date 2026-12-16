# SPDX-License-Identifier: Apache-2.0
"""Verify the A3 VerificationPlugin registry boundary and Lean plugin wiring (#441)."""

from __future__ import annotations

from contextlib import nullcontext

import pytest

from research_multiplier.protocol import verification_plugins
from research_multiplier.protocol.verification_plugins import VerificationPlugin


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
