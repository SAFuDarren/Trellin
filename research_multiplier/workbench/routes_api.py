"""Private /api/* GET and POST declarative route tables grouped by workbench resource domain."""

from collections.abc import Callable
from http import HTTPStatus
from typing import Any, NamedTuple
from urllib.parse import parse_qs

from research_multiplier.workflows import (
    claim_references,
    desktop_intake_confirm,
    intake_fidelity,
    proof_graph,
    release_updates,
    research_dispatch,
    work_result_premise,
    workbench_agent_eligibility,
    workbench_agent_work,
    workbench_agents,
    workbench_automation,
    workbench_conversation_activity,
    workbench_conversations,
    workbench_coordinator,
    workbench_goal_review,
    workbench_intake,
    workbench_lemma_plans,
    workbench_library,
    workbench_notifications,
    workbench_methods,
    workbench_preferences,
    workbench_premises,
    workbench_project_canvas,
    workbench_proof_drafts,
    workbench_proof_note_pins,
    workbench_proof_tasks,
    workbench_reading,
    workbench_research_issues,
    workbench_results,
    workbench_role_models,
    workbench_sections,
    workbench_skills,
    workbench_squad_runs,
    workbench_squads,
    workbench_theorems,
)

from .errors import (
    AGENT_WORK_ROUTE,
    AUTOMATION_ROUTE,
    BadRequest,
    CONVERSATION_ARCHIVE,
    CONVERSATION_CREATE,
    GOAL_RELATED_ROUTE,
    GOAL_REVIEW_ROUTE,
    GOAL_SELECT_ROUTE,
    INTAKE_GRANTS,
    INTAKE_REVIEW_CONFIRM_ROUTE,
    INTAKE_REVIEW_FIDELITY_ROUTE,
    INTAKE_REVIEW_ROUTE,
    LEAN_SETUP_PREPARE_ROUTE,
    LEAN_SETUP_ROUTE,
    LEMMA_PLAN_ROUTE,
    MODEL_BUDGET_ROUTE,
    NOTIFICATIONS_ROUTE,
    PROJECT_CANVAS_ACTIVE_AGENTS,
    PROJECT_CANVAS_CLAIMS,
    PROJECT_CANVAS_DISPATCH,
    PROJECT_CANVAS_FOUNDATIONS,
    PROJECT_CANVAS_IDEAS,
    PROJECT_CANVAS_ROUTE,
    PROJECT_WRITES,
    PROOF_DRAFT_DISCARD,
    PROOF_DRAFT_ROUTE,
    PROOF_NOTE_PINS,
    RESEARCH_ISSUE_ELIGIBILITY_ROUTE,
    ROLE_MODELS_ROUTE,
    SOURCE_WRITEBACK_CONSENT_ROUTE,
    SQUAD_RUNS_ROUTE,
    TEAM_AGENTS_ROUTE,
    TEAM_SQUADS_ROUTE,
    WORKING_PREFERENCES_ROUTE,
)
from .params import (
    MAX_PROJECT_BYTES,
    parse_guidance_body,
    parse_proof_draft_body,
    parse_review_body,
    proof_draft_query,
    reference_parameter,
    results_page_parameters,
    uuid_parameters,
)
from .routes_v1 import activity_snapshot


class Attachment(NamedTuple):
    filename: str
    body: bytes


class HttpOutcome(NamedTuple):
    status: HTTPStatus
    payload: Any


class RouteSpec(NamedTuple):
    handler: Callable[..., Any]
    operation_id: str | None = None


def _no_query(route, message="This endpoint does not take parameters."):
    if route.query:
        raise BadRequest(message)


def _read_no_query(module, attr, message="This endpoint does not take parameters."):
    def _handle(handler, route):
        _no_query(route, message)
        return handler.server.read(getattr(module, attr))

    return _handle


def _read_uuids(module, attr, *names, extra=None):
    def _handle(handler, route):
        values = uuid_parameters(route.query, *names)
        action = module if attr is None else getattr(module, attr)
        if extra is not None:
            return handler.server.read(action, *values, extra(handler))
        return handler.server.read(action, *values)

    return _handle


def _read_page(module, attr, *, with_sources=False):
    def _handle(handler, route):
        limit, cursor = results_page_parameters(route.query)
        action = getattr(module, attr)
        if with_sources:
            return handler.server.read(action, limit, cursor, handler.server.current_source_observations)
        return handler.server.read(action, limit, cursor)

    return _handle


def _write_body(module, attr, limit=None):
    def _handle(handler):
        body = handler._body() if limit is None else handler._body(limit)
        return handler.server.write(getattr(module, attr), body)

    return _handle


def _read_body(module, attr, limit=None):
    def _handle(handler):
        body = handler._body() if limit is None else handler._body(limit)
        return handler.server.read(getattr(module, attr), body)

    return _handle


# ---- Domain GET handlers ----


def _get_source_observations(handler, route):
    observer = handler.server.source_observer
    if route.query == "view=work-inputs":
        return handler.server.read(workbench_research_issues.read_work_inputs, observer)
    _no_query(route)
    if observer is None:
        return {"source_id": None, "revision": None, "status": "inactive", "files": [], "generation": 0}
    return observer.snapshot()


def _get_release_updates(handler, route):
    _no_query(route)
    return handler.server.release_updates.snapshot()


def _get_doctor(handler, route):
    if route.query not in ("", "fresh=1"):
        raise BadRequest("Use fresh=1 to repeat the check.")
    return handler.server.doctor(fresh=route.query == "fresh=1")


def _get_lean_setup(handler, route):
    _no_query(route, "lean_setup.invalid")
    return handler.server.lean_setup_status()


def _get_model_connections(handler, route):
    if route.query not in {"", "scope=squad"}:
        raise BadRequest("connection.invalid")
    rows = handler.server.connections.list()
    if not route.query:
        # Existing selectors expect saved connections to be external.
        rows = [row for row in rows if row["provider"] != "ollama-native"]
    return {"connections": rows}


def _get_native_model_connections(handler, route):
    _no_query(route, "connection.invalid")
    return {"providers": handler.server.connections.native()}


def _get_role_models(handler, route):
    _no_query(route, "role_models.invalid")
    return handler.server.role_models.read(handler.server.connections)


def _get_source_mode(handler, route):
    _no_query(route)
    return handler.server.read(workbench_squad_runs.project_source_mode, handler.server.source_observer)


def _get_auto_claim(handler, route):
    if not route.query:
        return handler.server.read(handler.server.auto_claims.read_pending)
    (offer_id,) = uuid_parameters(route.query, "offer")
    return handler.server.read(handler.server.auto_claims.read, offer_id)


def _get_source_workspace(handler, route):
    _no_query(route)
    return handler.server.read(workbench_squad_runs.project_source_workspace, handler.server.source_observer)


def _get_writeback_consent(handler, route):
    _no_query(route)
    return handler.server.read(workbench_squad_runs.read_writeback_consent, handler.server.workspace)


def _get_reviewed_patch(handler, route):
    by_task = route.query.startswith("task=")
    (identifier,) = uuid_parameters(route.query, "task" if by_task else "run")
    return handler.server.read(handler.server.squad_runs.read_reviewed_patch, identifier, by_task)


def _get_reviewed_patch_download(handler, route):
    (identifier,) = uuid_parameters(route.query, "run")
    body = handler.server.read(workbench_squad_runs.reviewed_patch_bytes, identifier)
    return Attachment(f"reviewed-patch-{identifier}.patch", body)


def _get_squad_runs(handler, route):
    if route.query.startswith("run="):
        return handler.server.read(workbench_squad_runs.read_run, *uuid_parameters(route.query, "run"))
    offer = uuid_parameters(route.query, "offer")[0] if route.query else None
    return handler.server.read(workbench_squad_runs.list_runs, offer)


def _get_team_squads(handler, route):
    if not route.query:
        return handler.server.team_squads.snapshot()
    squad, offer = uuid_parameters(route.query, "squad", "offer")
    return handler.server.read(
        handler.server.team_squads.preview,
        squad,
        offer,
        handler.server.team_agents,
        handler.server.connections,
        handler.server.current_source_observations,
    )


def _get_team_agents(handler, route):
    _no_query(route, "team_agents.invalid")
    return {"agents": handler.server.team_agents.list()}


def _get_team_agent_history(handler, route):
    (agent_id,) = uuid_parameters(route.query, "agent")
    return handler.server.team_agents.instruction_history(agent_id)


def _get_team_skills(handler, route):
    _no_query(route, "team_skills.invalid")
    return handler.server.team_skills.list(agents=handler.server.team_agents.list())


def _post_team_skills_preview(handler):
    return handler.server.team_skills.preview_import(handler._body(workbench_skills.MAX_REQUEST_BYTES))


def _post_team_skills_save(handler):
    return handler.server.team_skills.save(handler._body(workbench_skills.MAX_REQUEST_BYTES))


def _post_team_skills_delete(handler):
    return handler.server.team_skills.delete(handler._body(1024))


def _get_team_runtimes_presence(handler, route):
    _no_query(route, "team_skills.invalid")
    return handler.server.team_skills.runtime_presence(handler.server.connections)


def _get_working_preferences(handler, route):
    if route.query not in ("", "include_disabled=1", "include_disabled=0"):
        raise BadRequest("working_preferences.invalid")
    return handler.server.working_preferences.list(include_disabled=route.query != "include_disabled=0")


def _post_working_preferences_save(handler):
    return handler.server.working_preferences.save(handler._body(workbench_preferences.MAX_REQUEST_BYTES))


def _post_working_preferences_toggle(handler):
    return handler.server.working_preferences.set_enabled(handler._body(1024))


def _post_working_preferences_delete(handler):
    return handler.server.working_preferences.delete(handler._body(1024))


def _post_working_preferences_learning(handler):
    return handler.server.working_preferences.set_learning_enabled(handler._body(1024))


def _post_working_preferences_extract(handler):
    handler._body(1024)
    return handler.server.read(handler.server.working_preferences.extract_from_store)


def _get_notifications(handler, route):
    _no_query(route, "notifications.invalid")
    return handler.server.read(handler.server.notifications.snapshot)


def _post_reminder_save(handler):
    return handler.server.notifications.save_reminder(handler._body(workbench_notifications.MAX_REQUEST_BYTES))


def _post_reminder_snooze(handler):
    return handler.server.notifications.snooze_reminder(handler._body(1024))


def _post_reminder_cancel(handler):
    return handler.server.notifications.cancel_reminder(handler._body(1024))


def _post_notification_state(handler):
    return handler.server.notifications.update_notification(handler._body(1024))


def _post_notification_preferences(handler):
    return handler.server.notifications.save_preferences(handler._body(2048))


def _get_research_methods(handler, route):
    params = parse_qs(route.query, keep_blank_values=True) if route.query else {}
    if not set(params).issubset({"period", "sources", "include_removed"}):
        raise BadRequest("research_methods.invalid")
    period = params["period"][0] if "period" in params else None
    sources = None
    if "sources" in params:
        raw = params["sources"][0].strip()
        sources = [part.strip() for part in raw.split(",") if part.strip()]
    include_removed = False
    if "include_removed" in params:
        flag = params["include_removed"][0]
        if flag not in ("0", "1"):
            raise BadRequest("research_methods.invalid")
        include_removed = flag == "1"
    return handler.server.read(
        lambda store: handler.server.research_methods.review(
            store, period=period, included_sources=sources, include_removed=include_removed
        )
    )


def _post_research_methods_scope(handler):
    return handler.server.research_methods.save_scope(handler._body(2048))


def _post_research_methods_override(handler):
    return handler.server.research_methods.save_override(handler._body(workbench_methods.MAX_REQUEST_BYTES))


def _post_research_methods_remove(handler):
    return handler.server.research_methods.set_removed(handler._body(2048))


def _get_coordinator_plans(handler, route):
    thread_id = uuid_parameters(route.query, "thread_id")[0] if route.query else None
    return handler.server.coordinator.list_plans(thread_id=thread_id)


def _post_coordinator_plan_create(handler):
    return handler.server.coordinator.create_plan(
        handler._body(workbench_coordinator.MAX_REQUEST_BYTES),
        agents=handler.server.team_agents.list(),
        preferences_store=handler.server.working_preferences,
    )


def _post_coordinator_plan_approve(handler):
    return handler.server.coordinator.approve(handler._body(workbench_coordinator.MAX_REQUEST_BYTES))


def _post_coordinator_step_update(handler):
    return handler.server.coordinator.update_step(
        handler._body(workbench_coordinator.MAX_REQUEST_BYTES),
        notifications_store=handler.server.notifications,
    )


def _get_reading_workspace(handler, route):
    params = parse_qs(route.query, keep_blank_values=True) if route.query else {}
    if not set(params).issubset({"triage", "q"}):
        raise BadRequest("reading.invalid")
    triage = params["triage"][0] if "triage" in params else None
    query = params["q"][0] if "q" in params else None
    return handler.server.reading.snapshot(triage=triage, query=query)


def _post_reading_source(handler):
    return handler.server.reading.save_source(handler._body(workbench_reading.MAX_REQUEST_BYTES))


def _post_reading_ingest(handler):
    document = handler._body(workbench_reading.MAX_REQUEST_BYTES)
    claims = []
    try:
        index = handler.server.read(proof_graph.canvas_claim_index)
        if isinstance(index, dict) and isinstance(index.get("claims"), list):
            claims = index["claims"]
    except Exception:
        claims = []
    return handler.server.reading.ingest_paper(document, claims=claims)


def _post_reading_triage(handler):
    return handler.server.reading.triage_paper(handler._body(workbench_reading.MAX_REQUEST_BYTES))


def _post_reading_remark(handler):
    return handler.server.reading.add_remark(handler._body(workbench_reading.MAX_REQUEST_BYTES))


def _post_reading_promote(handler):
    document = handler._body(workbench_reading.MAX_REQUEST_BYTES)
    return handler.server.read(
        lambda store: handler.server.reading.promote_to_idea(
            document,
            project_canvas=handler.server.project_canvas,
            validate_claims=lambda identifiers: proof_graph.visible_claim_ids(store, identifiers),
        )
    )


def _get_agent_work(handler, route):
    if route.query:
        return handler.server.read(workbench_agent_work.private_task_detail, *uuid_parameters(route.query, "task"))
    return handler.server.agent_work_tasks()


def _get_conversations(handler, route):
    claim = uuid_parameters(route.query, "claim_id")[0] if route.query else None
    return handler.server.read(
        lambda store: workbench_conversations.threads(
            store, handler.server.team_agents, claim, activity=handler.server.conversation_activity
        )
    )


def _get_conversation_thread(handler, route):
    (thread_id,) = uuid_parameters(route.query, "thread_id")
    return handler.server.read(
        lambda store: workbench_conversations.thread(
            store, handler.server.team_agents, thread_id, activity=handler.server.conversation_activity
        )
    )


def _get_project_canvas(handler, route):
    _no_query(route, "project_canvas.invalid")
    return handler.server.project_canvas.snapshot()


def _get_project_canvas_ideas(handler, route):
    if route.query == "view=visibility":
        return handler.server.read(workbench_project_canvas.idea_visibility, handler.server.project_canvas)
    if route.query not in ("", "include_archived=1", "include_archived=0"):
        raise BadRequest("project_canvas.invalid")
    return handler.server.project_canvas.ideas(include_archived=route.query == "include_archived=1")


def _get_project_canvas_intake(handler, route):
    _no_query(route, "project_canvas.invalid")
    return desktop_intake_confirm.map_input(handler.server.workspace)


def _get_project_intake_models(handler, route):
    _no_query(route)
    return workbench_intake.models()


def _get_intake_grants(handler, route):
    _no_query(route)
    return handler.server.read(handler.server.public_intake.grants)


def _get_claims(handler, route):
    _no_query(route)
    return {**handler.server.read(proof_graph.claim_index), "claim_id": handler.server.claim_id}


def _get_delivery_attachments(handler, route):
    limit, cursor, claim_id = results_page_parameters(route.query, reference="claim")
    return handler.server.read(workbench_results.list_delivery_attachments, claim_id, limit, cursor)


def _get_proof_note_pin(handler, route):
    try:
        fields = parse_qs(route.query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
    except ValueError:
        raise BadRequest("proof_note_pins.invalid") from None
    if any(len(values) != 1 for values in fields.values()):
        raise BadRequest("proof_note_pins.invalid")
    return handler.server.read(workbench_proof_note_pins.note, {key: values[0] for key, values in fields.items()})


def _get_proof_draft(handler, route):
    claim_id, node_id = proof_draft_query(route.query)
    return handler.server.read(workbench_proof_drafts.read, claim_id, node_id)


def _get_proof_task(handler, route):
    return handler.server.proof_task(*uuid_parameters(route.query, "claim"))


def _get_claim_code(handler, route):
    return handler.server.read(claim_references.resolve, reference_parameter(route.query))


# ---- Domain POST helpers & handlers ----


def _connection_handler(method):
    def _handle(handler):
        document = handler._body()
        registry = handler.server.connections
        if method == "add":
            return registry.add(document)
        if method == "add_native":
            return registry.add_native(document)
        if not isinstance(document, dict) or document.keys() != {"id"}:
            raise BadRequest("connection.invalid")
        if method == "test":
            return registry.test(document["id"])
        registry.remove(document["id"])
        return {"removed": True}

    return _handle


def _proof_draft_write(handler):
    discard = handler.path == PROOF_DRAFT_DISCARD
    values, text = parse_proof_draft_body(handler._body(), discard=discard)
    if discard:
        return handler.server.write(workbench_proof_drafts.discard, *values)
    return handler.server.write(workbench_proof_drafts.save, *values, text)


def _post_release_updates(handler):
    document = handler._body(512)
    try:
        return HttpOutcome(HTTPStatus.OK, handler.server.release_updates.apply(document))
    except release_updates.SettingsUnavailable as error:
        return HttpOutcome(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)})
    except ValueError as error:
        raise BadRequest(str(error)) from None


def _post_scope_premise_decision(handler):
    return handler.server.write(
        work_result_premise.decide,
        handler._body(16_384),
        handler.server.current_source_observations,
        handler.server._offer_source_inputs,
    )


def _post_delivery_placement_decision(handler):
    return handler.server.write(
        workbench_results.decide_delivery_placement,
        handler._body(1024),
        handler.server.current_source_observations,
        handler.server._offer_source_inputs,
    )


def _post_guidance(handler):
    return handler.server.add_guidance(*parse_guidance_body(handler._body()))


def _post_review(handler):
    return handler.server.write(workbench_sections.review, *parse_review_body(handler._body()))


def _post_proof_task_start(handler):
    return handler.server.start_proof_task(handler._body())


def _post_automation_approve(handler):
    return handler.server.approve_automation(handler._body())


def _post_lemma_plan(handler):
    return handler.server.verify_lemma_plan(handler._body(workbench_lemma_plans.MAX_REQUEST_BYTES))


def _post_intake_review_fidelity(handler):
    return handler.server.review_intake_fidelity(handler._body(intake_fidelity.MAX_REQUEST_BYTES))


def _post_project_canvas(handler):
    document = handler._body(workbench_project_canvas.MAX_REQUEST_BYTES)
    return handler.server.read(workbench_project_canvas.apply, handler.server.project_canvas, document)


def _post_project_canvas_ideas(handler):
    document = handler._body(workbench_project_canvas.MAX_IDEA_REQUEST_BYTES)
    return handler.server.read(workbench_project_canvas.apply_idea, handler.server.project_canvas, document)


def _intake_grant_handler(method):
    def _handle(handler):
        action = getattr(handler.server.public_intake, method)
        return handler.server.read(action, handler._body(MAX_PROJECT_BYTES))

    return _handle


def _post_public_draft(handler):
    return handler.server.write_project(handler.server.public_intake.draft, handler._body(MAX_PROJECT_BYTES))


def _project_write_handler(path):
    action = PROJECT_WRITES[path]

    def _handle(handler):
        document = handler._body(MAX_PROJECT_BYTES)
        if not isinstance(document, dict):
            raise BadRequest("intake.invalid")
        return handler.server.write_project(action, document)

    return _handle


def _post_conversation_create(handler):
    return handler.server.write(workbench_conversations.create, handler.server.team_agents, handler._body())


def _post_conversation_preview(handler):
    return handler.server.read(handler.server.discussions.preview, handler._body(64_000))


def _post_conversation_send(handler):
    return handler.server.send_conversation(handler._body(64_000))


def _post_conversation_activity(handler):
    return handler.server.read(
        workbench_conversations.record_activity,
        handler.server.conversation_activity,
        handler.server.team_agents,
        handler._body(workbench_conversation_activity.MAX_REQUEST_BYTES),
    )


def _post_agent_work_preview(handler):
    return handler.server.read(handler.server.agent_work.preview, handler._body(workbench_agent_work.MAX_REQUEST_BYTES))


def _post_agent_work_start(handler):
    return handler.server.dispatch_agent_work(
        handler.server.agent_work.start, handler._body(workbench_agent_work.MAX_REQUEST_BYTES)
    )


def _post_agent_work_retry_preview(handler):
    return handler.server.read(handler.server.agent_work.preview_retry, handler._body())


def _post_agent_work_retry(handler):
    return handler.server.dispatch_agent_work(handler.server.agent_work.retry, handler._body())


def _post_lean_setup_prepare(handler):
    document = handler._body(1024)
    if not isinstance(document, dict) or document.keys() - {"fetch_mathlib"}:
        raise BadRequest("lean_setup.invalid")
    fetch_mathlib = document.get("fetch_mathlib", False)
    if type(fetch_mathlib) is not bool:
        raise BadRequest("lean_setup.invalid")
    return handler.server.prepare_lean_setup(fetch_mathlib=fetch_mathlib)


def _post_source_mode(handler):
    return handler.server.write(
        workbench_squad_runs.project_source_mode, handler.server.source_observer, handler._body(1024)
    )


def _post_writeback_consent(handler):
    return handler.server.write(
        workbench_squad_runs.update_writeback_consent, handler.server.workspace, handler._body(4096)
    )


def _post_apply_writeback(handler):
    return handler.server.apply_reviewed_patch(handler._body(1024))


def _retire_directory_handler(confirm):
    def _handle(handler):
        return handler.server.retire_run_directory(handler._body(1024), confirm=confirm)

    return _handle


def _post_auto_claim_preview(handler):
    return handler.server.read(handler.server.auto_claims.preview, handler._body(4096))


def _post_auto_claim_authorize(handler):
    response = handler.server.write(handler.server.auto_claims.authorize, handler._body(4096))
    handler.server._squad_wakeup.set()
    return response


def _post_auto_claim_revoke(handler):
    return handler.server.write(handler.server.auto_claims.revoke, handler._body(1024))


def _post_squad_runs_preview(handler):
    return handler.server.read(handler.server.squad_runs.preview, handler._body())


def _post_squad_runs_approve(handler):
    response = handler.server.write(handler.server.squad_runs.approve, handler._body())
    handler.server._squad_wakeup.set()
    return response


def _post_team_squads_save(handler):
    document = handler._body(workbench_squads.MAX_REQUEST_BYTES)
    return {"squad": handler.server.team_squads.save(document, handler.server.team_agents)}


def _post_team_squads_preset_save(handler):
    document = handler._body(workbench_squads.MAX_REQUEST_BYTES)
    return {"preset": handler.server.team_squads.save_preset(document)}


def _post_team_squads_preset_delete(handler):
    return handler.server.team_squads.delete_preset(handler._body(1024))


def _post_team_squads_propose(handler):
    return handler.server.read(handler.server.squad_runs.propose_issue, handler._body(4096))


def _post_team_agents_save(handler):
    document = handler._body(workbench_agents.MAX_REQUEST_BYTES)
    return {"agent": handler.server.team_agents.save(document, handler.server.connections)}


def _post_team_agents_draft_preview(handler):
    document = handler._body(workbench_agents.MAX_REQUEST_BYTES)
    return handler.server.team_agents.draft_preview(document, handler.server.connections)


def _post_team_agents_draft(handler):
    document = handler._body(workbench_agents.MAX_REQUEST_BYTES)
    return handler.server.team_agents.draft_profile(
        document,
        handler.server.connections,
        skills_library=handler.server.team_skills,
    )


def _post_research_issue_eligibility(handler):
    document = handler._body(workbench_agent_eligibility.MAX_REQUEST_BYTES)
    return handler.server.read(
        workbench_agent_eligibility.preview_offer_eligibility,
        handler.server.team_agents,
        handler.server.connections,
        document,
        handler.server.current_source_observations,
    )


def _post_role_models(handler):
    document = handler._body(workbench_role_models.MAX_REQUEST_BYTES)
    return handler.server.role_models.save(document, handler.server.connections)


# ---- Declarative route tables: path -> (handler, OpenAPI operationId) ----

GET_ROUTES = {
    "/api/source-observations": RouteSpec(_get_source_observations, "getSourceObservations"),
    "/api/release-updates": RouteSpec(_get_release_updates, "getReleaseUpdates"),
    "/api/doctor": RouteSpec(_get_doctor, "getDoctorReport"),
    LEAN_SETUP_ROUTE: RouteSpec(_get_lean_setup, "getLeanSetupStatus"),
    "/api/model-connections": RouteSpec(_get_model_connections, "listModelConnections"),
    "/api/model-connections/native": RouteSpec(_get_native_model_connections, "listNativeModelProviders"),
    ROLE_MODELS_ROUTE: RouteSpec(_get_role_models, "getRoleModels"),
    SQUAD_RUNS_ROUTE + "/source-mode": RouteSpec(_get_source_mode, "getSquadSourceMode"),
    SQUAD_RUNS_ROUTE + "/auto-claim": RouteSpec(_get_auto_claim, "getSquadAutoClaims"),
    SQUAD_RUNS_ROUTE + "/source-workspace": RouteSpec(_get_source_workspace, "getSourceWorkspaceSummary"),
    SOURCE_WRITEBACK_CONSENT_ROUTE: RouteSpec(_get_writeback_consent, "getSourceWritebackConsent"),
    SQUAD_RUNS_ROUTE + "/source-snapshot": RouteSpec(
        _read_uuids(workbench_squad_runs, "read_source_snapshot", "run"), "getSquadSourceSnapshot"
    ),
    SQUAD_RUNS_ROUTE + "/reviewed-patch": RouteSpec(_get_reviewed_patch, "getSquadReviewedPatch"),
    SQUAD_RUNS_ROUTE + "/reviewed-patch/download": RouteSpec(
        _get_reviewed_patch_download, "downloadSquadReviewedPatch"
    ),
    SQUAD_RUNS_ROUTE: RouteSpec(_get_squad_runs, "listLegacySquadRuns"),
    TEAM_SQUADS_ROUTE: RouteSpec(_get_team_squads, "getTeamSquadsSnapshot"),
    TEAM_AGENTS_ROUTE: RouteSpec(_get_team_agents, "listTeamAgents"),
    "/api/team-agents/history": RouteSpec(_get_team_agent_history, "listTeamAgentInstructionHistory"),
    "/api/team-skills": RouteSpec(_get_team_skills, "listTeamSkills"),
    "/api/team-runtimes/presence": RouteSpec(_get_team_runtimes_presence, "getTeamRuntimePresence"),
    WORKING_PREFERENCES_ROUTE: RouteSpec(_get_working_preferences, "listWorkingPreferences"),
    "/api/research-methods": RouteSpec(_get_research_methods, "getResearchMethodsReview"),
    "/api/coordinator/plans": RouteSpec(_get_coordinator_plans, "listCoordinatorPlans"),
    AGENT_WORK_ROUTE: RouteSpec(_get_agent_work, "listLegacyAgentWork"),
    "/api/conversations": RouteSpec(_get_conversations, "listConversations"),
    "/api/conversations/thread": RouteSpec(_get_conversation_thread, "getConversationThread"),
    PROJECT_CANVAS_ROUTE: RouteSpec(_get_project_canvas, "getProjectCanvasLayout"),
    PROJECT_CANVAS_IDEAS: RouteSpec(_get_project_canvas_ideas, "listProjectCanvasIdeas"),
    PROJECT_CANVAS_ACTIVE_AGENTS: RouteSpec(
        _read_no_query(workbench_squad_runs, "active_claim_agents", "project_canvas.invalid"), "listActiveCanvasAgents"
    ),
    PROJECT_CANVAS_DISPATCH: RouteSpec(
        _read_no_query(research_dispatch, "project_map_overview", "project_canvas.invalid"), "listProjectCanvasDispatch"
    ),
    "/api/project-canvas/intake": RouteSpec(_get_project_canvas_intake, "getProjectCanvasIntake"),
    PROJECT_CANVAS_CLAIMS: RouteSpec(
        _read_no_query(proof_graph, "canvas_claim_index", "project_canvas.invalid"), "listProjectCanvasClaims"
    ),
    PROJECT_CANVAS_FOUNDATIONS: RouteSpec(
        _read_no_query(proof_graph, "canvas_foundations", "project_canvas.invalid"), "getProjectCanvasFoundations"
    ),
    "/api/project-canvas/work-results": RouteSpec(
        _read_page(workbench_results, "canvas_work_results", with_sources=True),
        "listProjectCanvasWorkResults",
    ),
    "/api/project-intake/models": RouteSpec(_get_project_intake_models, "listProjectIntakeModels"),
    INTAKE_GRANTS: RouteSpec(_get_intake_grants, "listProjectIntakeGrants"),
    "/api/claims": RouteSpec(_get_claims, "listLegacyClaims"),
    "/api/atlas": RouteSpec(_read_no_query(proof_graph, "atlas"), "getAtlas"),
    "/api/work-results": RouteSpec(_read_page(workbench_results, "list_results"), "listLegacyWorkResults"),
    "/api/work-results/detail": RouteSpec(
        _read_uuids(workbench_results, "result_detail", "task"), "getLegacyWorkResultDetail"
    ),
    "/api/work-results/squad-run": RouteSpec(
        _read_uuids(workbench_results, "squad_results", "run"), "getSquadWorkResults"
    ),
    "/api/work-results/evidence": RouteSpec(_read_page(workbench_results, "list_evidence"), "listLegacyEvidence"),
    "/api/work-results/evidence/detail": RouteSpec(
        _read_uuids(workbench_results, "evidence_detail", "evidence"), "getLegacyEvidenceDetail"
    ),
    "/api/work-results/placement-preview": RouteSpec(
        _read_uuids(
            workbench_results,
            "placement_preview",
            "offer",
            "evidence",
            extra=lambda h: h.server.current_source_observations,
        ),
        "previewWorkResultPlacement",
    ),
    "/api/work-results/delivery-placement-preview": RouteSpec(
        _read_uuids(
            workbench_results, "delivery_placement", "run", extra=lambda h: h.server.current_source_observations
        ),
        "previewDeliveryPlacement",
    ),
    "/api/work-results/scope-premise-preview": RouteSpec(
        _read_uuids(work_result_premise, "preview", "run", extra=lambda h: h.server.current_source_observations),
        "previewScopePremise",
    ),
    "/api/work-results/delivery-attachments": RouteSpec(_get_delivery_attachments, "listDeliveryAttachments"),
    "/api/inbox": RouteSpec(_read_no_query(workbench_sections, "inbox"), "getInbox"),
    "/api/decision-records": RouteSpec(_read_no_query(workbench_sections, "decision_records"), "getDecisionRecords"),
    "/api/library": RouteSpec(_read_no_query(workbench_sections, "library"), "getLibrary"),
    "/api/team": RouteSpec(_read_no_query(workbench_sections, "team"), "getTeamOverview"),
    "/api/progress": RouteSpec(_read_no_query(workbench_sections, "progress"), "getProgressPolicies"),
    "/api/threads": RouteSpec(_read_no_query(workbench_sections, "threads"), "getProofThreads"),
    "/api/project-intake": RouteSpec(_read_no_query(workbench_intake, "recent"), "listRecentProjectIntake"),
    "/api/theorems": RouteSpec(_read_no_query(workbench_theorems, "recent"), "listRecentTheorems"),
    "/api/graph": RouteSpec(_read_uuids(workbench_premises, "graph", "claim"), "getLegacyClaimGraph"),
    "/api/library/item": RouteSpec(_read_uuids(workbench_library, "item", "version"), "getLibraryItem"),
    "/api/impact": RouteSpec(_read_uuids(proof_graph, "impact", "claim", "basis"), "getImpactPreview"),
    GOAL_REVIEW_ROUTE: RouteSpec(_read_uuids(workbench_goal_review, "detail", "goal"), "getGoalReviewDetail"),
    INTAKE_REVIEW_ROUTE: RouteSpec(_read_uuids(workbench_intake, "review_detail", "intake"), "getIntakeReviewDetail"),
    PROOF_NOTE_PINS: RouteSpec(
        _read_no_query(workbench_proof_note_pins, "snapshot", "proof_note_pins.invalid"), "getProofNotePins"
    ),
    PROOF_NOTE_PINS + "/note": RouteSpec(_get_proof_note_pin, "getProofNotePin"),
    PROOF_DRAFT_ROUTE: RouteSpec(_get_proof_draft, "getProofDraft"),
    "/api/activity": RouteSpec(_read_uuids(activity_snapshot, None, "claim"), "getLegacyClaimActivity"),
    "/api/proof-task": RouteSpec(_get_proof_task, "getProofTask"),
    AUTOMATION_ROUTE: RouteSpec(_read_no_query(workbench_automation, "templates"), "getAutomationTemplates"),
    NOTIFICATIONS_ROUTE: RouteSpec(_get_notifications, "getNotificationsInbox"),
    "/api/reading": RouteSpec(_get_reading_workspace, "getPaperReadingWorkspace"),
    "/api/claim-code": RouteSpec(_get_claim_code, "resolveClaimCode"),
}

POST_ROUTES = {
    "/api/release-updates": RouteSpec(_post_release_updates, "updateReleaseUpdates"),
    "/api/work-results/scope-premise-decision": RouteSpec(_post_scope_premise_decision, "decideScopePremise"),
    "/api/work-results/delivery-placement-decision": RouteSpec(
        _post_delivery_placement_decision, "decideDeliveryPlacement"
    ),
    "/api/guidance": RouteSpec(_post_guidance, "submitClaimGuidance"),
    PROOF_NOTE_PINS: RouteSpec(_read_body(workbench_proof_note_pins, "apply", 4096), "updateProofNotePins"),
    PROOF_DRAFT_ROUTE: RouteSpec(_proof_draft_write, "saveProofDraft"),
    PROOF_DRAFT_DISCARD: RouteSpec(_proof_draft_write, "discardProofDraft"),
    "/api/library/preview": RouteSpec(
        _read_body(workbench_library, "preview", MAX_PROJECT_BYTES), "previewLibraryRevision"
    ),
    "/api/library/revise": RouteSpec(_write_body(workbench_library, "confirm", MAX_PROJECT_BYTES), "reviseLibraryItem"),
    "/api/review": RouteSpec(_post_review, "submitLegacyEvidenceReview"),
    "/api/proof-task/start": RouteSpec(_post_proof_task_start, "startProofTask"),
    "/api/proof-task/stop": RouteSpec(_write_body(workbench_proof_tasks, "stop"), "stopProofTask"),
    AUTOMATION_ROUTE + "/propose": RouteSpec(_write_body(workbench_automation, "propose"), "proposeAutomationPolicy"),
    AUTOMATION_ROUTE + "/approve": RouteSpec(_post_automation_approve, "approveAutomationPolicy"),
    AUTOMATION_ROUTE + "/pause": RouteSpec(_write_body(workbench_automation, "set_paused"), "setAutomationPaused"),
    AUTOMATION_ROUTE + "/stop": RouteSpec(_write_body(workbench_automation, "stop"), "stopAutomationPolicy"),
    NOTIFICATIONS_ROUTE + "/reminders/save": RouteSpec(_post_reminder_save, "saveResearchReminder"),
    NOTIFICATIONS_ROUTE + "/reminders/snooze": RouteSpec(_post_reminder_snooze, "snoozeResearchReminder"),
    NOTIFICATIONS_ROUTE + "/reminders/cancel": RouteSpec(_post_reminder_cancel, "cancelResearchReminder"),
    NOTIFICATIONS_ROUTE + "/state": RouteSpec(_post_notification_state, "updateNotificationState"),
    NOTIFICATIONS_ROUTE + "/preferences": RouteSpec(_post_notification_preferences, "saveNotificationPreferences"),
    LEMMA_PLAN_ROUTE: RouteSpec(_post_lemma_plan, "updateLemmaPlan"),
    "/api/premises/propose": RouteSpec(
        _write_body(workbench_premises, "propose", MAX_PROJECT_BYTES), "proposePremiseChange"
    ),
    "/api/premises/decide": RouteSpec(
        _write_body(workbench_premises, "decide", MAX_PROJECT_BYTES), "decidePremiseChange"
    ),
    GOAL_SELECT_ROUTE: RouteSpec(_write_body(workbench_goal_review, "select", 12_000), "selectGoalCandidate"),
    GOAL_RELATED_ROUTE: RouteSpec(_read_body(workbench_goal_review, "related", 6000), "searchGoalRelatedItems"),
    INTAKE_REVIEW_CONFIRM_ROUTE: RouteSpec(
        _write_body(workbench_intake, "review_confirm", MAX_PROJECT_BYTES), "confirmIntakeReview"
    ),
    INTAKE_REVIEW_FIDELITY_ROUTE: RouteSpec(_post_intake_review_fidelity, "updateIntakeReviewFidelity"),
    "/api/claim-code": RouteSpec(_write_body(claim_references, "rename"), "renameClaimCode"),
    PROJECT_CANVAS_ROUTE: RouteSpec(_post_project_canvas, "updateProjectCanvas"),
    PROJECT_CANVAS_IDEAS: RouteSpec(_post_project_canvas_ideas, "updateProjectCanvasIdeas"),
    "/api/project-intake/grant": RouteSpec(_intake_grant_handler("grant"), "grantProjectIntakeProvider"),
    "/api/project-intake/revoke": RouteSpec(_intake_grant_handler("revoke"), "revokeProjectIntakeProvider"),
    "/api/project-intake/public-draft": RouteSpec(_post_public_draft, "createPublicProjectIntakeDraft"),
    "/api/project-intake": RouteSpec(_project_write_handler("/api/project-intake"), "createProjectIntakeDraft"),
    "/api/project-intake/confirm": RouteSpec(
        _project_write_handler("/api/project-intake/confirm"), "confirmProjectIntakeDraft"
    ),
    "/api/theorems": RouteSpec(_project_write_handler("/api/theorems"), "createTheoremDraft"),
    "/api/theorems/confirm": RouteSpec(_project_write_handler("/api/theorems/confirm"), "confirmTheoremDraft"),
    CONVERSATION_CREATE: RouteSpec(_post_conversation_create, "createConversationThread"),
    CONVERSATION_ARCHIVE: RouteSpec(_write_body(workbench_conversations, "archive"), "archiveConversationThread"),
    "/api/conversations/preview": RouteSpec(_post_conversation_preview, "previewConversationMessage"),
    "/api/conversations/send": RouteSpec(_post_conversation_send, "sendConversationMessage"),
    "/api/conversations/activity": RouteSpec(_post_conversation_activity, "recordConversationActivity"),
    AGENT_WORK_ROUTE + "/preview": RouteSpec(_post_agent_work_preview, "previewAgentWork"),
    AGENT_WORK_ROUTE + "/start": RouteSpec(_post_agent_work_start, "startAgentWork"),
    AGENT_WORK_ROUTE + "/retry-preview": RouteSpec(_post_agent_work_retry_preview, "previewAgentWorkRetry"),
    AGENT_WORK_ROUTE + "/retry": RouteSpec(_post_agent_work_retry, "retryAgentWork"),
    AGENT_WORK_ROUTE + "/review": RouteSpec(_write_body(workbench_agent_work, "record_review"), "reviewAgentWork"),
    "/api/model-connections/add": RouteSpec(_connection_handler("add"), "addModelConnection"),
    "/api/model-connections/add-native": RouteSpec(_connection_handler("add_native"), "addNativeModelConnection"),
    "/api/model-connections/remove": RouteSpec(_connection_handler("remove"), "removeModelConnection"),
    "/api/model-connections/test": RouteSpec(_connection_handler("test"), "testModelConnection"),
    LEAN_SETUP_PREPARE_ROUTE: RouteSpec(_post_lean_setup_prepare, "prepareLeanSetup"),
    SQUAD_RUNS_ROUTE + "/source-mode": RouteSpec(_post_source_mode, "updateSquadSourceMode"),
    SOURCE_WRITEBACK_CONSENT_ROUTE: RouteSpec(_post_writeback_consent, "updateSourceWritebackConsent"),
    SQUAD_RUNS_ROUTE + "/apply-writeback": RouteSpec(_post_apply_writeback, "applySquadWriteback"),
    SQUAD_RUNS_ROUTE + "/retire-directory/preview": RouteSpec(
        _retire_directory_handler(confirm=False), "previewRetireSquadDirectory"
    ),
    SQUAD_RUNS_ROUTE + "/retire-directory": RouteSpec(_retire_directory_handler(confirm=True), "retireSquadDirectory"),
    SQUAD_RUNS_ROUTE + "/auto-claim/preview": RouteSpec(_post_auto_claim_preview, "previewSquadAutoClaim"),
    SQUAD_RUNS_ROUTE + "/auto-claim/authorize": RouteSpec(_post_auto_claim_authorize, "authorizeSquadAutoClaim"),
    SQUAD_RUNS_ROUTE + "/auto-claim/revoke": RouteSpec(_post_auto_claim_revoke, "revokeSquadAutoClaim"),
    SQUAD_RUNS_ROUTE + "/preview": RouteSpec(_post_squad_runs_preview, "previewSquadRun"),
    SQUAD_RUNS_ROUTE + "/reconcile": RouteSpec(_write_body(workbench_squad_runs, "reconcile"), "reconcileSquadRun"),
    SQUAD_RUNS_ROUTE + "/approve": RouteSpec(_post_squad_runs_approve, "approveSquadRun"),
    TEAM_SQUADS_ROUTE + "/save": RouteSpec(_post_team_squads_save, "saveTeamSquad"),
    TEAM_SQUADS_ROUTE + "/presets/save": RouteSpec(_post_team_squads_preset_save, "saveTeamSquadPreset"),
    TEAM_SQUADS_ROUTE + "/presets/delete": RouteSpec(_post_team_squads_preset_delete, "deleteTeamSquadPreset"),
    TEAM_SQUADS_ROUTE + "/propose": RouteSpec(_post_team_squads_propose, "proposeTeamSquad"),
    "/api/team-agents/save": RouteSpec(_post_team_agents_save, "saveTeamAgent"),
    "/api/team-agents/draft-preview": RouteSpec(_post_team_agents_draft_preview, "previewTeamAgentDraft"),
    "/api/team-agents/draft": RouteSpec(_post_team_agents_draft, "generateTeamAgentDraft"),
    "/api/team-skills/preview": RouteSpec(_post_team_skills_preview, "previewTeamSkillImport"),
    "/api/team-skills/save": RouteSpec(_post_team_skills_save, "saveTeamSkill"),
    "/api/team-skills/delete": RouteSpec(_post_team_skills_delete, "deleteTeamSkill"),
    WORKING_PREFERENCES_ROUTE + "/save": RouteSpec(_post_working_preferences_save, "saveWorkingPreference"),
    WORKING_PREFERENCES_ROUTE + "/toggle": RouteSpec(_post_working_preferences_toggle, "toggleWorkingPreference"),
    WORKING_PREFERENCES_ROUTE + "/delete": RouteSpec(_post_working_preferences_delete, "deleteWorkingPreference"),
    WORKING_PREFERENCES_ROUTE + "/learning": RouteSpec(
        _post_working_preferences_learning, "setWorkingPreferencesLearning"
    ),
    WORKING_PREFERENCES_ROUTE + "/extract": RouteSpec(_post_working_preferences_extract, "extractWorkingPreferences"),
    "/api/research-methods/scope": RouteSpec(_post_research_methods_scope, "saveResearchMethodsScope"),
    "/api/research-methods/override": RouteSpec(_post_research_methods_override, "saveResearchMethodOverride"),
    "/api/research-methods/remove": RouteSpec(_post_research_methods_remove, "setResearchMethodRemoved"),
    "/api/coordinator/plans/create": RouteSpec(_post_coordinator_plan_create, "createCoordinatorPlan"),
    "/api/coordinator/plans/approve": RouteSpec(_post_coordinator_plan_approve, "approveCoordinatorPlan"),
    "/api/coordinator/plans/step": RouteSpec(_post_coordinator_step_update, "updateCoordinatorStep"),
    "/api/reading/sources": RouteSpec(_post_reading_source, "saveReadingSource"),
    "/api/reading/ingest": RouteSpec(_post_reading_ingest, "ingestReadingPaper"),
    "/api/reading/triage": RouteSpec(_post_reading_triage, "triageReadingPaper"),
    "/api/reading/remarks": RouteSpec(_post_reading_remark, "addReadingRemark"),
    "/api/reading/promote": RouteSpec(_post_reading_promote, "promoteReadingIdea"),
    RESEARCH_ISSUE_ELIGIBILITY_ROUTE: RouteSpec(_post_research_issue_eligibility, "updateResearchIssueEligibility"),
    MODEL_BUDGET_ROUTE: RouteSpec(_write_body(workbench_sections, "set_monthly_limit", 2048), "setMonthlyModelBudget"),
    ROLE_MODELS_ROUTE: RouteSpec(_post_role_models, "saveRoleModels"),
}


def dispatch_get(handler, route):
    """Dispatch a private GET /api/* route, returning ``None`` when no route matched or record is absent."""
    spec = GET_ROUTES.get(route.path)
    if spec is None:
        return None
    return spec.handler(handler, route)


def dispatch_post(handler):
    """Dispatch a private POST /api/* route; returns ``(status, payload)`` or ``None`` if unmatched."""
    spec = POST_ROUTES.get(handler.path)
    if spec is None:
        return None
    result = spec.handler(handler)
    if isinstance(result, HttpOutcome):
        return result.status, result.payload
    return HTTPStatus.OK, result
