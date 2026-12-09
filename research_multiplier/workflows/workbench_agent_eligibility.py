"""Authoritative Agent eligibility and match-reason resolution for offered research Work (#374).

One pure decision function serves both author-facing Work previews and downstream claim
revalidation (#375). It reads only persisted workspace metadata, connection/runtime records,
project budget limits, and recorded Agent work outcomes; it never invokes a model provider,
reserves budget, grants execution, or exposes private issue content to ineligible Agents.
"""

from collections import Counter
import os
import re
from uuid import UUID

from research_multiplier.model_adapters import PROVIDERS
from research_multiplier.models import local_ollama
from research_multiplier.models.connections import ConnectionError
from research_multiplier.policy import project_budget
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.postgres import DatabaseOperationError

from . import workbench_agent_work as work
from . import workbench_research_issues as issues
from .workbench_agents import AgentProfileError


MAX_REQUEST_BYTES = 65_536
LOCAL_CONTENT_CAPABILITY = "input-content.read"
DEFAULT_CAPABILITIES = frozenset({
    "work.read",
    "input-pin.read",
    "delivery.read",
    "research.draft",
    "delivery.review",
})
DEFAULT_TOOLS = frozenset({
    "read_work",
    "read_input_pins",
    "read_delivery",
})
_TOOL_ID = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*")
_USABLE_CONNECTION_STATUSES = frozenset({"connected", "untested"})
_HARD_REASON_ORDER = (
    "identity.workspace_denied",
    "identity.not_found",
    "profile.stale_revision",
    "context.inputs_not_ready",
    "runtime.scheduler_unavailable",
    "runtime.connection_unavailable",
    "runtime.hard_limit_unavailable",
    "context.local_only_required",
    "context.external_denied",
    "capability.unsupported",
    "tool.unsupported",
    "budget.exhausted",
)


class EligibilityError(ValueError):
    """A stable eligibility request failure without private input in the message."""


def _offer_fingerprint(offer):
    content = {"direction": offer["direction"], "inputs": offer.get("inputs", [])}
    return fingerprint(content)


def _local_source_route(config):
    return (
        bool(config.private)
        and config.provider == "ollama-native"
        and not config.adapter_factory
        and config.model.endswith(":local")
        and config.base_url == local_ollama.URL
    )


def _supports_hard_limits(config):
    return not config.adapter_factory and PROVIDERS.get(config.provider, ("cli",))[0] != "cli"


def _validated_tools(value):
    if value is None:
        return ()
    if (
        not isinstance(value, list)
        or len(value) > 16
        or any(not isinstance(item, str) or len(item) > 64 or not _TOOL_ID.fullmatch(item) for item in value)
        or len(set(value)) != len(value)
    ):
        raise EligibilityError("eligibility.invalid")
    return tuple(sorted(value))


def _ordered_reasons(reasons):
    rank = {code: idx for idx, code in enumerate(_HARD_REASON_ORDER)}
    return sorted(set(reasons), key=lambda code: (rank.get(code, len(rank)), code))


def _effective_capabilities(profile, *, is_local_route, has_inputs):
    declared = profile.get("capabilities")
    if declared is not None:
        caps = set(declared)
    else:
        caps = set(DEFAULT_CAPABILITIES)
        if is_local_route and has_inputs:
            caps.add(LOCAL_CONTENT_CAPABILITY)
    if not (is_local_route and has_inputs):
        caps.discard(LOCAL_CONTENT_CAPABILITY)
    return caps, set(declared) if declared is not None else set()


def _effective_tools(profile):
    declared = profile.get("tools")
    if declared is not None:
        return set(declared), set(declared)
    return set(DEFAULT_TOOLS), set()


def resolve_agent_eligibility(
    workspace_id,
    offer,
    profile,
    *,
    connection_lookup,
    resolve_config,
    budget_exceeded=None,
    allow_external=True,
    required_tools=(),
    require_scheduler=False,
    scheduler_available=None,
    expected_revision=None,
    offer_input_status="ready",
    accepted_outcomes=0,
    profile_workspace_id=None,
):
    """Evaluate one Agent profile against one offered Research Issue.

    Separates hard eligibility checks (workspace identity, profile revision, runtime/connection,
    context/permissions, structured capabilities/tools, and project budget) from preference
    signals (explicit capability/tool specificity and recorded accepted outcomes).
    Never invokes a provider or exposes private issue content.
    """
    workspace_text = str(workspace_id)
    offer_id = str(offer["id"])
    offer_fp = _offer_fingerprint(offer)
    required_caps = tuple(sorted(offer["direction"].get("required_capabilities", ())))
    req_tools = tuple(sorted(required_tools))
    has_inputs = bool(offer.get("inputs"))

    hard_failures = []
    if profile_workspace_id is not None and str(profile_workspace_id) != workspace_text:
        hard_failures.append("identity.workspace_denied")
    if expected_revision is not None and profile["revision"] != expected_revision:
        hard_failures.append("profile.stale_revision")
    if offer_input_status != "ready":
        hard_failures.append("context.inputs_not_ready")

    sched_ok = bool(os.environ.get("RM_SCHEDULER_DSN")) if scheduler_available is None else bool(scheduler_available)
    if require_scheduler and not sched_ok:
        hard_failures.append("runtime.scheduler_unavailable")

    connection = connection_lookup.get(profile["connection_id"])
    config = None
    connection_fingerprint = None
    billing_route_sha256 = None
    external = None
    is_local_route = False

    if (
        connection is None
        or not connection.get("fingerprint")
        or connection.get("status") not in _USABLE_CONNECTION_STATUSES
    ):
        hard_failures.append("runtime.connection_unavailable")
    else:
        try:
            config, identity = resolve_config(profile["connection_id"])
            if identity.get("id") != profile["connection_id"] or identity.get("fingerprint") != connection["fingerprint"]:
                hard_failures.append("runtime.connection_unavailable")
                config = None
            else:
                connection_fingerprint = identity["fingerprint"]
                external = not bool(config.private)
                is_local_route = _local_source_route(config)
                billing_route_sha256 = fingerprint(project_budget.route(config))
                if not _supports_hard_limits(config):
                    hard_failures.append("runtime.hard_limit_unavailable")
        except (ConnectionError, KeyError, ValueError):
            hard_failures.append("runtime.connection_unavailable")
            config = None

    if LOCAL_CONTENT_CAPABILITY in required_caps and (not has_inputs or (config is not None and not is_local_route)):
        hard_failures.append("context.local_only_required")

    if config is not None and external and not allow_external:
        hard_failures.append("context.external_denied")

    effective_caps, explicit_caps = _effective_capabilities(
        profile, is_local_route=is_local_route, has_inputs=has_inputs,
    )
    missing_capabilities = sorted(
        cap for cap in required_caps
        if cap not in effective_caps
        and not (
            cap == LOCAL_CONTENT_CAPABILITY
            and ("context.local_only_required" in hard_failures or config is None)
        )
    )
    if missing_capabilities:
        hard_failures.append("capability.unsupported")

    effective_tools, explicit_tools = _effective_tools(profile)
    missing_tools = sorted(tool for tool in req_tools if tool not in effective_tools)
    if missing_tools:
        hard_failures.append("tool.unsupported")

    if billing_route_sha256 is not None and budget_exceeded is not None:
        if budget_exceeded(billing_route_sha256):
            hard_failures.append("budget.exhausted")

    explicit_cap_matches = sorted(cap for cap in required_caps if cap in explicit_caps)
    explicit_tool_matches = sorted(tool for tool in req_tools if tool in explicit_tools)
    outcomes = max(0, int(accepted_outcomes or 0))

    if hard_failures:
        return {
            "workspace_id": workspace_text,
            "offer_id": offer_id,
            "offer_fingerprint": offer_fp,
            "agent_id": profile["id"],
            "agent_name": profile["name"],
            "agent_revision": profile["revision"],
            "connection_id": profile["connection_id"],
            "connection_fingerprint": connection_fingerprint,
            "billing_route_sha256": billing_route_sha256,
            "external": external,
            "eligible": False,
            "reason_codes": _ordered_reasons(hard_failures),
            "missing_capabilities": missing_capabilities,
            "missing_tools": missing_tools,
            "preference": {
                "explicit_capability_matches": explicit_cap_matches,
                "explicit_tool_matches": explicit_tool_matches,
                "recorded_accepted_outcomes": outcomes,
            },
            "execution_authorized": False,
        }

    reason_codes = ["capability.matched", "runtime.ready", "context.allowed", "budget.within_limit"]
    if explicit_cap_matches or explicit_tool_matches:
        reason_codes.append("preference.explicit_capabilities")
    if outcomes > 0:
        reason_codes.append("preference.recorded_outcomes")

    return {
        "workspace_id": workspace_text,
        "offer_id": offer_id,
        "offer_fingerprint": offer_fp,
        "agent_id": profile["id"],
        "agent_name": profile["name"],
        "agent_revision": profile["revision"],
        "connection_id": profile["connection_id"],
        "connection_fingerprint": connection_fingerprint,
        "billing_route_sha256": billing_route_sha256,
        "external": external,
        "eligible": True,
        "reason_codes": reason_codes,
        "missing_capabilities": [],
        "missing_tools": [],
        "preference": {
            "explicit_capability_matches": explicit_cap_matches,
            "explicit_tool_matches": explicit_tool_matches,
            "recorded_accepted_outcomes": outcomes,
        },
        "execution_authorized": False,
    }


def _preference_sort_key(decision, profile_by_id):
    pref = decision["preference"]
    profile = profile_by_id[decision["agent_id"]]
    declared_caps = profile.get("capabilities")
    extra_caps = (len(declared_caps) - len(pref["explicit_capability_matches"])) if declared_caps is not None else 1000
    return (
        -len(pref["explicit_capability_matches"]),
        -len(pref["explicit_tool_matches"]),
        -pref["recorded_accepted_outcomes"],
        extra_caps,
        decision["agent_name"].casefold(),
        decision["agent_id"],
    )


def _open_reason_code(profiles, ineligible):
    if not profiles:
        return "no_agents_configured"
    primary_reasons = {item["reason_codes"][0] for item in ineligible if item["reason_codes"]}
    if len(primary_reasons) == 1:
        return next(iter(primary_reasons))
    return "all_agents_ineligible"


def resolve_offer_eligibility(
    workspace_id,
    offer,
    profiles,
    *,
    connections,
    resolve_config,
    budget_exceeded=None,
    allow_external=True,
    required_tools=(),
    require_scheduler=False,
    scheduler_available=None,
    offer_input_status="ready",
    outcome_counts=None,
):
    """Deterministically evaluate and rank all workspace Agents for one offered Research Issue."""
    workspace_text = str(workspace_id)
    connection_lookup = {row["id"]: row for row in connections}
    outcomes = outcome_counts or {}
    profile_by_id = {profile["id"]: profile for profile in profiles}

    budget_cache = {}

    def _cached_budget(route_sha256):
        if budget_exceeded is None:
            return False
        if route_sha256 not in budget_cache:
            budget_cache[route_sha256] = bool(budget_exceeded(route_sha256))
        return budget_cache[route_sha256]

    eligible = []
    ineligible = []
    for profile in profiles:
        decision = resolve_agent_eligibility(
            workspace_text,
            offer,
            profile,
            connection_lookup=connection_lookup,
            resolve_config=resolve_config,
            budget_exceeded=_cached_budget if budget_exceeded is not None else None,
            allow_external=allow_external,
            required_tools=required_tools,
            require_scheduler=require_scheduler,
            scheduler_available=scheduler_available,
            offer_input_status=offer_input_status,
            accepted_outcomes=outcomes.get(profile["id"], 0),
            profile_workspace_id=profile.get("workspace_id"),
        )
        if decision["eligible"]:
            eligible.append(decision)
        else:
            ineligible.append(decision)

    eligible.sort(key=lambda item: _preference_sort_key(item, profile_by_id))
    ineligible.sort(key=lambda item: (item["agent_name"].casefold(), item["agent_id"]))

    return {
        "workspace_id": workspace_text,
        "offer_id": str(offer["id"]),
        "offer_fingerprint": _offer_fingerprint(offer),
        "required_capabilities": sorted(offer["direction"].get("required_capabilities", ())),
        "required_tools": sorted(required_tools),
        "eligible": eligible,
        "ineligible": ineligible,
        "open_reason_code": None if eligible else _open_reason_code(profiles, ineligible),
        "execution_authorized": False,
    }


def check_agent_eligibility(
    workspace_id,
    offer,
    agent_id,
    profiles,
    *,
    connections,
    resolve_config,
    expected_revision=None,
    caller_workspace_id=None,
    budget_exceeded=None,
    allow_external=True,
    required_tools=(),
    require_scheduler=True,
    scheduler_available=None,
    offer_input_status="ready",
    accepted_outcomes=0,
):
    """Shared single-Agent eligibility check for downstream claim revalidation (#375).

    Resolves the caller strictly by stable workspace identity and current profile revision.
    Never exposes private issue content in the returned decision.
    """
    workspace_text = str(workspace_id)
    offer_id = str(offer["id"])
    offer_fp = _offer_fingerprint(offer)
    if caller_workspace_id is not None and str(caller_workspace_id) != workspace_text:
        return {
            "workspace_id": workspace_text,
            "offer_id": offer_id,
            "offer_fingerprint": offer_fp,
            "agent_id": str(agent_id),
            "agent_name": None,
            "agent_revision": None,
            "connection_id": None,
            "connection_fingerprint": None,
            "billing_route_sha256": None,
            "external": None,
            "eligible": False,
            "reason_codes": ["identity.workspace_denied"],
            "missing_capabilities": [],
            "missing_tools": [],
            "preference": {
                "explicit_capability_matches": [],
                "explicit_tool_matches": [],
                "recorded_accepted_outcomes": 0,
            },
            "execution_authorized": False,
        }

    profile = next((item for item in profiles if item["id"] == str(agent_id)), None)
    if profile is None:
        return {
            "workspace_id": workspace_text,
            "offer_id": offer_id,
            "offer_fingerprint": offer_fp,
            "agent_id": str(agent_id),
            "agent_name": None,
            "agent_revision": None,
            "connection_id": None,
            "connection_fingerprint": None,
            "billing_route_sha256": None,
            "external": None,
            "eligible": False,
            "reason_codes": ["identity.not_found"],
            "missing_capabilities": [],
            "missing_tools": [],
            "preference": {
                "explicit_capability_matches": [],
                "explicit_tool_matches": [],
                "recorded_accepted_outcomes": 0,
            },
            "execution_authorized": False,
        }

    connection_lookup = {row["id"]: row for row in connections}
    return resolve_agent_eligibility(
        workspace_text,
        offer,
        profile,
        connection_lookup=connection_lookup,
        resolve_config=resolve_config,
        budget_exceeded=budget_exceeded,
        allow_external=allow_external,
        required_tools=required_tools,
        require_scheduler=require_scheduler,
        scheduler_available=scheduler_available,
        expected_revision=expected_revision,
        offer_input_status=offer_input_status,
        accepted_outcomes=accepted_outcomes,
        profile_workspace_id=profile.get("workspace_id"),
    )


def _accepted_outcome_counts(store):
    try:
        rows = work.read_task_rows(store)
    except (work.AgentWorkError, DatabaseOperationError):
        return {}
    if not rows:
        return {}
    counts = Counter()
    for task in rows:
        if task.get("archived_workspace_id") or task.get("state") != "accepted":
            continue
        agent_id = (task.get("spec") or {}).get("agent_id")
        if isinstance(agent_id, str) and agent_id:
            counts[agent_id] += 1
    return dict(counts)


def _budget_checker(store):
    def _exceeded(route_sha256):
        try:
            return bool(project_budget.would_exceed_monthly_limit(store, route_sha256))
        except DatabaseOperationError as error:
            if error.state in {"42P01", "42703", "42883"}:
                return False
            raise

    return _exceeded


def preview_offer_eligibility(store, team_agents, connection_registry, document, current_observations):
    """Author-facing read-only eligibility preview for an offered Research Issue."""
    if not store.local_user():
        raise EligibilityError("eligibility.identity_required")
    if not isinstance(document, dict) or not document:
        raise EligibilityError("eligibility.invalid")
    allowed_keys = {"offer_id", "required_tools", "allow_external", "require_scheduler"}
    if "offer_id" not in document or document.keys() - allowed_keys:
        raise EligibilityError("eligibility.invalid")
    try:
        offer_id = UUID(document["offer_id"])
        if str(offer_id) != document["offer_id"]:
            raise ValueError
    except (TypeError, ValueError):
        raise EligibilityError("eligibility.invalid") from None

    required_tools = _validated_tools(document.get("required_tools"))
    allow_external = document.get("allow_external", True)
    require_scheduler = document.get("require_scheduler", False)
    if type(allow_external) is not bool or type(require_scheduler) is not bool:
        raise EligibilityError("eligibility.invalid")

    try:
        receipt = issues.read_offer_status(store, offer_id, current_observations)
    except issues.ResearchIssuePreviewError as error:
        code = str(error)
        if code == "research_issue.not_found":
            raise EligibilityError("eligibility.not_found") from None
        if code == "research_issue.identity_required":
            raise EligibilityError("eligibility.identity_required") from None
        if code == "research_issue.storage_unavailable":
            raise EligibilityError("eligibility.unavailable") from None
        raise EligibilityError("eligibility.invalid") from None

    input_status = receipt.get("input_status", "ready")
    note = receipt["direction"].get("proof_note")
    if input_status == "ready" and note is not None:
        if issues.proof_note_status(store, note) != "ready":
            input_status = "needs_recheck"

    try:
        profiles = team_agents.list()
        connections = connection_registry.list()
    except (AgentProfileError, ConnectionError):
        raise EligibilityError("eligibility.unavailable") from None

    return resolve_offer_eligibility(
        store.workspace_id,
        receipt,
        profiles,
        connections=connections,
        resolve_config=connection_registry.resolve,
        budget_exceeded=_budget_checker(store),
        allow_external=allow_external,
        required_tools=required_tools,
        require_scheduler=require_scheduler,
        offer_input_status=input_status,
        outcome_counts=_accepted_outcome_counts(store),
    )
