# SPDX-License-Identifier: Apache-2.0
"""Domain-agnostic verification plugin registry keeping kernel and workflow layers decoupled (A3)."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import entry_points
from typing import Any, Callable, ContextManager


@dataclass(frozen=True)
class VerificationPlugin:
    """Capability surface implemented by an interactive theorem-proving or formal-checker plugin."""

    domain: str
    theorem_name: str
    active_policy_sql: str
    setup_sources: Callable[[], dict[str, str]]
    source_digest: Callable[[bytes], str]
    prepare_environment: Callable[[Any, Any], Any]
    validate_statement_syntax: Callable[[Any], None]
    parse_parameters: Callable[[Any], Any]
    read_statement: Callable[[Any, str, Any], dict[str, Any]]
    extract_target: Callable[[dict[str, Any]], tuple[str, Any]]
    conjunction_obligations: Callable[[str, int], dict[str, Any] | None]
    claim_budgeted_job: Callable[..., Any]
    pending_passes: Callable[..., list[Any]]
    hold_pass: Callable[[Any, Any], ContextManager[Any]]
    select_search_strategy: Callable[..., tuple[str, Any, Any]]
    run_search: Callable[..., dict[str, Any]]
    derive_lemma_plan: Callable[..., dict[str, Any]]
    screen_conjecture: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]] | None = None
    verify_dispatch_delivery: Callable[..., dict[str, Any]] | None = None
    verify_remote_input: Callable[..., dict[str, Any]] | None = None


_BUILTIN_PROVIDERS: dict[str, tuple[str, str]] = {
    "lean-core": ("research_multiplier.proof.lean_plugin", "build_plugin"),
}
_REGISTERED: dict[str, Callable[[], VerificationPlugin]] = {}
_CACHE: dict[str, VerificationPlugin] = {}


def register(domain: str, factory: Callable[[], VerificationPlugin]) -> None:
    """Register or override a verification plugin factory for a domain (e.g. plugins or tests)."""
    _REGISTERED[domain] = factory
    _CACHE.pop(domain, None)


def unregister(domain: str) -> None:
    """Remove a dynamic registration and clear its cached plugin instance."""
    _REGISTERED.pop(domain, None)
    _CACHE.pop(domain, None)


def clear_cache() -> None:
    """Clear cached plugin instances."""
    _CACHE.clear()


def _load_plugin(domain: str) -> VerificationPlugin:
    if domain in _REGISTERED:
        plugin = _REGISTERED[domain]()
    elif domain in _BUILTIN_PROVIDERS:
        module_name, attr_name = _BUILTIN_PROVIDERS[domain]
        factory = getattr(import_module(module_name), attr_name)
        plugin = factory()
    else:
        matches = [
            entry for entry in entry_points(group="research_multiplier.verification_plugins") if entry.name == domain
        ]
        if len(matches) != 1:
            raise ValueError(f"No verification plugin is registered for domain {domain!r}.")
        plugin = matches[0].load()()
    if not isinstance(plugin, VerificationPlugin) or plugin.domain != domain:
        raise ValueError(f"Verification plugin provider for {domain!r} returned an invalid plugin.")
    return plugin


def get(domain: str) -> VerificationPlugin:
    """Return the cached VerificationPlugin for the requested formal verification domain."""
    if not domain:
        raise ValueError(f"No verification plugin is registered for domain {domain!r}.")
    cached = _CACHE.get(domain)
    if cached is None:
        cached = _load_plugin(domain)
        _CACHE[domain] = cached
    return cached
