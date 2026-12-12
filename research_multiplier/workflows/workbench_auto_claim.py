"""Turn one bounded human authorization into one existing Squad run."""

import json
from time import time
from uuid import UUID

from research_multiplier.policy import project_budget
from research_multiplier.protocol.serialization import fingerprint

from . import workbench_agent_eligibility as eligibility
from . import workbench_agent_work as work
from . import workbench_research_issues as issues
from . import workbench_squad_runs as squads

_MAX_CANDIDATES = 12
_PENDING_PAGE = 20
_REQUEST_FIELDS = {"run_id", "offer_id", "squad_ids"}


def _request(document, *, approve=False):
    required = _REQUEST_FIELDS | ({"token", "confirm_external"} if approve else set())
    if not isinstance(document, dict) or document.keys() - {"required_tools"} != required:
        raise work.AgentWorkError("invalid")
    selected = document["squad_ids"]
    if not isinstance(selected, list) or not 1 <= len(selected) <= _MAX_CANDIDATES:
        raise work.AgentWorkError("invalid")
    squad_ids = sorted(work._uuid(value) for value in selected)
    if len(set(squad_ids)) != len(squad_ids):
        raise work.AgentWorkError("invalid")
    tools = eligibility._validated_tools(document.get("required_tools"))
    if set(tools) - eligibility.DEFAULT_TOOLS:
        raise work.AgentWorkError("capabilityUnavailable")
    if approve and document["confirm_external"] is not False:
        raise work.AgentWorkError("confirmation")
    return {"run_id": work._uuid(document["run_id"]), "offer_id": work._uuid(document["offer_id"]),
            "squad_ids": squad_ids, "required_tools": list(tools)}


def _installed(store):
    return store.query("human", """
        SELECT to_regprocedure('rm.read_work_auto_claim(uuid)') IS NOT NULL AS installed
    """)[0]["installed"]


def _require_available(store):
    if not _installed(store):
        raise work.AgentWorkError("upgrade")


def _get(store, call, *args):
    return work._query(store, "human", call, *args)


def _summary(row):
    keys = ("id", "offer_id", "state", "run_id", "executor_id", "created_at", "updated_at", "reason")
    result = {key: row[key] for key in keys if key in row}
    for candidate in row.get("terms", {}).get("candidates", ()):
        if row.get("executor_id") == _executor(candidate):
            result["match_reasons"] = candidate.get("match_reasons", [])
            break
    return result


def _executor(candidate):
    return candidate["plan"]["roles"]["executor"]["agent_id"]


def _candidate_request(request, squad_id):
    return {"run_id": request["run_id"], "offer_id": request["offer_id"], "squad_id": squad_id}


class AutoClaims:
    def __init__(self, runs, current_observations):
        self.runs = runs
        self.current_observations = current_observations
        self.after_id = None

    def _matches(self, store, offer_id, tools):
        return eligibility.preview_offer_eligibility(
            store, self.runs.agents.agents, self.runs.agents.registry,
            {"offer_id": offer_id, "allow_external": False, "require_scheduler": True, "required_tools": tools},
            self.current_observations,
        )

    def _prepare(self, store, request):
        work._require_runtime()
        matches = self._matches(store, request["offer_id"], request["required_tools"])
        eligible = {row["agent_id"]: row for row in matches["eligible"]}
        ineligible = {row["agent_id"]: row for row in matches["ineligible"]}
        order = {row["agent_id"]: index for index, row in enumerate(matches["eligible"])}
        configured = {row["id"]: row for row in self.runs.squads.snapshot()["squads"]}
        budget = project_budget.status(store)
        candidates, disclosed, snapshots, excluded = [], [], [], []
        included = set()

        for squad_id in request["squad_ids"]:
            saved = configured.get(squad_id)
            if saved is None:
                excluded.append({"squad_id": squad_id, "reason": "team_squads.missing"})
                continue
            executor = saved["executor_id"]
            if executor not in eligible:
                reasons = ineligible.get(executor, {}).get("reason_codes", ["identity.not_found"])
                excluded.append({"squad_id": squad_id, "reason": reasons[0], "reasons": reasons})
                continue
            try:
                plan, scopes, direction, instructions, snapshot = self.runs._resolve(
                    store, _candidate_request(request, squad_id),
                )
                if any(scope["external"] for scope in scopes.values()):
                    raise work.AgentWorkError("confirmation")
                if _executor({"plan": plan}) != executor or scopes["executor"]["agent_revision"] != (
                    eligible[executor]["agent_revision"]
                ):
                    raise work.AgentWorkError("stale")
                self._check_budget(budget, plan, scopes, direction, instructions, snapshot)
            except squads._AUTH_ERRORS as error:
                excluded.append({"squad_id": squad_id, "reason": getattr(error, "code", str(error))})
                continue
            # An executor can hold one place in this authorization. Each place
            # also binds a particular independent reviewer and template revision.
            if executor in included:
                raise work.AgentWorkError("invalid")
            included.add(executor)
            reasons = eligible[executor]["reason_codes"]
            candidates.append({"plan": plan, "scopes": scopes, "match_reasons": reasons})
            disclosed.append({
                "squad_id": squad_id, "executor_id": executor,
                "reviewer_id": scopes["reviewer"]["agent_id"], "match_reasons": reasons,
                "scopes": scopes,
                "outgoing": {"direction": direction, "input_pins": plan["offer"]["inputs"],
                             "role_instructions": instructions, "prior_run_deliveries": True,
                             "source_snapshot": plan.get("source_snapshot")},
            })
            if snapshot is not None:
                snapshots.append((snapshot, plan["source_snapshot"]["sha256"]))

        terms = {"request_sha256": fingerprint(request), "offer_fingerprint": matches["offer_fingerprint"],
                 "candidates": candidates, "required_tools": request["required_tools"]}
        disclosed.sort(key=lambda row: order[row["executor_id"]])
        return terms, disclosed, snapshots, excluded

    @staticmethod
    def _check_budget(budget, plan, scopes, direction, instructions, snapshot):
        policy = budget["policy"]
        if not policy or policy["monthly_microusd"] is None:
            return
        tariffs = {row["route_sha256"]: row for row in budget["routes"]}
        reserved = budget["month"]["reserved_microusd"]
        # An executor alone cannot complete the issue. Admit a candidate only
        # when the first execution and independent review fit the allowance.
        for stage, role in (("execute", "executor"), ("review", "reviewer")):
            scope = scopes[role]
            tariff = tariffs.get(scope["billing_route_sha256"])
            if tariff is None or scope["limits"]["max_output_tokens"] > tariff["max_output_tokens"]:
                raise work.AgentWorkError("configuration")
            payload = squads.stage_payload(plan, stage, direction, instructions, [])
            outgoing = payload["user"]
            if snapshot is not None:
                outgoing = {**outgoing, "source_files": squads._source_text(snapshot["source_files"])}
            # The transport also serializes structured input as compact UTF-8.
            # The reviewer will additionally receive the actual delivery.
            body = json.dumps(outgoing, ensure_ascii=False, separators=(",", ":"))
            input_bytes = len(payload["system"].encode()) + len(body.encode())
            if input_bytes > tariff["max_input_bytes"]:
                raise work.AgentWorkError("configuration")
            reserved += tariff["maximum_microusd"]
        if reserved > policy["monthly_microusd"]:
            raise work.AgentWorkError("project_budget_exhausted")

    def preview(self, store, document):
        _require_available(store)
        request = _request(document)
        terms, candidates, _, excluded = self._prepare(store, request)
        token = None
        if candidates:
            expiry = int(time()) + work._TOKEN_SECONDS
            approval = {"kind": "work-auto-claim-v1", **request, "terms": terms, "external": False}
            token = f"{expiry}.{self.runs.agents._signature(expiry, store, approval)}"
        return {**request, "token": token, "candidates": candidates, "excluded": excluded,
                "max_calls": 4, "max_rework": 1}

    def authorize(self, store, document):
        _require_available(store)
        request = _request(document, approve=True)
        identifier = UUID(request["run_id"])
        # Serialize replay before re-evaluating eligibility or checking the
        # ephemeral preview token. Every writer of this authorization key uses
        # the identical transaction lock.
        _get(store, "SELECT pg_advisory_xact_lock(hashtextextended(%s::text, 9086)) AS result", identifier)
        existing = _get(store, "SELECT rm.read_work_auto_claim(%s) AS result", identifier)
        if existing is not None:
            if existing["terms"]["request_sha256"] != fingerprint(request):
                raise work.AgentWorkError("stale")
            return {"authorization": _summary(existing)}

        terms, candidates, snapshots, _ = self._prepare(store, request)
        if not candidates:
            raise work.AgentWorkError("stale")
        approval = {"kind": "work-auto-claim-v1", **request, "terms": terms, "external": False}
        self.runs.agents._verify_approval(store, document, approval)
        for snapshot, expected_digest in snapshots:
            try:
                if work._artifacts().put(snapshot)["sha256"] != expected_digest:
                    raise ValueError("Snapshot no longer matches its approved digest.")
            except (OSError, ValueError):
                raise work.AgentWorkError("deliveryUnavailable") from None
        row = _get(store, "SELECT rm.authorize_work_auto_claim(%s,%s,%s) AS result",
                   identifier, UUID(request["offer_id"]), store.json(terms))
        return {"authorization": _summary(row)}

    def revoke(self, store, document):
        _require_available(store)
        if not isinstance(document, dict) or document.keys() != {"run_id"}:
            raise work.AgentWorkError("invalid")
        row = _get(store, "SELECT rm.revoke_work_auto_claim(%s) AS result",
                   UUID(work._uuid(document["run_id"])))
        if row is None:
            raise work.AgentWorkError("missing")
        return {"authorization": _summary(row)}

    def read_pending(self, store):
        """Return one bounded board summary without candidate contents or per-issue reads."""
        _require_available(store)
        authorizations = []
        after_id = None
        while True:
            rows = _get(store, """
                SELECT coalesce(jsonb_agg(
                    jsonb_build_object('id', item->'id', 'offer_id', item->'offer_id',
                                       'state', item->'state', 'run_id', item->'run_id')
                    ORDER BY item->>'id'
                ), '[]'::jsonb) AS result
                FROM jsonb_array_elements(rm.list_work_auto_claims(NULL, %s::uuid)) item
            """, after_id)
            authorizations.extend(rows)
            if len(rows) < _PENDING_PAGE:
                return {"authorizations": authorizations}
            after_id = UUID(rows[-1]["id"])

    def read(self, store, offer_id):
        _require_available(store)
        rows = self._list(store, offer_id=offer_id)
        authorizations = []
        for row in rows:
            item = _summary(row)
            if row["state"] == "pending":
                try:
                    if self._current_candidate(store, row) is None:
                        item["reason"] = "no_current_candidate"
                except eligibility.EligibilityError as error:
                    item["reason"] = str(error)
            authorizations.append(item)
        return {"authorizations": authorizations}

    @staticmethod
    def _list(store, *, offer_id=None, after_id=None):
        return _get(store, "SELECT rm.list_work_auto_claims(%s::uuid,%s::uuid) AS result", offer_id, after_id)

    def _current_candidate(self, store, row):
        terms = row["terms"]
        matches = self._matches(store, row["offer_id"], terms["required_tools"])
        if matches["offer_fingerprint"] != terms["offer_fingerprint"]:
            return None
        authorized = {_executor(candidate): candidate for candidate in terms["candidates"]}
        budget = project_budget.status(store)
        for match in matches["eligible"]:
            candidate = authorized.get(match["agent_id"])
            if candidate is None or candidate["scopes"]["executor"]["agent_revision"] != match["agent_revision"]:
                continue
            plan, scopes = candidate["plan"], candidate["scopes"]
            request = _candidate_request({"run_id": row["id"], "offer_id": row["offer_id"]}, plan["squad"]["id"])
            try:
                current_plan, current_scopes, direction, instructions, snapshot = self.runs._resolve(store, request, approved_plan=plan)
                if current_plan == plan and current_scopes == scopes:
                    self._check_budget(budget, plan, scopes, direction, instructions, snapshot)
                    return UUID(match["agent_id"])
            except squads._AUTH_ERRORS:
                # Try another expressly approved candidate. Never expand the
                # approved set or run with an altered profile or connection.
                continue
        return None

    def poll(self, store):
        """Claim at most one authorization and allow the ordinary queue to run it."""
        if not _installed(store):
            return False
        rows = self._list(store, after_id=self.after_id)
        for row in rows:
            self.after_id = UUID(row["id"])
            try:
                executor = self._current_candidate(store, row)
                if executor is not None and _get(
                    store, "SELECT rm.claim_work_auto_claim(%s,%s) AS result", self.after_id, executor,
                ):
                    return True
            except (eligibility.EligibilityError, issues.ResearchIssuePreviewError):
                # An invalid authorization cannot block other offers.
                continue
            except work.AgentWorkError as error:
                if error.code not in {"missing", "stale"}:
                    raise
        if len(rows) < _PENDING_PAGE:
            self.after_id = None
        return False
