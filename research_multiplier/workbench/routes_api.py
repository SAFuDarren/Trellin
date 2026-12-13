"""Private /api/* GET and POST route dispatch grouped by workbench resource domain."""

from http import HTTPStatus
from typing import NamedTuple
from urllib.parse import parse_qs

from research_multiplier.workflows import (
    claim_references,
    desktop_intake_confirm,
    intake_fidelity,
    proof_graph,
    release_updates,
    work_result_premise,
    workbench_agent_eligibility,
    workbench_agent_work,
    workbench_agents,
    workbench_automation,
    workbench_conversations,
    workbench_goal_review,
    workbench_intake,
    workbench_lemma_plans,
    workbench_library,
    workbench_premises,
    workbench_project_canvas,
    workbench_proof_drafts,
    workbench_proof_note_pins,
    workbench_proof_tasks,
    workbench_research_issues,
    workbench_results,
    workbench_role_models,
    workbench_sections,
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
    PREMISE_WRITES,
    PROJECT_CANVAS_ACTIVE_AGENTS,
    PROJECT_CANVAS_CLAIMS,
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


# Parameterless workspace-wide read projections.
_SECTIONS = {
    "/api/inbox": workbench_sections.inbox,
    "/api/decision-records": workbench_sections.decision_records,
    "/api/library": workbench_sections.library,
    "/api/team": workbench_sections.team,
    "/api/progress": workbench_sections.progress,
    "/api/threads": workbench_sections.threads,
    "/api/project-intake": workbench_intake.recent,
    "/api/theorems": workbench_theorems.recent,
}

_CONNECTION_WRITES = {
    "/api/model-connections/add": "add",
    "/api/model-connections/add-native": "add_native",
    "/api/model-connections/remove": "remove",
    "/api/model-connections/test": "test",
}
_TEAM_AGENTS_SAVE = "/api/team-agents/save"
_INTAKE_GRANT_WRITES = {"/api/project-intake/grant": "grant", "/api/project-intake/revoke": "revoke"}


def _no_query(route, message="This endpoint does not take parameters."):
    if route.query:
        raise BadRequest(message)


# ---- Domain GET handlers ----

def _get_system_or_team(handler, route):
    path = route.path
    if path == "/api/source-observations":
        observer = handler.server.source_observer
        if route.query == "view=work-inputs":
            return handler.server.read(workbench_research_issues.read_work_inputs, observer)
        _no_query(route)
        if observer is None:
            return {"source_id": None, "revision": None, "status": "inactive", "files": [], "generation": 0}
        return observer.snapshot()
    if path == "/api/release-updates":
        _no_query(route)
        return handler.server.release_updates.snapshot()
    if path == "/api/doctor":
        if route.query not in ("", "fresh=1"):
            raise BadRequest("Use fresh=1 to repeat the check.")
        return handler.server.doctor(fresh=route.query == "fresh=1")
    if path == LEAN_SETUP_ROUTE:
        _no_query(route, "lean_setup.invalid")
        return handler.server.lean_setup_status()
    if path == "/api/model-connections":
        if route.query not in {"", "scope=squad"}:
            raise BadRequest("connection.invalid")
        rows = handler.server.connections.list()
        if not route.query:
            # Existing selectors expect saved connections to be external.
            rows = [row for row in rows if row["provider"] != "ollama-native"]
        return {"connections": rows}
    if path == "/api/model-connections/native":
        _no_query(route, "connection.invalid")
        return {"providers": handler.server.connections.native()}
    if path == ROLE_MODELS_ROUTE:
        _no_query(route, "role_models.invalid")
        return handler.server.role_models.read(handler.server.connections)
    if path == SQUAD_RUNS_ROUTE + "/source-mode":
        _no_query(route)
        return handler.server.read(workbench_squad_runs.project_source_mode, handler.server.source_observer)
    if path == SQUAD_RUNS_ROUTE + "/auto-claim":
        if not route.query:
            return handler.server.read(handler.server.auto_claims.read_pending)
        offer_id, = uuid_parameters(route.query, "offer")
        return handler.server.read(handler.server.auto_claims.read, offer_id)
    if path == SQUAD_RUNS_ROUTE + "/source-workspace":
        _no_query(route)
        return handler.server.read(workbench_squad_runs.project_source_workspace, handler.server.source_observer)
    if path == SOURCE_WRITEBACK_CONSENT_ROUTE:
        _no_query(route)
        return handler.server.read(workbench_squad_runs.read_writeback_consent, handler.server.workspace)
    if path == SQUAD_RUNS_ROUTE + "/source-snapshot":
        return handler.server.read(workbench_squad_runs.read_source_snapshot, *uuid_parameters(route.query, "run"))
    if path == SQUAD_RUNS_ROUTE + "/reviewed-patch":
        by_task = route.query.startswith("task=")
        identifier, = uuid_parameters(route.query, "task" if by_task else "run")
        return handler.server.read(handler.server.squad_runs.read_reviewed_patch, identifier, by_task)
    if path == SQUAD_RUNS_ROUTE + "/reviewed-patch/download":
        identifier, = uuid_parameters(route.query, "run")
        body = handler.server.read(workbench_squad_runs.reviewed_patch_bytes, identifier)
        return Attachment(f"reviewed-patch-{identifier}.patch", body)
    if path == SQUAD_RUNS_ROUTE:
        if route.query.startswith("run="):
            return handler.server.read(workbench_squad_runs.read_run, *uuid_parameters(route.query, "run"))
        offer = uuid_parameters(route.query, "offer")[0] if route.query else None
        return handler.server.read(workbench_squad_runs.list_runs, offer)
    if path == TEAM_SQUADS_ROUTE:
        if not route.query:
            return handler.server.team_squads.snapshot()
        squad, offer = uuid_parameters(route.query, "squad", "offer")
        return handler.server.read(
            handler.server.team_squads.preview, squad, offer,
            handler.server.team_agents, handler.server.connections,
            handler.server.current_source_observations,
        )
    if path == TEAM_AGENTS_ROUTE:
        _no_query(route, "team_agents.invalid")
        return {"agents": handler.server.team_agents.list()}
    if path == AGENT_WORK_ROUTE:
        if route.query:
            return handler.server.read(workbench_agent_work.private_task_detail, *uuid_parameters(route.query, "task"))
        return handler.server.agent_work_tasks()
    if path == "/api/conversations":
        claim = uuid_parameters(route.query, "claim_id")[0] if route.query else None
        return handler.server.read(workbench_conversations.threads, handler.server.team_agents, claim)
    if path == "/api/conversations/thread":
        return handler.server.read(
            workbench_conversations.thread, handler.server.team_agents, *uuid_parameters(route.query, "thread_id"),
        )
    return _UNMATCHED


def _get_research_or_review(handler, route):
    path = route.path
    if path == PROJECT_CANVAS_ROUTE:
        _no_query(route, "project_canvas.invalid")
        return handler.server.project_canvas.snapshot()
    if path == PROJECT_CANVAS_IDEAS:
        if route.query == "view=visibility":
            return handler.server.read(workbench_project_canvas.idea_visibility, handler.server.project_canvas)
        if route.query not in ("", "include_archived=1", "include_archived=0"):
            raise BadRequest("project_canvas.invalid")
        return handler.server.project_canvas.ideas(include_archived=route.query == "include_archived=1")
    if path == PROJECT_CANVAS_ACTIVE_AGENTS:
        _no_query(route, "project_canvas.invalid")
        return handler.server.read(workbench_squad_runs.active_claim_agents)
    if path == "/api/project-canvas/intake":
        _no_query(route, "project_canvas.invalid")
        return desktop_intake_confirm.map_input(handler.server.workspace)
    if path == PROJECT_CANVAS_CLAIMS:
        _no_query(route, "project_canvas.invalid")
        return handler.server.read(proof_graph.canvas_claim_index)
    if path == PROJECT_CANVAS_FOUNDATIONS:
        _no_query(route, "project_canvas.invalid")
        return handler.server.read(proof_graph.canvas_foundations)
    if path == "/api/project-canvas/work-results":
        limit, cursor = results_page_parameters(route.query)
        return handler.server.read(
            workbench_results.canvas_work_results, limit, cursor, handler.server.current_source_observations,
        )
    if path == "/api/project-intake/models":
        _no_query(route)
        return workbench_intake.models()
    if path == INTAKE_GRANTS:
        _no_query(route)
        return handler.server.read(handler.server.public_intake.grants)
    if path == "/api/claims":
        _no_query(route)
        return {**handler.server.read(proof_graph.claim_index), "claim_id": handler.server.claim_id}
    if path == "/api/atlas":
        _no_query(route)
        return handler.server.read(proof_graph.atlas)
    if path == "/api/work-results":
        limit, cursor = results_page_parameters(route.query)
        return handler.server.read(workbench_results.list_results, limit, cursor)
    if path == "/api/work-results/detail":
        return handler.server.read(workbench_results.result_detail, *uuid_parameters(route.query, "task"))
    if path == "/api/work-results/squad-run":
        return handler.server.read(workbench_results.squad_results, *uuid_parameters(route.query, "run"))
    if path == "/api/work-results/evidence":
        limit, cursor = results_page_parameters(route.query)
        return handler.server.read(workbench_results.list_evidence, limit, cursor)
    if path == "/api/work-results/evidence/detail":
        return handler.server.read(workbench_results.evidence_detail, *uuid_parameters(route.query, "evidence"))
    if path == "/api/work-results/placement-preview":
        return handler.server.read(
            workbench_results.placement_preview,
            *uuid_parameters(route.query, "offer", "evidence"),
            handler.server.current_source_observations,
        )
    if path == "/api/work-results/delivery-placement-preview":
        return handler.server.read(
            workbench_results.delivery_placement,
            *uuid_parameters(route.query, "run"),
            handler.server.current_source_observations,
        )
    if path == "/api/work-results/scope-premise-preview":
        return handler.server.read(work_result_premise.preview, *uuid_parameters(route.query, "run"),
                                   handler.server.current_source_observations)
    if path == "/api/work-results/delivery-attachments":
        limit, cursor, claim_id = results_page_parameters(route.query, reference="claim")
        return handler.server.read(workbench_results.list_delivery_attachments, claim_id, limit, cursor)
    if path in _SECTIONS:
        _no_query(route)
        return handler.server.read(_SECTIONS[path])
    if path == "/api/graph":
        return handler.server.read(workbench_premises.graph, *uuid_parameters(route.query, "claim"))
    if path == "/api/library/item":
        return handler.server.read(workbench_library.item, *uuid_parameters(route.query, "version"))
    if path == "/api/impact":
        return handler.server.read(proof_graph.impact, *uuid_parameters(route.query, "claim", "basis"))
    if path == GOAL_REVIEW_ROUTE:
        return handler.server.read(workbench_goal_review.detail, *uuid_parameters(route.query, "goal"))
    if path == INTAKE_REVIEW_ROUTE:
        return handler.server.read(workbench_intake.review_detail, *uuid_parameters(route.query, "intake"))
    if path == PROOF_NOTE_PINS:
        _no_query(route, "proof_note_pins.invalid")
        return handler.server.read(workbench_proof_note_pins.snapshot)
    if path == PROOF_NOTE_PINS + "/note":
        try:
            fields = parse_qs(route.query, strict_parsing=True, keep_blank_values=True, max_num_fields=3)
        except ValueError:
            raise BadRequest("proof_note_pins.invalid") from None
        if any(len(values) != 1 for values in fields.values()):
            raise BadRequest("proof_note_pins.invalid")
        return handler.server.read(workbench_proof_note_pins.note, {key: values[0] for key, values in fields.items()})
    if path == PROOF_DRAFT_ROUTE:
        claim_id, node_id = proof_draft_query(route.query)
        return handler.server.read(workbench_proof_drafts.read, claim_id, node_id)
    if path == "/api/activity":
        return handler.server.read(activity_snapshot, *uuid_parameters(route.query, "claim"))
    if path == "/api/proof-task":
        return handler.server.proof_task(*uuid_parameters(route.query, "claim"))
    if path == AUTOMATION_ROUTE:
        _no_query(route)
        return handler.server.read(workbench_automation.templates)
    if path == "/api/claim-code":
        return handler.server.read(claim_references.resolve, reference_parameter(route.query))
    return _UNMATCHED


_UNMATCHED = object()


def dispatch_get(handler, route):
    """Dispatch a private GET /api/* route, returning ``None`` when no route matched or record is absent."""
    for group in (_get_system_or_team, _get_research_or_review):
        result = group(handler, route)
        if result is not _UNMATCHED:
            return result
    return None


# ---- Domain POST helpers & dispatch ----

def _change_connection(handler, method):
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


def _proof_draft_write(handler):
    discard = handler.path == PROOF_DRAFT_DISCARD
    values, text = parse_proof_draft_body(handler._body(), discard=discard)
    if discard:
        return handler.server.write(workbench_proof_drafts.discard, *values)
    return handler.server.write(workbench_proof_drafts.save, *values, text)


def _post_proof_or_review(handler):
    path = handler.path
    if path == "/api/work-results/scope-premise-decision":
        return handler.server.write(work_result_premise.decide, handler._body(16_384),
                                    handler.server.current_source_observations, handler.server._offer_source_inputs)
    if path == "/api/work-results/delivery-placement-decision":
        return handler.server.write(
            workbench_results.decide_delivery_placement, handler._body(1024),
            handler.server.current_source_observations, handler.server._offer_source_inputs,
        )
    if path == "/api/guidance":
        return handler.server.add_guidance(*parse_guidance_body(handler._body()))
    if path == PROOF_NOTE_PINS:
        return handler.server.read(workbench_proof_note_pins.apply, handler._body(4096))
    if path in {PROOF_DRAFT_ROUTE, PROOF_DRAFT_DISCARD}:
        return _proof_draft_write(handler)
    if path == "/api/library/preview":
        return handler.server.read(workbench_library.preview, handler._body(MAX_PROJECT_BYTES))
    if path == "/api/library/revise":
        return handler.server.write(workbench_library.confirm, handler._body(MAX_PROJECT_BYTES))
    if path == "/api/review":
        return handler.server.write(workbench_sections.review, *parse_review_body(handler._body()))
    if path == "/api/proof-task/start":
        return handler.server.start_proof_task(handler._body())
    if path == "/api/proof-task/stop":
        return handler.server.write(workbench_proof_tasks.stop, handler._body())
    if path == AUTOMATION_ROUTE + "/propose":
        return handler.server.write(workbench_automation.propose, handler._body())
    if path == AUTOMATION_ROUTE + "/approve":
        return handler.server.approve_automation(handler._body())
    if path == AUTOMATION_ROUTE + "/pause":
        return handler.server.write(workbench_automation.set_paused, handler._body())
    if path == AUTOMATION_ROUTE + "/stop":
        return handler.server.write(workbench_automation.stop, handler._body())
    if path == LEMMA_PLAN_ROUTE:
        return handler.server.verify_lemma_plan(handler._body(workbench_lemma_plans.MAX_REQUEST_BYTES))
    if path in PREMISE_WRITES:
        return handler.server.write(PREMISE_WRITES[path], handler._body(MAX_PROJECT_BYTES))
    if path == GOAL_SELECT_ROUTE:
        return handler.server.write(workbench_goal_review.select, handler._body(12_000))
    if path == GOAL_RELATED_ROUTE:
        return handler.server.read(workbench_goal_review.related, handler._body(6000))
    if path == INTAKE_REVIEW_CONFIRM_ROUTE:
        return handler.server.write(workbench_intake.review_confirm, handler._body(MAX_PROJECT_BYTES))
    if path == INTAKE_REVIEW_FIDELITY_ROUTE:
        return handler.server.review_intake_fidelity(handler._body(intake_fidelity.MAX_REQUEST_BYTES))
    if path == "/api/claim-code":
        return handler.server.write(claim_references.rename, handler._body())
    if path == PROJECT_CANVAS_ROUTE:
        document = handler._body(workbench_project_canvas.MAX_REQUEST_BYTES)
        return handler.server.read(workbench_project_canvas.apply, handler.server.project_canvas, document)
    if path == PROJECT_CANVAS_IDEAS:
        document = handler._body(workbench_project_canvas.MAX_IDEA_REQUEST_BYTES)
        return handler.server.read(workbench_project_canvas.apply_idea, handler.server.project_canvas, document)
    if path in _INTAKE_GRANT_WRITES:
        action = getattr(handler.server.public_intake, _INTAKE_GRANT_WRITES[path])
        return handler.server.read(action, handler._body(MAX_PROJECT_BYTES))
    if path == "/api/project-intake/public-draft":
        return handler.server.write_project(handler.server.public_intake.draft, handler._body(MAX_PROJECT_BYTES))
    if path in PROJECT_WRITES:
        document = handler._body(MAX_PROJECT_BYTES)
        if not isinstance(document, dict):
            raise BadRequest("intake.invalid")
        return handler.server.write_project(PROJECT_WRITES[path], document)
    return _UNMATCHED


def _post_team_or_system(handler):
    path = handler.path
    if path == CONVERSATION_CREATE:
        return handler.server.write(workbench_conversations.create, handler.server.team_agents, handler._body())
    if path == CONVERSATION_ARCHIVE:
        return handler.server.write(workbench_conversations.archive, handler._body())
    if path == "/api/conversations/preview":
        return handler.server.read(handler.server.discussions.preview, handler._body(64_000))
    if path == "/api/conversations/send":
        return handler.server.send_conversation(handler._body(64_000))
    if path == AGENT_WORK_ROUTE + "/preview":
        return handler.server.read(
            handler.server.agent_work.preview, handler._body(workbench_agent_work.MAX_REQUEST_BYTES),
        )
    if path == AGENT_WORK_ROUTE + "/start":
        return handler.server.dispatch_agent_work(
            handler.server.agent_work.start, handler._body(workbench_agent_work.MAX_REQUEST_BYTES),
        )
    if path == AGENT_WORK_ROUTE + "/retry-preview":
        return handler.server.read(handler.server.agent_work.preview_retry, handler._body())
    if path == AGENT_WORK_ROUTE + "/retry":
        return handler.server.dispatch_agent_work(handler.server.agent_work.retry, handler._body())
    if path == AGENT_WORK_ROUTE + "/review":
        return handler.server.write(workbench_agent_work.record_review, handler._body())
    if path in _CONNECTION_WRITES:
        return _change_connection(handler, _CONNECTION_WRITES[path])
    if path == LEAN_SETUP_PREPARE_ROUTE:
        document = handler._body(1024)
        if not isinstance(document, dict) or document.keys() - {"fetch_mathlib"}:
            raise BadRequest("lean_setup.invalid")
        fetch_mathlib = document.get("fetch_mathlib", False)
        if type(fetch_mathlib) is not bool:
            raise BadRequest("lean_setup.invalid")
        return handler.server.prepare_lean_setup(fetch_mathlib=fetch_mathlib)
    if path == SQUAD_RUNS_ROUTE + "/source-mode":
        return handler.server.write(workbench_squad_runs.project_source_mode, handler.server.source_observer,
                                    handler._body(1024))
    if path == SOURCE_WRITEBACK_CONSENT_ROUTE:
        return handler.server.write(
            workbench_squad_runs.update_writeback_consent, handler.server.workspace, handler._body(4096),
        )
    if path == SQUAD_RUNS_ROUTE + "/apply-writeback":
        return handler.server.apply_reviewed_patch(handler._body(1024))
    if path in (SQUAD_RUNS_ROUTE + "/retire-directory/preview", SQUAD_RUNS_ROUTE + "/retire-directory"):
        return handler.server.retire_run_directory(handler._body(1024), confirm=path.endswith("/retire-directory"))
    if path == SQUAD_RUNS_ROUTE + "/auto-claim/preview":
        return handler.server.read(handler.server.auto_claims.preview, handler._body(4096))
    if path == SQUAD_RUNS_ROUTE + "/auto-claim/authorize":
        response = handler.server.write(handler.server.auto_claims.authorize, handler._body(4096))
        handler.server._squad_wakeup.set()
        return response
    if path == SQUAD_RUNS_ROUTE + "/auto-claim/revoke":
        return handler.server.write(handler.server.auto_claims.revoke, handler._body(1024))
    if path == SQUAD_RUNS_ROUTE + "/preview":
        return handler.server.read(handler.server.squad_runs.preview, handler._body())
    if path == SQUAD_RUNS_ROUTE + "/reconcile":
        return handler.server.write(workbench_squad_runs.reconcile, handler._body())
    if path == SQUAD_RUNS_ROUTE + "/approve":
        response = handler.server.write(handler.server.squad_runs.approve, handler._body())
        handler.server._squad_wakeup.set()
        return response
    if path == TEAM_SQUADS_ROUTE + "/save":
        document = handler._body(workbench_squads.MAX_REQUEST_BYTES)
        return {"squad": handler.server.team_squads.save(document, handler.server.team_agents)}
    if path == TEAM_SQUADS_ROUTE + "/presets/save":
        document = handler._body(workbench_squads.MAX_REQUEST_BYTES)
        return {"preset": handler.server.team_squads.save_preset(document)}
    if path == TEAM_SQUADS_ROUTE + "/presets/delete":
        document = handler._body(1024)
        return handler.server.team_squads.delete_preset(document)
    if path == TEAM_SQUADS_ROUTE + "/propose":
        document = handler._body(4096)
        return handler.server.read(handler.server.squad_runs.propose_issue, document)
    if path == _TEAM_AGENTS_SAVE:
        document = handler._body(workbench_agents.MAX_REQUEST_BYTES)
        return {"agent": handler.server.team_agents.save(document, handler.server.connections)}
    if path == RESEARCH_ISSUE_ELIGIBILITY_ROUTE:
        document = handler._body(workbench_agent_eligibility.MAX_REQUEST_BYTES)
        return handler.server.read(
            workbench_agent_eligibility.preview_offer_eligibility,
            handler.server.team_agents,
            handler.server.connections,
            document,
            handler.server.current_source_observations,
        )
    if path == MODEL_BUDGET_ROUTE:
        return handler.server.write(workbench_sections.set_monthly_limit, handler._body(2048))
    if path == ROLE_MODELS_ROUTE:
        document = handler._body(workbench_role_models.MAX_REQUEST_BYTES)
        return handler.server.role_models.save(document, handler.server.connections)
    return _UNMATCHED


def dispatch_post(handler):
    """Dispatch a private POST /api/* route; returns ``(status, payload)`` or ``None`` if unmatched."""
    if handler.path == "/api/release-updates":
        document = handler._body(512)
        try:
            return HTTPStatus.OK, handler.server.release_updates.apply(document)
        except release_updates.SettingsUnavailable as error:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)}
        except ValueError as error:
            raise BadRequest(str(error)) from None
    for group in (_post_proof_or_review, _post_team_or_system):
        result = group(handler)
        if result is not _UNMATCHED:
            return HTTPStatus.OK, result
    return None
