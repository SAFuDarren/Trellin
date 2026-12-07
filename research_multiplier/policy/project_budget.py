"""Project-level monetary reservations shared by structured model adapters."""

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
import os

from research_multiplier.storage import paths
from ..models.model_errors import BeforeDispatchUnavailable, ModelFailure
from research_multiplier.storage.postgres import DatabaseOperationError, Store
from research_multiplier.protocol.serialization import fingerprint

_ROLES = ("agent", "scheduler", "verifier", "human")
_MAX_REASON_LENGTH = 500


class BudgetError(ValueError):
    """A workbench message key safe to return to the browser."""


_submission = ContextVar("model_submission", default=None)


@contextmanager
def before_submission(commit):
    """Commit an authorized logical call in the reservation transaction before transport."""
    token = _submission.set(commit)
    try:
        yield
    finally:
        _submission.reset(token)


def route(config):
    """Billing identity stripped of credentials, model input, and response material."""
    return {"provider": config.provider, "model": config.model, "family": config.family,
            "endpoint": config.base_url, "adapter": config.adapter_factory, "binary": config.binary}


def micros(amount):
    if not amount.is_finite() or not 0 <= amount <= 100_000_000:
        raise ValueError("Enter a nonnegative USD amount with at most six decimal places.")
    value = amount * 1_000_000
    if value != value.to_integral_value():
        raise ValueError("Enter a nonnegative USD amount with at most six decimal places.")
    return int(value)


def reserve(config, service, request):
    commit = _submission.get()
    if paths.database_id(paths.active_workspace()) is None:
        if commit is not None:
            raise ModelFailure("configuration", "Bind a workspace before submitting authorized Work.")
        return None
    role = next((name for name in _ROLES if os.environ.get(f"RM_{name.upper()}_DSN")), None)
    if role is None:
        raise ModelFailure("configuration", "Configure a project database login before requesting a model.")
    input_bytes = sum(len(message["content"].encode("utf-8")) for message in request["messages"])
    try:
        with Store() as store:
            def allocate():
                reservation = store.query(role, "SELECT rm.reserve_project_model(%s,%s,%s,%s,%s) AS id",
                                          fingerprint(route(config)), service, input_bytes, request["budget"]["max_tokens"],
                                          request["parameters"]["output_token_limit_enforced"])[0]["id"]
                if commit is not None:
                    commit(store, reservation)
                return reservation

            if commit is None:
                return allocate()
            role = "scheduler"
            return store.transaction(role, allocate)
    except DatabaseOperationError as error:
        if error.state == "RMB02":
            raise ModelFailure("project_budget_exhausted", "The monthly project model allowance is exhausted.") from None
        if error.state == "RMB03":
            raise ModelFailure("configuration", str(error)) from None
        if error.retryable:
            raise BeforeDispatchUnavailable(error) from error
        raise


def _usd_fields(row):
    for key, value in list(row.items()):
        if key.endswith("_microusd"):
            row[key.replace("_microusd", "_usd")] = None if value is None else format(Decimal(value) / 1_000_000, ".6f")
    if "monthly_usd" in row and "limit_usd" not in row:
        row["limit_usd"] = row["monthly_usd"]
    return row


def would_exceed_monthly_limit(store, route_sha256):
    """Read the cost of one dispatch against the same UTC period as reserve()."""
    row, = store.query("human", """
        SELECT (SELECT monthly_microusd FROM rm.project_model_limits
                ORDER BY sequence_no DESC LIMIT 1) AS cap,
               (SELECT maximum_microusd FROM rm.project_model_tariffs
                WHERE route_sha256 = %s ORDER BY sequence_no DESC LIMIT 1) AS charge,
               coalesce((SELECT reserved_microusd FROM rm.project_model_months
                         WHERE period = date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date), 0)
                   AS reserved
    """, route_sha256)
    return row["cap"] is not None and row["charge"] is not None and row["reserved"] + row["charge"] > row["cap"]


def command(args, store):
    if args.budget_action == "limit":
        row, = store.query("human", "SELECT * FROM rm.set_project_model_limit(%s,%s,%s)",
                           None if args.unlimited else micros(args.usd), args.actor, args.reason)
        return _usd_fields(row)
    if args.budget_action == "tariff":
        from ..model_adapters import ModelConfig

        if args.profile is not None:
            if args.role != "PROVER":
                raise ValueError("Named shadow profiles are available for the PROVER role.")
            from research_multiplier.evaluations.evolution import _profile_config
            config = _profile_config(args.profile)
        else:
            config = ModelConfig.from_env(args.role, private=args.private)
        identity = route(config)
        row, = store.query("human", "SELECT * FROM rm.set_project_model_tariff(%s,%s,%s,%s,%s,%s,%s)",
                           fingerprint(identity), store.json(identity), micros(args.maximum_usd),
                           args.max_input_bytes, args.max_output_tokens, args.actor, args.reason)
        return _usd_fields(row)
    return status(store)


def set_monthly_limit(store, document):
    """Set, update, or remove the project's monthly model allowance from the workbench."""
    if not isinstance(document, dict) or document.keys() - {"limit_usd", "unlimited", "reason"}:
        raise BudgetError("team.usage.invalid")
    unlimited = document.get("unlimited", False)
    if type(unlimited) is not bool:
        raise BudgetError("team.usage.invalid")
    raw_reason = document.get("reason", "")
    if raw_reason is None:
        raw_reason = ""
    if not isinstance(raw_reason, str) or len(raw_reason.strip()) > _MAX_REASON_LENGTH:
        raise BudgetError("team.usage.invalid")
    reason = raw_reason.strip() or ("Removed monthly allowance in workbench" if unlimited else "Updated monthly allowance in workbench")

    if unlimited:
        if document.get("limit_usd") not in (None, ""):
            raise BudgetError("team.usage.invalid")
        amount_micros = None
    else:
        raw_limit = document.get("limit_usd")
        if raw_limit is None or type(raw_limit) is bool or not isinstance(raw_limit, (str, int, float)):
            raise BudgetError("team.usage.invalidAmount")
        text = str(raw_limit).strip()
        if not text:
            raise BudgetError("team.usage.invalidAmount")
        try:
            amount_micros = micros(Decimal(text))
        except (InvalidOperation, ValueError):
            raise BudgetError("team.usage.invalidAmount") from None

    try:
        identity = store.local_user()
    except DatabaseOperationError:
        raise
    except ValueError:
        raise BudgetError("team.usage.identity") from None
    actor = (identity.get("display_name") or "").strip() if isinstance(identity, dict) else str(identity or "").strip()
    if not actor:
        raise BudgetError("team.usage.identity")

    store.query("human", "SELECT * FROM rm.set_project_model_limit(%s,%s,%s)", amount_micros, actor, reason)
    return status(store)


def status(store):
    """Report the signed monthly allowance, this month's reservations and the approved routes."""
    policy = store.query("human", "SELECT * FROM rm.project_model_limits ORDER BY sequence_no DESC LIMIT 1")
    month, = store.query("human", """
        SELECT date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date::text AS period,
           coalesce((SELECT reserved_microusd FROM rm.project_model_months
                     WHERE period = date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date), 0)
           AS reserved_microusd
    """)
    routes = store.query("human", """
        SELECT DISTINCT ON (route_sha256) * FROM rm.project_model_tariffs ORDER BY route_sha256, sequence_no DESC
    """)
    return {"policy": _usd_fields(policy[0]) if policy else None, "month": _usd_fields(month),
            "routes": [_usd_fields(row) for row in routes]}
