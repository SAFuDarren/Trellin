"""Shared HTTP error types and table-driven error mapping for the local workbench."""

from http import HTTPStatus

from research_multiplier.models import connections
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import (
    claim_references,
    intake_fidelity,
    lean_setup,
    workbench_agent_eligibility,
    workbench_agent_work,
    workbench_agents,
    workbench_automation,
    workbench_conversations,
    workbench_coordinator,
    workbench_goal_review,
    workbench_guidance,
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
    workbench_review,
    workbench_role_models,
    workbench_sections,
    workbench_skills,
    workbench_squads,
    workbench_theorems,
)


SCHEMA_SQLSTATES = {"42883", "42P01", "42703"}

TEAM_SQUADS_ROUTE = "/api/team-squads"
TEAM_AGENTS_ROUTE = "/api/team-agents"
WORKING_PREFERENCES_ROUTE = "/api/working-preferences"
RESEARCH_ISSUE_ELIGIBILITY_ROUTE = "/api/research-issues/eligibility"
ROLE_MODELS_ROUTE = "/api/role-models"
MODEL_BUDGET_ROUTE = "/api/model-budget"
SOURCE_WRITEBACK_CONSENT_ROUTE = "/api/source-writeback/consent"
AGENT_WORK_ROUTE = "/api/agent-work"
SQUAD_RUNS_ROUTE = "/api/squad-runs"
PROJECT_CANVAS_ROUTE = "/api/project-canvas"
PROJECT_CANVAS_CLAIMS = PROJECT_CANVAS_ROUTE + "/claims"
PROJECT_CANVAS_FOUNDATIONS = PROJECT_CANVAS_ROUTE + "/foundations"
PROJECT_CANVAS_IDEAS = PROJECT_CANVAS_ROUTE + "/ideas"
PROJECT_CANVAS_ACTIVE_AGENTS = PROJECT_CANVAS_ROUTE + "/active-agents"
PROJECT_CANVAS_DISPATCH = PROJECT_CANVAS_ROUTE + "/dispatch"
INTAKE_PUBLIC = ("/api/project-intake/public-draft",)
INTAKE_GRANTS = "/api/project-intake/grants"
PROOF_WRITES = {"/api/proof-task/start", "/api/proof-task/stop"}
AUTOMATION_ROUTE = "/api/automation"
NOTIFICATIONS_ROUTE = "/api/notifications"
AUTOMATION_WRITES = {f"{AUTOMATION_ROUTE}/{name}" for name in ("propose", "approve", "pause", "stop")}
PROOF_NOTE_PINS = "/api/proof-note-pins"
PROOF_DRAFT_ROUTE = "/api/proof-drafts"
PROOF_DRAFT_DISCARD = "/api/proof-drafts/discard"
LEMMA_PLAN_ROUTE = "/api/lemma-plans"
LEAN_SETUP_ROUTE = "/api/lean-setup"
LEAN_SETUP_PREPARE_ROUTE = LEAN_SETUP_ROUTE + "/prepare"
PREMISE_WRITES = {
    "/api/premises/propose": workbench_premises.propose,
    "/api/premises/decide": workbench_premises.decide,
}
GOAL_REVIEW_ROUTE = "/api/goal-review"
GOAL_SELECT_ROUTE = "/api/goal-review/select"
GOAL_RELATED_ROUTE = "/api/goal-review/related"
INTAKE_REVIEW_ROUTE = "/api/intake-review"
INTAKE_REVIEW_CONFIRM_ROUTE = "/api/intake-review/confirm"
INTAKE_REVIEW_FIDELITY_ROUTE = "/api/intake-review/fidelity"
CONVERSATION_CREATE = "/api/conversations/create"
CONVERSATION_ARCHIVE = "/api/conversations/archive"
CONVERSATION_WRITES = {CONVERSATION_CREATE, CONVERSATION_ARCHIVE}
CONVERSATION_INFERENCE = {"/api/conversations/preview", "/api/conversations/send"}
LIBRARY_WRITES = {"/api/library/preview", "/api/library/revise"}
PROJECT_WRITES = {
    "/api/project-intake": workbench_intake.draft,
    "/api/project-intake/confirm": workbench_intake.confirm,
    "/api/theorems": workbench_theorems.add,
    "/api/theorems/confirm": workbench_theorems.confirm,
}


class BadRequest(ValueError):
    pass


class MissingAssets(ValueError):
    pass


class MissingSchema(ValueError):
    pass


class MissingWorkspace(ValueError):
    pass


TEAM_SQUADS_ERRORS = {
    "team_squads.invalid": HTTPStatus.BAD_REQUEST,
    "team_squads.preset_invalid": HTTPStatus.BAD_REQUEST,
    "team_squads.distinct_roles_required": HTTPStatus.BAD_REQUEST,
    "team_squads.not_found": HTTPStatus.NOT_FOUND,
    "team_squads.preset_missing": HTTPStatus.CONFLICT,
    "team_squads.proposer_missing": HTTPStatus.CONFLICT,
    "team_squads.proposer_connection_unavailable": HTTPStatus.CONFLICT,
    "team_squads.proposal_failed": HTTPStatus.BAD_GATEWAY,
    "team_squads.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
TEAM_AGENTS_ERRORS = {
    "team_agents.invalid": HTTPStatus.BAD_REQUEST,
    "team_agents.not_found": HTTPStatus.NOT_FOUND,
    "team_agents.connection_unavailable": HTTPStatus.CONFLICT,
    "team_agents.approval_required": HTTPStatus.CONFLICT,
    "team_agents.conflict": HTTPStatus.CONFLICT,
    "team_agents.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
    "team_agents.limit": HTTPStatus.CONFLICT,
}
TEAM_SKILLS_ERRORS = {
    "team_skills.invalid": HTTPStatus.BAD_REQUEST,
    "team_skills.not_found": HTTPStatus.NOT_FOUND,
    "team_skills.conflict": HTTPStatus.CONFLICT,
    "team_skills.limit": HTTPStatus.CONFLICT,
    "team_skills.unsafe_source": HTTPStatus.BAD_REQUEST,
    "team_skills.too_large": HTTPStatus.BAD_REQUEST,
    "team_skills.fetch_failed": HTTPStatus.BAD_GATEWAY,
    "team_skills.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
WORKING_PREFERENCES_ERRORS = {
    "working_preferences.invalid": HTTPStatus.BAD_REQUEST,
    "working_preferences.not_found": HTTPStatus.NOT_FOUND,
    "working_preferences.conflict": HTTPStatus.CONFLICT,
    "working_preferences.limit": HTTPStatus.CONFLICT,
    "working_preferences.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
NOTIFICATIONS_ERRORS = {
    "notifications.invalid": HTTPStatus.BAD_REQUEST,
    "notifications.not_found": HTTPStatus.NOT_FOUND,
    "notifications.conflict": HTTPStatus.CONFLICT,
    "notifications.limit": HTTPStatus.CONFLICT,
    "notifications.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
RESEARCH_METHODS_ERRORS = {
    "research_methods.invalid": HTTPStatus.BAD_REQUEST,
    "research_methods.not_found": HTTPStatus.NOT_FOUND,
    "research_methods.conflict": HTTPStatus.CONFLICT,
    "research_methods.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
COORDINATOR_ERRORS = {
    "coordinator.invalid": HTTPStatus.BAD_REQUEST,
    "coordinator.not_found": HTTPStatus.NOT_FOUND,
    "coordinator.conflict": HTTPStatus.CONFLICT,
    "coordinator.limit": HTTPStatus.CONFLICT,
    "coordinator.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
READING_ERRORS = {
    "reading.invalid": HTTPStatus.BAD_REQUEST,
    "reading.invalid_url": HTTPStatus.BAD_REQUEST,
    "reading.not_found": HTTPStatus.NOT_FOUND,
    "reading.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
ELIGIBILITY_ERRORS = {
    "eligibility.invalid": HTTPStatus.BAD_REQUEST,
    "eligibility.identity_required": HTTPStatus.FORBIDDEN,
    "eligibility.not_found": HTTPStatus.NOT_FOUND,
    "eligibility.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
ROLE_MODELS_ERRORS = {
    "role_models.invalid": HTTPStatus.BAD_REQUEST,
    "role_models.conflict": HTTPStatus.CONFLICT,
    "role_models.connection_unavailable": HTTPStatus.CONFLICT,
    "role_models.cloud_authorization_required": HTTPStatus.CONFLICT,
    "role_models.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
AGENT_WORK_ERRORS = {
    "agentWork.invalid": HTTPStatus.BAD_REQUEST,
    "agentWork.identity": HTTPStatus.FORBIDDEN,
    "agentWork.missing": HTTPStatus.NOT_FOUND,
    "agentWork.runtimeUnavailable": HTTPStatus.SERVICE_UNAVAILABLE,
    "agentWork.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
PROJECT_CANVAS_ERRORS = {
    "project_canvas.invalid": HTTPStatus.BAD_REQUEST,
    "project_canvas.missing": HTTPStatus.CONFLICT,
    "project_canvas.conflict": HTTPStatus.CONFLICT,
    "project_canvas.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
NOTE_PIN_ERRORS = {
    "proof_note_pins.invalid": HTTPStatus.BAD_REQUEST,
    "proof_note_pins.missing": HTTPStatus.NOT_FOUND,
    "proof_note_pins.stale": HTTPStatus.CONFLICT,
    "proof_note_pins.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
PROOF_DRAFT_ERRORS = {
    "proof_draft_invalid": HTTPStatus.BAD_REQUEST,
    "proof_draft_missing": HTTPStatus.NOT_FOUND,
    "proof_draft_conflict": HTTPStatus.CONFLICT,
    "proof_draft_unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
LEMMA_PLAN_ERRORS = {
    "lemmaPlan.invalid": HTTPStatus.BAD_REQUEST,
    "lemmaPlan.identity": HTTPStatus.FORBIDDEN,
    "lemmaPlan.stale": HTTPStatus.CONFLICT,
    "lemmaPlan.busy": HTTPStatus.CONFLICT,
    "lemmaPlan.checkFailed": HTTPStatus.UNPROCESSABLE_ENTITY,
}
LEAN_SETUP_ERRORS = {
    "lean_setup.invalid": HTTPStatus.BAD_REQUEST,
    "lean_setup.busy": HTTPStatus.CONFLICT,
    "lean_setup.unsupported_platform": HTTPStatus.CONFLICT,
    "lean_setup.missing_toolchain": HTTPStatus.CONFLICT,
    "lean_setup.prepare_failed": HTTPStatus.UNPROCESSABLE_ENTITY,
    "lean_setup.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
PREMISE_ERRORS = {
    "premise.invalid": HTTPStatus.BAD_REQUEST,
    "premise.identity": HTTPStatus.FORBIDDEN,
    "premise.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
    "premise.stale": HTTPStatus.CONFLICT,
    "premise.duplicate": HTTPStatus.CONFLICT,
    "premise.conflicts": HTTPStatus.CONFLICT,
}
GOAL_REVIEW_ERRORS = {
    "goalReview.invalid": HTTPStatus.BAD_REQUEST,
    "goalReview.identity": HTTPStatus.FORBIDDEN,
    "goalReview.missing": HTTPStatus.NOT_FOUND,
    "goalReview.stale": HTTPStatus.CONFLICT,
    "goalReview.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
INTAKE_REVIEW_ERRORS = {
    "intakeReview.invalid": HTTPStatus.BAD_REQUEST,
    "intakeReview.identity": HTTPStatus.FORBIDDEN,
    "intakeReview.missing": HTTPStatus.NOT_FOUND,
    "intakeReview.stale": HTTPStatus.CONFLICT,
    "intakeReview.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
INTAKE_FIDELITY_ERRORS = {
    "intakeFidelity.invalid": HTTPStatus.BAD_REQUEST,
    "intakeFidelity.identity": HTTPStatus.FORBIDDEN,
    "intakeFidelity.missing": HTTPStatus.NOT_FOUND,
    "intakeFidelity.stale": HTTPStatus.CONFLICT,
    "intakeFidelity.unsupported": HTTPStatus.CONFLICT,
    "intakeFidelity.source_unavailable": HTTPStatus.CONFLICT,
    "intakeFidelity.busy": HTTPStatus.CONFLICT,
    "intakeFidelity.authorization_required": HTTPStatus.CONFLICT,
    "intakeFidelity.model_unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
    "intakeFidelity.budget_exhausted": HTTPStatus.CONFLICT,
    "intakeFidelity.model_failed": HTTPStatus.BAD_GATEWAY,
    "intakeFidelity.model_output": HTTPStatus.BAD_GATEWAY,
}
LIBRARY_ERRORS = {
    "libraryEdit.invalid": HTTPStatus.BAD_REQUEST,
    "libraryEdit.missing": HTTPStatus.NOT_FOUND,
    "libraryEdit.stale": HTTPStatus.CONFLICT,
    "libraryEdit.identity": HTTPStatus.FORBIDDEN,
    "libraryEdit.unavailable": HTTPStatus.CONFLICT,
}
CONVERSATION_ERRORS = {
    "conversation.invalid": HTTPStatus.BAD_REQUEST,
    "conversation.identity": HTTPStatus.FORBIDDEN,
    "conversation.missing": HTTPStatus.NOT_FOUND,
    "conversation.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}
CLAIM_CODE_ERRORS = {
    "claim_code.invalid": HTTPStatus.BAD_REQUEST,
    "claim_code.missing": HTTPStatus.NOT_FOUND,
}

V1_ERRORS = {
    "request.invalid": (HTTPStatus.BAD_REQUEST, "Supply a valid request and idempotency key."),
    "request.unauthenticated": (HTTPStatus.UNAUTHORIZED, "Open the workbench from its launcher."),
    "request.forbidden": (HTTPStatus.FORBIDDEN, "Submit this request from the local workbench."),
    "review.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to its database to resolve a local user."),
    "review.not_found": (HTTPStatus.NOT_FOUND, "The requested review record is unavailable in this workspace."),
    "review.not_pending": (HTTPStatus.CONFLICT, "The evidence is no longer eligible for this review."),
    "clarification.invalid": (HTTPStatus.BAD_REQUEST, "Supply the requested answers, scope or review details."),
    "clarification.not_found": (HTTPStatus.NOT_FOUND, "The clarification is unavailable in this workspace."),
    "clarification.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "clarification.unavailable": (HTTPStatus.CONFLICT, "The clarification needs an upgraded database and its archive."),
    "clarification.stale": (HTTPStatus.CONFLICT, "The clarification changed. Reload it to review the current state."),
    "clarification.scope": (HTTPStatus.FORBIDDEN, "Confirm the required scope for this model request."),
    "clarification.busy": (HTTPStatus.CONFLICT, "A process is already preparing the clarification."),
    "clarification.prepare_failed": (HTTPStatus.CONFLICT, "Preparation failed. The recorded answers are available to retry."),
    "idempotency.conflict": (HTTPStatus.CONFLICT, "This request key was already used for a different request."),
    "database.unavailable": (HTTPStatus.SERVICE_UNAVAILABLE, "The selected research database is unavailable."),
    "request.failed": (HTTPStatus.INTERNAL_SERVER_ERROR, "Could not complete the workbench request."),
    "events.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace event stream is unavailable."),
    "events.invalid_cursor": (HTTPStatus.BAD_REQUEST, "The event cursor is invalid for this workspace."),
    "events.unavailable": (HTTPStatus.CONFLICT, "Upgrade the project database to use workspace events."),
    "events.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local user."),
    "claims.invalid_query": (HTTPStatus.BAD_REQUEST, "The recent claims list does not take parameters."),
    "claims.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace claims are unavailable."),
    "claim_activity.invalid_query": (HTTPStatus.BAD_REQUEST, "Claim activity does not take query parameters."),
    "claim_activity.not_found": (HTTPStatus.NOT_FOUND, "The requested claim activity is unavailable in this workspace."),
    "claim_graph.invalid_query": (HTTPStatus.BAD_REQUEST, "The claim graph does not take query parameters."),
    "claim_graph.not_found": (HTTPStatus.NOT_FOUND, "The requested claim graph is unavailable in this workspace."),
    "research_issue.invalid": (HTTPStatus.BAD_REQUEST, "Check the research direction and any selected file references."),
    "research_issue.invalid_query": (HTTPStatus.BAD_REQUEST, "Research Work reads do not take query parameters."),
    "research_issue.input_changed": (HTTPStatus.CONFLICT, "A selected input is missing or has a different version."),
    "research_issue.input_unavailable": (HTTPStatus.CONFLICT, "The selected source input cannot be verified."),
    "research_issue.storage_unavailable": (HTTPStatus.SERVICE_UNAVAILABLE, "Use Back up and upgrade for this project to enable research Work."),
    "research_issue.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "research_issue.not_found": (HTTPStatus.NOT_FOUND, "The workspace or research source is unavailable."),
    "research_issue.stale": (HTTPStatus.CONFLICT, "The proof note changed. Reopen its current draft."),
    "research_issue.source_unavailable": (HTTPStatus.SERVICE_UNAVAILABLE, "Proof note storage is unavailable."),
    "agent_work.invalid_query": (HTTPStatus.BAD_REQUEST, "Agent work reads do not take query parameters."),
    "agent_work.not_found": (HTTPStatus.NOT_FOUND, "The requested Agent work is unavailable in this workspace."),
    "agent_work.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "agent_work.upgrade_required": (HTTPStatus.CONFLICT, "Agent work requires an upgraded workspace database."),
    "agent_work.delivery_unavailable": (HTTPStatus.CONFLICT, "The recorded Agent delivery is unavailable."),
    "work_results.invalid_query": (HTTPStatus.BAD_REQUEST, "Supply valid pagination parameters for work results."),
    "work_results.invalid_limit": (HTTPStatus.BAD_REQUEST, "Choose a page limit from 1 to 100."),
    "work_results.invalid_cursor": (HTTPStatus.BAD_REQUEST, "The pagination cursor is invalid for this workspace."),
    "work_results.not_found": (HTTPStatus.NOT_FOUND, "The requested work result is unavailable in this workspace."),
    "work_results.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "work_results.upgrade_required": (HTTPStatus.CONFLICT, "Work results require an upgraded workspace database."),
    "work_results.delivery_unavailable": (HTTPStatus.CONFLICT, "The recorded delivery is unavailable."),
    "squad_runs.invalid_query": (HTTPStatus.BAD_REQUEST, "Squad run reads do not take query parameters."),
    "squad_runs.not_found": (HTTPStatus.NOT_FOUND, "The requested Squad run is unavailable in this workspace."),
    "squad_runs.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "squad_runs.upgrade_required": (HTTPStatus.CONFLICT, "Squad runs require an upgraded workspace database."),
    "squad_runs.delivery_unavailable": (HTTPStatus.CONFLICT, "The recorded Squad run delivery is unavailable."),
    "evidence.invalid_query": (HTTPStatus.BAD_REQUEST, "Supply valid pagination parameters for evidence."),
    "evidence.invalid_limit": (HTTPStatus.BAD_REQUEST, "Choose a page limit from 1 to 100."),
    "evidence.invalid_cursor": (HTTPStatus.BAD_REQUEST, "The pagination cursor is invalid for this workspace."),
    "evidence.not_found": (HTTPStatus.NOT_FOUND, "The requested evidence receipt is unavailable in this workspace."),
    "evidence.identity_required": (HTTPStatus.FORBIDDEN, "Bind the workspace to resolve a local researcher."),
    "evidence.upgrade_required": (HTTPStatus.CONFLICT, "Evidence reads require an upgraded workspace database."),
    "evidence.delivery_unavailable": (HTTPStatus.CONFLICT, "The recorded evidence receipt is unavailable."),
    "inbox.invalid_query": (HTTPStatus.BAD_REQUEST, "The inbox snapshot does not take query parameters."),
    "inbox.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace inbox is unavailable."),
    "library.invalid_query": (HTTPStatus.BAD_REQUEST, "The library snapshot does not take query parameters."),
    "library.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace library is unavailable."),
    "progress.invalid_query": (HTTPStatus.BAD_REQUEST, "The progress snapshot does not take query parameters."),
    "progress.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace progress policies are unavailable."),
    "team.invalid_query": (HTTPStatus.BAD_REQUEST, "The team snapshot does not take query parameters."),
    "team.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace team overview is unavailable."),
    "decision_records.invalid_query": (HTTPStatus.BAD_REQUEST, "The decision records snapshot does not take query parameters."),
    "decision_records.not_found": (HTTPStatus.NOT_FOUND, "The requested workspace decision records are unavailable."),
}


def _conversation_error(code):
    return CONVERSATION_ERRORS.get(code, HTTPStatus.CONFLICT), code


def _claim_code_error(error):
    code = str(error)
    return CLAIM_CODE_ERRORS.get(code, HTTPStatus.CONFLICT), code


def _review_error(error):
    if str(error) == "review.legacy_name_required":
        return HTTPStatus.BAD_REQUEST, "Supply the evidence, approve or return, your name and a reason."
    return V1_ERRORS[str(error)]


_SHARED_ERROR_RESOLVERS = (
    (BadRequest, lambda err, _method: (HTTPStatus.BAD_REQUEST, str(err))),
    (workbench_results.ResultsError, lambda err, _method: (HTTPStatus.BAD_REQUEST, str(err))),
    (
        workbench_research_issues.ResearchIssuePreviewError,
        lambda err, method: (
            V1_ERRORS[str(err)][0] if method == "GET" else V1_ERRORS.get(str(err), (HTTPStatus.CONFLICT, str(err)))[0],
            str(err),
        ),
    ),
    (workbench_proof_note_pins.NotePinError, lambda err, _method: (NOTE_PIN_ERRORS[str(err)], str(err))),
    (workbench_proof_drafts.ProofDraftError, lambda err, _method: (PROOF_DRAFT_ERRORS[str(err)], str(err))),
    (
        workbench_proof_tasks.ProofTaskError,
        lambda err, method: (
            HTTPStatus.NOT_FOUND
            if method == "GET"
            else (HTTPStatus.BAD_REQUEST if err.code == "proof_task.invalid" else HTTPStatus.CONFLICT),
            err.code,
        ),
    ),
    (
        connections.ConnectionError,
        lambda err, method: (HTTPStatus.SERVICE_UNAVAILABLE if method == "GET" else HTTPStatus.CONFLICT, err.code),
    ),
    (workbench_squads.SquadError, lambda err, _method: (TEAM_SQUADS_ERRORS.get(str(err), HTTPStatus.CONFLICT), str(err))),
    (workbench_agents.AgentProfileError, lambda err, _method: (TEAM_AGENTS_ERRORS[str(err)], str(err))),
    (workbench_skills.SkillsLibraryError, lambda err, _method: (TEAM_SKILLS_ERRORS[str(err)], str(err))),
    (
        workbench_preferences.PreferenceError,
        lambda err, _method: (WORKING_PREFERENCES_ERRORS[str(err)], str(err)),
    ),
    (
        workbench_notifications.NotificationError,
        lambda err, _method: (NOTIFICATIONS_ERRORS[str(err)], str(err)),
    ),
    (
        workbench_methods.ResearchMethodError,
        lambda err, _method: (RESEARCH_METHODS_ERRORS[str(err)], str(err)),
    ),
    (
        workbench_coordinator.CoordinatorError,
        lambda err, _method: (COORDINATOR_ERRORS[str(err)], str(err)),
    ),
    (
        workbench_reading.ReadingError,
        lambda err, _method: (READING_ERRORS[str(err)], str(err)),
    ),
    (workbench_agent_eligibility.EligibilityError, lambda err, _method: (ELIGIBILITY_ERRORS[str(err)], str(err))),
    (workbench_role_models.RoleModelError, lambda err, _method: (ROLE_MODELS_ERRORS[str(err)], str(err))),
    (workbench_agent_work.AgentWorkError, lambda err, _method: (AGENT_WORK_ERRORS.get(err.code, HTTPStatus.CONFLICT), err.code)),
    (workbench_project_canvas.ProjectCanvasError, lambda err, _method: (PROJECT_CANVAS_ERRORS[str(err)], str(err))),
    (workbench_conversations.ConversationError, lambda err, _method: _conversation_error(err.code)),
    (workbench_goal_review.GoalReviewError, lambda err, _method: (GOAL_REVIEW_ERRORS[str(err)], str(err))),
    (workbench_intake.IntakeReviewError, lambda err, _method: (INTAKE_REVIEW_ERRORS[str(err)], str(err))),
    (workbench_library.LibraryError, lambda err, _method: (LIBRARY_ERRORS[str(err)], str(err))),
    (lean_setup.LeanSetupError, lambda err, _method: (LEAN_SETUP_ERRORS.get(err.code, HTTPStatus.CONFLICT), err.code)),
    (claim_references.ClaimCodeError, lambda err, _method: _claim_code_error(err)),
)

_POST_ONLY_ERROR_RESOLVERS = (
    (intake_fidelity.FidelityError, lambda err, _method: (INTAKE_FIDELITY_ERRORS[str(err)], str(err))),
    (workbench_review.ReviewError, lambda err, _method: _review_error(err)),
    (workbench_guidance.GuidanceError, lambda err, _method: (HTTPStatus.CONFLICT, str(err))),
    (
        workbench_automation.AutomationError,
        lambda err, _method: (
            HTTPStatus.BAD_REQUEST if err.code in {"automation.invalid", "automation.reason"} else HTTPStatus.CONFLICT,
            err.code,
        ),
    ),
    (workbench_lemma_plans.LemmaPlanError, lambda err, _method: (LEMMA_PLAN_ERRORS[str(err)], str(err))),
    (
        workbench_sections.BudgetError,
        lambda err, _method: (
            HTTPStatus.CONFLICT if str(err) == "team.usage.identity" else HTTPStatus.BAD_REQUEST,
            str(err),
        ),
    ),
    (workbench_premises.PremiseError, lambda err, _method: (PREMISE_ERRORS[str(err)], str(err))),
    ((workbench_intake.IntakeError, workbench_theorems.TheoremError), lambda err, _method: (HTTPStatus.CONFLICT, str(err))),
)


def resolve_api_error(error, *, method):
    """Map a known domain exception to ``(HTTPStatus, message)``, or ``None`` if unhandled."""
    resolvers = _SHARED_ERROR_RESOLVERS if method == "GET" else (*_SHARED_ERROR_RESOLVERS, *_POST_ONLY_ERROR_RESOLVERS)
    for exc_type, mapper in resolvers:
        if isinstance(error, exc_type):
            return mapper(error, method)
    return None


_GET_DB_PREFIX_ERRORS = (
    (PROOF_NOTE_PINS, "proof_note_pins.unavailable"),
    (TEAM_SQUADS_ROUTE + "?", "team_squads.unavailable"),
    (PROOF_DRAFT_ROUTE + "?", "proof_draft_unavailable"),
    (GOAL_REVIEW_ROUTE, "goalReview.unavailable"),
    (INTAKE_REVIEW_ROUTE, "intakeReview.unavailable"),
)

_POST_UNEXPECTED_EXACT = {
    PROOF_NOTE_PINS: "proof_note_pins.unavailable",
    PROOF_DRAFT_ROUTE: "proof_draft_unavailable",
    PROOF_DRAFT_DISCARD: "proof_draft_unavailable",
    LEMMA_PLAN_ROUTE: "lemmaPlan.unavailable",
    MODEL_BUDGET_ROUTE: "team.usage.unavailable",
    LEAN_SETUP_PREPARE_ROUTE: "lean_setup.unavailable",
    GOAL_SELECT_ROUTE: "goalReview.unavailable",
    GOAL_RELATED_ROUTE: "goalReview.unavailable",
    INTAKE_REVIEW_CONFIRM_ROUTE: "intakeReview.unavailable",
    INTAKE_REVIEW_FIDELITY_ROUTE: "intakeFidelity.unavailable",
    PROJECT_CANVAS_ROUTE: "project_canvas.unavailable",
    "/api/claim-code": "claim_code.save_failed",
    **{path: "proof_task.unavailable" for path in PROOF_WRITES},
    **{path: "automation.unavailable" for path in AUTOMATION_WRITES},
    **{path: "premise.unavailable" for path in PREMISE_WRITES},
    **{path: "libraryEdit.unavailable" for path in LIBRARY_WRITES},
    **{path: "intake.save_failed" for path in (*PROJECT_WRITES, *INTAKE_PUBLIC)},
    **{path: "conversation.unavailable" for path in (*CONVERSATION_WRITES, *CONVERSATION_INFERENCE)},
}


def resolve_db_error(error: DatabaseOperationError, path: str, *, method: str):
    """Map a ``DatabaseOperationError`` on private ``/api/*`` routes to ``(HTTPStatus, message)``."""
    if method == "GET":
        for prefix, message in _GET_DB_PREFIX_ERRORS:
            if path.startswith(prefix):
                return HTTPStatus.SERVICE_UNAVAILABLE, message
        if path == PROJECT_CANVAS_CLAIMS:
            return HTTPStatus.SERVICE_UNAVAILABLE, "project_canvas.unavailable"
        if error.state in SCHEMA_SQLSTATES:
            return HTTPStatus.CONFLICT, "This project database needs the workbench schema. See the workbench guide."
        return HTTPStatus.SERVICE_UNAVAILABLE, "Could not read the selected research database."

    if path in CONVERSATION_WRITES or path in CONVERSATION_INFERENCE:
        code = {
            "42501": "identity",
            "P0002": "missing",
            "55006": "busy",
            "23514": "stale",
            "23505": "stale",
        }.get(error.state, "unavailable")
        return _conversation_error(f"conversation.{code}")
    if path == PROOF_NOTE_PINS:
        return HTTPStatus.SERVICE_UNAVAILABLE, "proof_note_pins.unavailable"
    if path in {PROOF_DRAFT_ROUTE, PROOF_DRAFT_DISCARD}:
        return HTTPStatus.SERVICE_UNAVAILABLE, "proof_draft_unavailable"
    if path in PROOF_WRITES:
        status = HTTPStatus.SERVICE_UNAVAILABLE if error.retryable else HTTPStatus.CONFLICT
        return status, "proof_task.unavailable" if error.retryable else "proof_task.stale"
    if path in AUTOMATION_WRITES:
        status = HTTPStatus.SERVICE_UNAVAILABLE if error.retryable else HTTPStatus.CONFLICT
        return status, "automation.unavailable" if error.retryable else "automation.stale"
    if path == LEMMA_PLAN_ROUTE:
        changed = error.state in {"P0002", "23514"}
        return (
            HTTPStatus.CONFLICT if changed else HTTPStatus.SERVICE_UNAVAILABLE,
            "lemmaPlan.stale" if changed else "lemmaPlan.unavailable",
        )
    if path in PREMISE_WRITES:
        code = {
            "42501": "identity",
            "22023": "invalid",
            "P0002": "stale",
            "23505": "stale",
            "23514": "stale",
        }.get(error.state, "unavailable")
        message = f"premise.{code}"
        return PREMISE_ERRORS[message], message
    if path in {GOAL_SELECT_ROUTE, GOAL_RELATED_ROUTE}:
        return HTTPStatus.SERVICE_UNAVAILABLE, "goalReview.unavailable"
    if path == INTAKE_REVIEW_CONFIRM_ROUTE:
        return HTTPStatus.SERVICE_UNAVAILABLE, "intakeReview.unavailable"
    if path == INTAKE_REVIEW_FIDELITY_ROUTE:
        return HTTPStatus.SERVICE_UNAVAILABLE, "intakeFidelity.unavailable"
    if path == PROJECT_CANVAS_ROUTE:
        return HTTPStatus.SERVICE_UNAVAILABLE, "project_canvas.unavailable"
    if path == "/api/claim-code":
        return HTTPStatus.SERVICE_UNAVAILABLE, "claim_code.save_failed"
    if path in LIBRARY_WRITES:
        return HTTPStatus.SERVICE_UNAVAILABLE, "libraryEdit.unavailable"
    if path in PROJECT_WRITES or path in INTAKE_PUBLIC:
        return HTTPStatus.CONFLICT, "intake.save_failed"
    if error.state == "23514" or (path == "/api/review" and not error.retryable):
        return HTTPStatus.CONFLICT, "The record has changed; refresh and try again."
    return HTTPStatus.SERVICE_UNAVAILABLE, "Could not send guidance to this project."


def resolve_get_value_error(path: str):
    if path.startswith(TEAM_SQUADS_ROUTE + "?"):
        return HTTPStatus.SERVICE_UNAVAILABLE, "team_squads.unavailable"
    return HTTPStatus.NOT_FOUND, "Research record unavailable in this project."


def resolve_post_unexpected_error(path: str):
    return HTTPStatus.INTERNAL_SERVER_ERROR, _POST_UNEXPECTED_EXACT.get(path, "Could not send guidance to this project.")
