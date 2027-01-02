"""Versioned /api/v1/* HTTP route handlers and SSE event stream for the local workbench."""

from http import HTTPStatus
import json
import logging
import sys
import threading
import time
from uuid import UUID, uuid4

from research_multiplier.protocol.serialization import json_default
from research_multiplier.storage.managed_workspaces import LibraryError, uuid_text
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import (
    proof_graph,
    workbench_activity,
    workbench_agent_work,
    workbench_clarification,
    workbench_guidance,
    workbench_premises,
    workbench_proof_drafts,
    workbench_research_issues,
    workbench_results,
    workbench_review,
    workbench_sections,
    workbench_squad_runs,
    workspace_events,
)

from .errors import BadRequest, MissingWorkspace, V1_ERRORS
from .params import MAX_CLARIFICATION_BYTES, results_page_parameters


_LOG = logging.getLogger(__name__)
_ACCESS_LOG_LOCK = threading.Lock()
_CLARIFICATION_WRITES = {
    "answer": workbench_clarification.answer,
    "prepare": workbench_clarification.prepare,
    "confirm": workbench_clarification.confirm,
}
_SECTION_SNAPSHOTS = {
    "inbox": "inbox",
    "library": "library",
    "progress": "progress",
    "team": "team",
    "decision-records": "decision_records",
}


def activity_snapshot(store, claim_id):
    return {
        **workbench_activity.snapshot(store, claim_id),
        **workbench_guidance.activity(store, claim_id),
        "proof_draft_available": workbench_proof_drafts.installed(store),
    }


def _workspace_snapshot(store, workspace_id, snapshot, *values):
    if store.workspace_id != workspace_id:
        raise MissingWorkspace
    return snapshot(store, *values)


def _claims_snapshot(store, claim_id):
    index = proof_graph.claim_index(store)
    payload = {"items": index["claims"], "next_cursor": None, "claim_id": claim_id}
    if "claim_codes" in index:
        payload["claim_codes"] = index["claim_codes"]
    return payload


def _agent_work_snapshot(store):
    snapshot = workbench_agent_work.list_tasks(store)
    return {"items": snapshot["tasks"], "next_cursor": None, "available": snapshot["available"]}


def _work_results_snapshot(store, limit=None, cursor=None):
    page_limit = workbench_results.DEFAULT_PAGE_SIZE if limit is None else limit
    return workbench_results.list_results(store, page_limit, cursor)


def _work_result_detail_snapshot(store, task_id):
    detail = workbench_results.result_detail(store, task_id)
    if detail is None:
        raise workbench_agent_work.AgentWorkError("missing")
    return detail


def _squad_runs_snapshot(store):
    snapshot = workbench_squad_runs.list_runs(store)
    return {"items": snapshot["runs"], "next_cursor": None, "available": snapshot["available"]}


def _evidence_snapshot(store, limit=None, cursor=None):
    page_limit = workbench_results.DEFAULT_PAGE_SIZE if limit is None else limit
    return workbench_results.list_evidence(store, page_limit, cursor)


def _evidence_detail_snapshot(store, evidence_id):
    detail = workbench_results.evidence_detail(store, evidence_id)
    if detail is None:
        raise workbench_agent_work.AgentWorkError("missing")
    return detail


def _v1_logged_reply(handler, route, start, code, payload, *, success=HTTPStatus.OK):
    status = V1_ERRORS[code][0] if code else success
    entry = {
        "route": route,
        "status": status,
        "request_id": handler.request_id,
        "duration_ms": round((time.monotonic() - start) * 1000, 3),
    }
    with _ACCESS_LOG_LOCK:
        print(json.dumps(entry, separators=(",", ":")), file=sys.stderr)
    try:
        if code:
            handler._v1_error(code)
        else:
            handler._json(status, payload)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass


def _workspace_read_reply(handler, workspace, resource, snapshot, *values, record_id=None, allow_query=False):
    if not handler._trusted():
        return "request.forbidden", None
    if not handler._authorized():
        return "request.unauthenticated", None
    prefix = "research_issue" if resource == "research-issues" else resource.replace("-", "_")
    try:
        workspace_id = UUID(workspace)
        if str(workspace_id) != workspace.lower():
            raise ValueError
        if record_id is not None:
            record = UUID(record_id)
            if str(record) != record_id.lower():
                raise ValueError
            values = (record, *values)
    except ValueError:
        return f"{prefix}.not_found", None
    if "#" in handler.path or (not allow_query and "?" in handler.path):
        return f"{prefix}.invalid_query", None
    try:
        return None, handler.server.read(_workspace_snapshot, workspace_id, snapshot, *values)
    except (MissingWorkspace, workbench_activity.ClaimActivityNotFound, proof_graph.ClaimGraphNotFound):
        return f"{prefix}.not_found", None
    except workbench_research_issues.ResearchIssuePreviewError as error:
        return str(error), None
    except workbench_results.ResultsError as error:
        code = str(error)
        if code in {"results.invalid_limit", "results.invalid_cursor"}:
            return f"{prefix}.{code.removeprefix('results.')}", None
        return f"{prefix}.invalid_query", None
    except workbench_agent_work.AgentWorkError as error:
        code = {
            "agentWork.identity": f"{prefix}.identity_required",
            "agentWork.missing": f"{prefix}.not_found",
            "agentWork.upgrade": f"{prefix}.upgrade_required",
            "agentWork.deliveryUnavailable": f"{prefix}.delivery_unavailable",
            "agentWork.unavailable": "database.unavailable",
        }.get(error.code, "request.failed")
        return code, None
    except ValueError:
        # Store configuration and driver errors can contain sensitive connection details.
        return "database.unavailable", None
    except Exception:
        return "request.failed", None


def _get_workspace_read(handler, workspace, resource, snapshot, *values, record_id=None, route_path=None, allow_query=False):
    start = time.monotonic()
    code, payload = _workspace_read_reply(
        handler, workspace, resource, snapshot, *values, record_id=record_id, allow_query=allow_query
    )
    route = f"/api/v1/workspaces/{{workspace_id}}/{route_path or resource}"
    _v1_logged_reply(handler, route, start, code, payload)


def _get_paginated_workspace_read(handler, workspace, resource, snapshot):
    route = f"/api/v1/workspaces/{{workspace_id}}/{resource}"
    prefix = resource.replace("-", "_")
    start = time.monotonic()
    if not handler._trusted():
        _v1_logged_reply(handler, route, start, "request.forbidden", None)
        return
    if not handler._authorized():
        _v1_logged_reply(handler, route, start, "request.unauthenticated", None)
        return
    if "#" in handler.path:
        _v1_logged_reply(handler, route, start, f"{prefix}.invalid_query", None)
        return
    raw_query = handler.path.split("?", 1)[1] if "?" in handler.path else ""
    try:
        page_params = results_page_parameters(raw_query)
        limit, cursor = page_params[0], page_params[1]
    except BadRequest as error:
        key = str(error)
        mapped = (
            f"{prefix}.{key.removeprefix('results.')}"
            if key in {"results.invalid_limit", "results.invalid_cursor"}
            else f"{prefix}.invalid_query"
        )
        _v1_logged_reply(handler, route, start, mapped, None)
        return
    _get_workspace_read(handler, workspace, resource, snapshot, limit, cursor, allow_query=True)


def _v1_clarification(handler, path):
    try:
        if len(path) != (7 if handler.command == "GET" else 8):
            raise workbench_clarification.ClarificationError("clarification.not_found")
        try:
            workspace_id, identifier = UUID(path[4]), UUID(path[6])
        except ValueError:
            raise workbench_clarification.ClarificationError("clarification.not_found") from None
        if handler.command == "GET":
            result = handler.server.read(workbench_clarification.detail, workspace_id, identifier)
        else:
            action = _CLARIFICATION_WRITES.get(path[7])
            if action is None:
                raise workbench_clarification.ClarificationError("clarification.not_found")
            document = handler._body(MAX_CLARIFICATION_BYTES)
            if action is workbench_clarification.prepare:
                result = handler.server.prepare_clarification(workspace_id, identifier, document)
            else:
                result = handler.server.write(action, workspace_id, identifier, document)
        handler._json(HTTPStatus.OK, result)
    except BadRequest:
        handler._v1_error("clarification.invalid")
    except workbench_clarification.ClarificationError as error:
        handler._v1_error(str(error))
    except DatabaseOperationError as error:
        code = {
            "22023": "clarification.invalid",
            "23514": "clarification.stale",
            "P0002": "clarification.stale",
            "42501": "clarification.identity_required",
        }
        handler._v1_error(code.get(error.state, "database.unavailable"))
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        return
    except Exception as error:
        _LOG.error("Versioned workbench clarification failed (%s).", type(error).__name__)
        handler._v1_error("request.failed")


def _stream_events(handler, path):
    if len(path) != 6 or path[3] != "workspaces" or path[5] != "events":
        handler._v1_error("events.not_found")
        return
    try:
        workspace_id = UUID(path[4])
    except ValueError:
        handler._v1_error("events.not_found")
        return
    cursors = handler.headers.get_all("Last-Event-ID", ())
    if len(cursors) > 1 or (cursors and not 1 <= len(cursors[0]) <= 19):
        handler._v1_error("events.invalid_cursor")
        return
    after = None
    if cursors:
        cursor = cursors[0]
        if not cursor.isascii() or not cursor.isdecimal() or int(cursor) >= 2**63:
            handler._v1_error("events.invalid_cursor")
            return
        after = int(cursor)
    streaming = False
    workbench_updates = handler.headers.get("X-RM-Workbench-Updates") == workspace_events.FULL_COVERAGE
    try:
        with handler.server.open_store() as store:
            with workspace_events.subscribe(
                store, workspace_id, after, closing=handler.server.closing,
                runtime_version=handler.server.runtime_updates.version if workbench_updates else None,
                source_generation=handler.server.source_generation if workbench_updates else None,
            ) as events:
                handler.close_connection = True
                streaming = True
                handler._headers(HTTPStatus.OK, "text/event-stream; charset=utf-8")
                handler.wfile.write(b": connected\n\n")
                handler.wfile.flush()
                for event in events:
                    if event is None:
                        frame = b": heartbeat\n\n"
                    elif event is workspace_events.RUNTIME_CHANGED:
                        frame = b": workbench-runtime-changed\n\n"
                    elif event is workspace_events.SOURCE_CHANGED:
                        frame = b": workbench-source-changed\n\n"
                    elif isinstance(event, dict):
                        data = json.dumps(event, default=json_default, ensure_ascii=False, separators=(",", ":"))
                        frame = f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n".encode("utf-8")
                    else:
                        continue
                    handler.wfile.write(frame)
                    handler.wfile.flush()
    except workspace_events.WorkspaceEventError as error:
        if not streaming:
            handler._v1_error(str(error))
    except DatabaseOperationError:
        if not streaming:
            handler._v1_error("database.unavailable")
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        return
    except Exception as error:
        _LOG.error("Workbench event stream failed (%s).", type(error).__name__)
        if not streaming:
            handler._v1_error("request.failed")


def handle_get_v1(handler):
    handler.request_id = str(uuid4())
    read_path = handler.path.split("?", 1)[0].split("#", 1)[0].split("/")
    if len(read_path) in (6, 7) and read_path[3] == "workspaces":
        workspace, resource, *references = read_path[4:]
        if resource == "claims" and not references:
            _get_workspace_read(handler, workspace, resource, _claims_snapshot, handler.server.claim_id)
            return
        if resource == "research-issues":
            if references:
                _get_workspace_read(
                    handler, workspace, resource, handler.server._research_issue_snapshot,
                    record_id=references[0], route_path="research-issues/{offer_id}",
                )
            else:
                _get_workspace_read(handler, workspace, resource, handler.server._research_work_snapshot)
            return
        if resource == "agent-work":
            if references:
                _get_workspace_read(
                    handler, workspace, resource, workbench_agent_work.task_detail,
                    record_id=references[0], route_path="agent-work/{task_id}",
                )
            else:
                _get_workspace_read(handler, workspace, resource, _agent_work_snapshot)
            return
        if resource == "work-results":
            if references:
                _get_workspace_read(
                    handler, workspace, resource, _work_result_detail_snapshot,
                    record_id=references[0], route_path="work-results/{task_id}",
                )
            else:
                _get_paginated_workspace_read(handler, workspace, resource, _work_results_snapshot)
            return
        if resource == "evidence":
            if references:
                _get_workspace_read(
                    handler, workspace, resource, _evidence_detail_snapshot,
                    record_id=references[0], route_path="evidence/{evidence_id}",
                )
            else:
                _get_paginated_workspace_read(handler, workspace, resource, _evidence_snapshot)
            return
        if resource == "squad-runs":
            if references:
                _get_workspace_read(
                    handler, workspace, resource, workbench_squad_runs.read_run,
                    record_id=references[0], route_path="squad-runs/{run_id}",
                )
            else:
                _get_workspace_read(handler, workspace, resource, _squad_runs_snapshot)
            return
        if not references and resource in _SECTION_SNAPSHOTS:
            _get_workspace_read(
                handler, workspace, resource, getattr(workbench_sections, _SECTION_SNAPSHOTS[resource])
            )
            return
    if len(read_path) == 8 and read_path[3] == "workspaces" and read_path[5] == "claims":
        workspace, claim_id, view = read_path[4], read_path[6], read_path[7]
        snapshot = {"activity": activity_snapshot, "graph": workbench_premises.graph}.get(view)
        if snapshot is not None:
            _get_workspace_read(
                handler, workspace, f"claim-{view}", snapshot,
                record_id=claim_id, route_path=f"claims/{{claim_id}}/{view}",
            )
            return
    if not handler._trusted():
        handler._v1_error("request.forbidden")
        return
    if not handler._authorized():
        handler._v1_error("request.unauthenticated")
        return
    path = handler.path.split("/")
    if len(path) > 5 and path[3] == "workspaces" and path[5] == "clarifications":
        _v1_clarification(handler, path)
        return
    _stream_events(handler, path)


def _v1_post_error(handler):
    if not handler._trusted() or handler.headers.get_all("Origin") != [handler.server.origin]:
        return "request.forbidden"
    if not handler._authorized():
        return "request.unauthenticated"
    return None


def _research_issue_reply(handler, workspace, *, offer=False):
    if code := _v1_post_error(handler):
        return code, None
    try:
        workspace_id = UUID(workspace)
        if str(workspace_id) != workspace:
            raise ValueError
    except ValueError:
        return "research_issue.not_found", None
    if "?" in handler.path or "#" in handler.path:
        return "research_issue.invalid", None
    try:
        document = handler._body(workbench_research_issues.MAX_REQUEST_BYTES)
        if not offer:
            return None, handler.server.read(
                _workspace_snapshot, workspace_id, workbench_research_issues.preview, document,
            )
        keys = handler.headers.get_all("Idempotency-Key", ())
        if len(keys) != 1 or uuid_text(keys[0]) != keys[0]:
            return "research_issue.invalid", None
        if not isinstance(document, dict) or document.keys() not in ({"direction"}, {"direction", "inputs"}):
            return "research_issue.invalid", None
        return None, handler.server.write(
            _workspace_snapshot, workspace_id, workbench_research_issues.offer,
            {"offer_id": keys[0], **document}, handler.server._offer_source_inputs,
        )
    except (BadRequest, LibraryError):
        return "research_issue.invalid", None
    except MissingWorkspace:
        return "research_issue.not_found", None
    except workbench_research_issues.ResearchIssuePreviewError as error:
        code = str(error)
        return ("idempotency.conflict" if code == "research_issue.conflict" else code), None
    except (DatabaseOperationError, ValueError):
        return "database.unavailable", None
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        raise
    except Exception:
        return "request.failed", None


def handle_post_v1(handler):
    handler.request_id = str(uuid4())
    try:
        research = handler.path.split("?", 1)[0].split("#", 1)[0].split("/")
        if len(research) in (6, 7) and research[3] == "workspaces" and research[5:] in (
            ["research-issues"], ["research-issues", "preview"],
        ):
            start = time.monotonic()
            offer = len(research) == 6
            route = "/api/v1/workspaces/{workspace_id}/research-issues" + ("" if offer else "/preview")
            code, payload = _research_issue_reply(handler, research[4], offer=offer)
            _v1_logged_reply(handler, route, start, code, payload, success=HTTPStatus.CREATED if offer else HTTPStatus.OK)
            return
        if code := _v1_post_error(handler):
            handler._v1_error(code)
            return
        path = handler.path.split("/")
        if len(path) > 5 and path[3] == "workspaces" and path[5] == "clarifications":
            _v1_clarification(handler, path)
            return
        if len(path) != 8 or path[3] != "workspaces" or path[5] != "evidence" or path[7] != "reviews":
            handler._v1_error("review.not_found")
            return
        try:
            workspace_id, evidence_id = UUID(path[4]), UUID(path[6])
        except ValueError:
            handler._v1_error("review.not_found")
            return
        keys = handler.headers.get_all("Idempotency-Key", ())
        try:
            if len(keys) != 1:
                raise ValueError
            idempotency_key = UUID(keys[0])
            if str(idempotency_key) != keys[0].lower():
                raise ValueError
        except ValueError:
            handler._v1_error("request.invalid")
            return
        result = handler.server.write(
            workbench_review.authenticated, workspace_id, evidence_id, handler._body(), idempotency_key,
        )
        handler._json(HTTPStatus.CREATED, result)
    except BadRequest:
        handler._v1_error("request.invalid")
    except workbench_review.ReviewError as error:
        handler._v1_error(str(error))
    except DatabaseOperationError:
        handler._v1_error("database.unavailable")
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        return
    except Exception as error:
        _LOG.error("Versioned workbench review failed (%s).", type(error).__name__)
        handler._v1_error("request.failed")
