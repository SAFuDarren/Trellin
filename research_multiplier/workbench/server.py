"""Serve a project-bound proof graph on the IPv4 loopback interface."""

from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4
import webbrowser

from research_multiplier.models import connections
from research_multiplier.proof.lean_watch import LakeWatch
from research_multiplier.protocol.serialization import json_default
from research_multiplier.storage import paths
from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.storage.postgres import DatabaseOperationError, Store
from research_multiplier.workbench.runtime_updates import RuntimeUpdates
from research_multiplier.workflows import (
    doctor,
    intake_fidelity,
    lean_setup,
    proof_graph,
    release_updates,
    research_progress,
    workbench_activity,
    workbench_agent_work,
    workbench_auto_claim,
    workbench_agents,
    workbench_automation,
    workbench_clarification,
    workbench_conversation_activity,
    workbench_conversations,
    workbench_coordinator,
    workbench_guidance,
    workbench_intake,
    workbench_lemma_plans,
    workbench_notifications,
    workbench_methods,
    workbench_preferences,
    workbench_premises,
    workbench_project_canvas,
    workbench_proof_drafts,
    workbench_proof_tasks,
    workbench_reading,
    workbench_research_issues,
    workbench_role_models,
    workbench_skills,
    workbench_squad_runs,
    workbench_squads,
)

from .errors import (
    BadRequest as _BadRequest,
    MissingAssets as _MissingAssets,
    MissingSchema as _MissingSchema,
    SCHEMA_SQLSTATES as _SCHEMA_SQLSTATES,
    V1_ERRORS as _V1_ERRORS,
    resolve_api_error,
    resolve_db_error,
    resolve_get_value_error,
    resolve_post_unexpected_error,
)
from .params import MAX_GUIDANCE_BYTES, parse_json_body
from .routes_api import Attachment, dispatch_get, dispatch_post
from .routes_v1 import handle_get_v1, handle_post_v1
from .store_pool import DEFAULT_IDLE_SECONDS, DEFAULT_POOL_SIZE, HumanStorePool


# The interface is built from web/ into the package (docs/engineering.md); only its exact files are served.
_APP_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".json": "application/json; charset=utf-8",
}
_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
           "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
_LOG = logging.getLogger(__name__)
_DOCTOR_SECONDS = 120
_AGENT_WORK_RETRY_DELAYS = (0.25, 0.5, 1.0)
_SQUAD_RECONCILE_SECONDS = 15

# Re-exported module references retained for existing callers and tests.
_RETAINED_MODULES = (workbench_activity, workbench_guidance, workbench_premises)


def _app_assets():
    """Map the built interface to exact request paths; anything not built is simply absent."""
    override = os.environ.get("RM_WORKBENCH_APP_DIR", "").strip()
    app = Path(override) if override else files("research_multiplier.workbench").joinpath("app")
    if not app.is_dir():
        return {}
    found = {}
    index = app.joinpath("index.html")
    if index.is_file():
        found["/"] = (index.read_bytes(), _APP_TYPES[".html"])
    assets = app.joinpath("assets")
    if assets.is_dir():
        for entry in assets.iterdir():
            suffix = "." + entry.name.rsplit(".", 1)[-1] if "." in entry.name else ""
            if entry.is_file() and suffix in _APP_TYPES:
                found[f"/assets/{entry.name}"] = (entry.read_bytes(), _APP_TYPES[suffix])
    return found


class WorkbenchServer(ThreadingHTTPServer):
    def __init__(
        self,
        workspace,
        claim_id=None,
        port=0,
        *,
        pool_size=DEFAULT_POOL_SIZE,
        pool_idle_seconds=DEFAULT_IDLE_SECONDS,
    ):
        self.workspace = workspace
        self.claim_id = claim_id
        self.session = secrets.token_urlsafe(32)
        self.assets = _app_assets()
        if "/" not in self.assets:
            raise _MissingAssets(
                "The workbench interface is missing from this installation. "
                "Run 'pnpm --dir web build' in a source checkout or reinstall the package."
            )
        self._doctor = (0.0, None)
        self._doctor_lock = threading.Lock()
        self._intake_lock = threading.Lock()
        self.connections = connections.Registry()
        self.team_squads = workbench_squads.TeamSquads(workspace)
        self.team_agents = workbench_agents.AgentProfiles(workspace)
        self.team_skills = workbench_skills.SkillsLibrary(workspace)
        self.working_preferences = workbench_preferences.WorkingPreferences(workspace)
        self.notifications = workbench_notifications.ResearchNotifications(workspace)
        self.research_methods = workbench_methods.ResearchMethods(workspace)
        self.coordinator = workbench_coordinator.PersonalCoordinator(workspace)
        self.reading = workbench_reading.PaperReadingWorkspace(workspace)
        self.role_models = workbench_role_models.RoleModels(workspace)
        self.project_canvas = workbench_project_canvas.ProjectCanvas(workspace)
        self.public_intake = workbench_intake.PublicIntake(self.connections)
        self.conversation_activity = workbench_conversation_activity.ConversationActivity(workspace)
        self.discussions = workbench_conversations.Discussions(
            self.connections, self.team_agents, self.working_preferences, self.conversation_activity
        )
        self.agent_work = workbench_agent_work.AgentWork(self.connections, self.team_agents)
        self.squad_runs = workbench_squad_runs.SquadRuns(
            self.team_squads, self.agent_work, self._offer_source_inputs, self._capture_source_inputs,
            self._check_reviewed_source, self._describe_run_directory, self._use_run_directory,
        )
        self.auto_claims = workbench_auto_claim.AutoClaims(self.squad_runs, self.current_source_observations)
        self._squad_wakeup = threading.Event()
        self._agent_work_lock = threading.Lock()
        self._agent_work_wakeup = threading.Event()
        self._agent_work_thread = None
        self._proof_task_lock = threading.Lock()
        self._lemma_plan_lock = threading.Lock()
        self._lean_setup_lock = threading.Lock()
        self._store_pool = HumanStorePool(
            lambda: Store(),
            max_size=pool_size,
            idle_timeout=pool_idle_seconds,
        )
        self.closing = threading.Event()
        self.source_observer = None
        self._running_policy = None
        self._failed_policy = None
        self.runtime_updates = RuntimeUpdates(self._local_proof_worker)
        self.release_updates = release_updates.ReleaseUpdates()
        super().__init__(("127.0.0.1", port), _Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"

    @property
    def launch_url(self):
        return f"{self.origin}/#session={self.session}"

    @contextmanager
    def open_store(self):
        with paths.use_workspace(self.workspace, strict=True), Store() as store:
            yield store

    def serve_forever(self, poll_interval=0.5):
        if os.environ.get("RM_SCHEDULER_DSN"):
            threading.Thread(target=self._resume_squads, name="trellin-squad-runs", daemon=True).start()
        return super().serve_forever(poll_interval)

    def _resume_squads(self):
        worker = uuid4()
        while not self.closing.is_set():
            self._squad_wakeup.clear()
            try:
                with paths.use_workspace(self.workspace, strict=True), Store() as store:
                    try:
                        self.auto_claims.poll(store)
                    except (ValueError, OSError) as error:
                        _LOG.warning("Work auto-claim could not advance (%s).", type(error).__name__)
                    delay = self.squad_runs.poll(store, worker)
            except (ValueError, OSError) as error:
                _LOG.warning("Squad worker could not read or advance a run (%s).", type(error).__name__)
                delay = 5
            if not self.closing.is_set():
                # An approval committed by another process cannot set this process's event.
                timeout = _SQUAD_RECONCILE_SECONDS if delay is None else min(delay, _SQUAD_RECONCILE_SECONDS)
                self._squad_wakeup.wait(timeout)

    def server_close(self):
        self.closing.set()
        self._squad_wakeup.set()
        self._agent_work_wakeup.set()
        self._store_pool.close()
        super().server_close()

    def read(self, action, *values) -> Any:
        # Request threads do not inherit the CLI's workspace ContextVar.
        return self._store_pool.run(self.workspace, action, values, read_only=True)

    def write(self, action, *values) -> Any:
        return self._store_pool.run(self.workspace, action, values, read_only=False)

    def _offer_source_inputs(self, reference_ids):
        if self.source_observer is None:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable")
        try:
            return self.source_observer.verified_inputs(reference_ids)
        except LibraryError:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable") from None

    def _capture_source_inputs(self, pins, byte_budget):
        if self.source_observer is None:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable")
        try:
            return self.source_observer.capture_inputs(pins, byte_budget)
        except LibraryError:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable") from None

    def retire_run_directory(self, document, *, confirm):
        def retire(store):
            return self.squad_runs.retire_directory(store, self.source_observer, document, confirm=confirm)

        return (self.write if confirm else self.read)(retire)

    def apply_reviewed_patch(self, document):
        def apply(store):
            return self.squad_runs.apply_reviewed_patch(store, self.source_observer, self.workspace, document)

        return self.write(apply)

    def _describe_run_directory(self, mode, revision, files):
        if self.source_observer is None:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable")
        try:
            return self.source_observer.describe_run_directory(mode, revision, files)
        except (OSError, ValueError):
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable") from None

    def _use_run_directory(self, run, directory, files, previous, **output):
        if self.source_observer is None:
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_unavailable")
        try:
            return self.source_observer.use_run_directory(run, directory, files, previous, **output)
        except (OSError, ValueError):
            raise workbench_research_issues.ResearchIssuePreviewError("research_issue.input_changed") from None

    def _check_reviewed_source(self, revision, files):
        try:
            if self.source_observer is not None:
                return self.source_observer.check_pinned_source(revision, files)
        except (LibraryError, OSError):
            pass
        return "unavailable", [{"reason": "source_unavailable"}]

    def source_generation(self):
        return self.source_observer.generation if self.source_observer is not None else 0

    def current_source_observations(self):
        return self.source_observer.current_snapshot() if self.source_observer is not None else None

    def _research_work_snapshot(self, store):
        records = workbench_research_issues.list_offers(store, self.current_source_observations())
        return {"items": records["issues"], "next_cursor": None}

    def _research_issue_snapshot(self, store, offer_id):
        issue = workbench_research_issues.read_offer_status(store, offer_id, self.current_source_observations)
        return {"issue": issue}

    def verify_lemma_plan(self, document):
        if self.closing.is_set() or not self._lemma_plan_lock.acquire(blocking=False):
            raise workbench_lemma_plans.LemmaPlanError("lemmaPlan.busy")
        try:
            # The verifier records its own receipts after local Lean returns.
            with paths.use_workspace(self.workspace, strict=True), Store() as store:
                return workbench_lemma_plans.verify(store, document)
        finally:
            self._lemma_plan_lock.release()

    def prepare_clarification(self, workspace_id, identifier, document):
        # The existing workflow locks the request and commits only after the model returns.
        with paths.use_workspace(self.workspace, strict=True), Store() as store:
            return workbench_clarification.prepare(store, workspace_id, identifier, document)

    def review_intake_fidelity(self, document):
        if self.closing.is_set() or not self._intake_lock.acquire(blocking=False):
            raise intake_fidelity.FidelityError("intakeFidelity.busy")
        try:
            # Keep the workspace bound for adapter accounting. Each snapshot gets a fresh read transaction.
            with paths.use_workspace(self.workspace, strict=True):
                if isinstance(document, dict) and "connection_id" in document:
                    return intake_fidelity.review(self.read, document, public_intake=self.public_intake)
                return intake_fidelity.review(self.read, document)
        finally:
            self._intake_lock.release()

    def write_project(self, action, document):
        if action not in (workbench_intake.draft, self.public_intake.draft):
            return self.write(action, document)
        if not self._intake_lock.acquire(blocking=False):
            raise workbench_intake.IntakeError("intake.busy")
        try:
            # Intake makes one durable database write after inference. A slow
            # local model need not hold a database transaction open.
            with paths.use_workspace(self.workspace, strict=True), Store() as store:
                return action(store, document)
        finally:
            self._intake_lock.release()

    def send_conversation(self, document):
        result, accepted = self.write(self.discussions.accept, document)
        if accepted:
            identifier = result["thread"]["id"]
            request = UUID(document["request_id"])
            try:
                threading.Thread(target=self._work_on_conversation, args=(identifier, request), daemon=True).start()
            except RuntimeError:
                self.write(workbench_conversations.interrupted, identifier, request)
                return self.read(workbench_conversations.thread, self.team_agents, identifier)
        return result

    def agent_work_tasks(self):
        result = self.read(workbench_agent_work.private_list_tasks)
        if any(task["status"] in {"queued", "running"} and not task.get("archived_workspace_id")
               for task in result["tasks"]):
            self._wake_agent_work()
        return result

    def dispatch_agent_work(self, action, document):
        result = self.write(action, document)
        if result["task"]["status"] in {"queued", "running"}:
            self._wake_agent_work()
        return result

    def _wake_agent_work(self):
        if self.closing.is_set() or not os.environ.get("RM_SCHEDULER_DSN"):
            return
        with self._agent_work_lock:
            if self._agent_work_thread is None or not self._agent_work_thread.is_alive():
                self._agent_work_thread = threading.Thread(target=self._run_agent_work, daemon=True)
                try:
                    self._agent_work_thread.start()
                except RuntimeError:
                    self._agent_work_thread = None
                    return  # The queued record is available on the next open.
            self._agent_work_wakeup.set()

    def _run_agent_work(self):
        worker = uuid4()
        retries = 0
        while not self.closing.is_set():
            self._agent_work_wakeup.clear()
            try:
                with paths.use_workspace(self.workspace, strict=True), Store() as store:
                    worked = self.agent_work.work_one(store, worker)
            except (ValueError, OSError) as error:
                retryable = isinstance(error, OSError) or (
                    isinstance(error, DatabaseOperationError) and error.role == "scheduler" and error.retryable
                )
                if not retryable:
                    _LOG.warning("Workbench Agent work polling paused (%s).", type(error).__name__)
                    break
                if retries == len(_AGENT_WORK_RETRY_DELAYS):
                    _LOG.warning("Workbench Agent work polling paused after %d retries (%s).",
                                 retries, type(error).__name__)
                    break
                delay = _AGENT_WORK_RETRY_DELAYS[retries]
                retries += 1
                _LOG.info("Workbench Agent work polling retry %d in %.2fs (%s).",
                          retries, delay, type(error).__name__)
                if self.closing.wait(delay):
                    break
                # Poll the durable queue again; a claimed attempt is never replayed by this loop.
                continue
            retries = 0
            if worked:
                continue
            with self._agent_work_lock:
                if not self._agent_work_wakeup.is_set():
                    self._agent_work_thread = None
                    return
        with self._agent_work_lock:
            self._agent_work_thread = None

    def _work_on_conversation(self, thread_id, request_id):
        try:
            with paths.use_workspace(self.workspace, strict=True), Store() as store:
                self.discussions.run(store, thread_id, request_id)
        except Exception as error:
            _LOG.error("Workbench conversation worker stopped (%s).", type(error).__name__)
            # An ambiguous dispatch is never replayed. Recover the thread and
            # keep its submitted message even if the worker stopped.
            try:
                self.write(workbench_conversations.interrupted, thread_id, request_id)
            except (ValueError, OSError):
                pass  # The durable deadline exposes the interruption on re-open.

    def doctor(self, fresh=False):
        """Run the read-only installation check, reusing a recent report unless a fresh one is requested."""
        with self._doctor_lock:
            checked, report = self._doctor
            if fresh or report is None or time.monotonic() - checked > _DOCTOR_SECONDS:
                with paths.use_workspace(self.workspace, strict=True):
                    report = doctor.diagnose()
                self._doctor = (time.monotonic(), report)
            return report

    def lean_setup_status(self):
        """Read-only status check of the workspace Lean 4.19.0 setup without modifying files."""
        with paths.use_workspace(self.workspace, strict=True):
            return lean_setup.lean_environment_status(self.workspace)

    def prepare_lean_setup(self, *, fetch_mathlib=False):
        """Prepare the pinned Lean project directory (and optional Mathlib cache) once at a time."""
        if self.closing.is_set() or not self._lean_setup_lock.acquire(blocking=False):
            raise lean_setup.LeanSetupError("lean_setup.busy")
        try:
            with paths.use_workspace(self.workspace, strict=True):
                result = lean_setup.prepare_lean_environment(self.workspace, fetch_mathlib=fetch_mathlib)
            with self._doctor_lock:
                self._doctor = (0.0, None)
            return result
        finally:
            self._lean_setup_lock.release()

    def add_guidance(self, claim_id, statement_id, request_id, node_id, text, audience, confirmed, draft_revision=None):
        return self.write(workbench_proof_drafts.queue_guidance, claim_id, statement_id, request_id,
                          node_id, text, audience, confirmed, draft_revision)

    def _local_proof_worker(self):
        with self._proof_task_lock:
            return self._running_policy, self._failed_policy

    def proof_task(self, claim_id):
        task = self.read(workbench_proof_tasks.snapshot, claim_id)
        policy = task["policy"]
        if policy and task["state"] in {"authorized", "waiting"}:
            with self._proof_task_lock:
                if str(policy["id"]) == self._running_policy:
                    return {**task, "state": "running", "can_start": False}
                if str(policy["id"]) == self._failed_policy:
                    return {**task, "state": "failed", "blocker": "proof_task.worker_failed"}
        return task

    def start_proof_task(self, document):
        with self._proof_task_lock:
            if self._running_policy is not None:
                raise workbench_proof_tasks.ProofTaskError("proof_task.busy")
            result = self.write(workbench_proof_tasks.start, document)
            if not self._start_worker(str(result["policy_id"]), "public_model" in document,
                                      result.get("route_parallelism", 1)):
                raise workbench_proof_tasks.ProofTaskError("proof_task.worker_failed")
            return {"policy_id": result["policy_id"]}

    def _start_worker(self, identifier, connected_model=False, route_slots=1):
        """Work on one approved policy in the background. The caller holds the proof task lock."""
        self._running_policy = identifier
        self._failed_policy = None
        try:
            threading.Thread(target=self._work_on_proof, args=(identifier, connected_model, route_slots), daemon=True).start()
        except RuntimeError:
            self._running_policy = None
            self._failed_policy = identifier
            return False
        return True

    def approve_automation(self, document):
        """Approve the reviewed rule, then give it a first run when the project's worker slot is free (#94)."""
        with self._proof_task_lock:
            result, first = self.write(workbench_automation.approve_once, document)
            if not first:
                return {**result, "run": "already"}
            if self._running_policy is not None:
                return {**result, "run": "waiting"}
            started = self._start_worker(result["policy_id"], route_slots=result.get("route_parallelism", 1))
            return {**result, "run": "started" if started else "failed"}

    def _work_on_proof(self, identifier, connected_model, route_slots):
        failed = True
        try:
            with paths.use_workspace(self.workspace, strict=True):
                lake_watch = LakeWatch()
                failed = False
                while not self.closing.is_set():
                    cycle = research_progress.advance_cycle("combined", 1, [identifier], route_slots, lake_watch=lake_watch,
                                                           public_model_policies=connected_model)
                    failed = bool(cycle["errors"])
                    if failed or not cycle["lean_runs"] or cycle["lean_runs"][0]["status"] != "search_continues":
                        break
        except Exception as error:
            failed = True
            _LOG.error("Workbench proof worker stopped (%s).", type(error).__name__)
        finally:
            with self._proof_task_lock:
                self._running_policy = None
                if failed:
                    self._failed_policy = identifier


class _Handler(BaseHTTPRequestHandler):
    server: WorkbenchServer
    server_version = "ResearchMultiplier/1.0"
    request_id: str | None = None

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_):
        pass  # Do not record project URLs, IDs or request headers.

    def _headers(self, status, content, length=None, *, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content)
        if length is not None:
            self.send_header("Content-Length", str(length))
        if filename is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", _POLICY)
        if self.request_id is not None:
            self.send_header("X-Request-Id", self.request_id)
        self.end_headers()

    def _send(self, status, content, body, *, filename=None):
        self._headers(status, content, len(body), filename=filename)
        self.wfile.write(body)

    def _json(self, status, payload):
        body = json.dumps(payload, default=json_default, ensure_ascii=False).encode("utf-8")
        self._send(status, "application/json; charset=utf-8", body)

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _v1_error(self, code):
        status, message = _V1_ERRORS[code]
        self._json(status, {"error": {"code": code, "message": message, "request_id": self.request_id}})

    def _trusted(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return False
        origins = self.headers.get_all("Origin")
        return not origins or origins == [self.server.origin]

    def _authorized(self):
        tokens = self.headers.get_all("X-RM-Session", ())
        return (len(tokens) == 1 and tokens[0].isascii()
                and secrets.compare_digest(tokens[0], self.server.session))

    def _body(self, limit=MAX_GUIDANCE_BYTES):
        return parse_json_body(self.headers, self.rfile, limit)

    def do_GET(self):
        if self.path.startswith("/api/v1/"):
            handle_get_v1(self)
            return
        try:
            if not self._trusted():
                self._error(HTTPStatus.FORBIDDEN, "Open the workbench using its local launch address.")
                return
            try:
                route = urlsplit(self.path)
            except ValueError as error:
                raise _BadRequest("Invalid request path.") from error
            if route.scheme or route.netloc or route.fragment:
                raise _BadRequest("Use a local request path.")
            if route.path in self.server.assets and not route.query:
                body, content_type = self.server.assets[route.path]
                self._send(HTTPStatus.OK, content_type, body)
                return
            if not route.path.startswith("/api/"):
                self._error(HTTPStatus.NOT_FOUND, "Page unavailable.")
                return
            if not self._authorized():
                self._error(HTTPStatus.FORBIDDEN, "Open the workbench using the session link from its launcher.")
                return
            result = dispatch_get(self, route)
            if result is None:
                self._error(HTTPStatus.NOT_FOUND, "Research record unavailable.")
                return
            if isinstance(result, Attachment):
                self._send(HTTPStatus.OK, "application/octet-stream", result.body, filename=result.filename)
            else:
                self._json(HTTPStatus.OK, result)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception as error:
            if resolved := resolve_api_error(error, method="GET"):
                self._error(*resolved)
            elif isinstance(error, DatabaseOperationError):
                self._error(*resolve_db_error(error, self.path, method="GET"))
            elif isinstance(error, ValueError):
                self._error(*resolve_get_value_error(self.path))
            else:
                _LOG.error("Workbench request failed (%s).", type(error).__name__)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Could not load the workbench view.")

    def do_POST(self):
        if self.path.startswith("/api/v1/"):
            handle_post_v1(self)
            return
        try:
            if (not self._trusted() or self.headers.get_all("Origin") != [self.server.origin]
                    or not self._authorized()):
                self._error(HTTPStatus.FORBIDDEN, "Submit guidance from the local workbench session.")
                return
            outcome = dispatch_post(self)
            if outcome is None:
                self._error(HTTPStatus.NOT_FOUND, "Page unavailable.")
                return
            status, payload = outcome
            self._json(status, payload)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception as error:
            if resolved := resolve_api_error(error, method="POST"):
                self._error(*resolved)
            elif isinstance(error, DatabaseOperationError):
                self._error(*resolve_db_error(error, self.path, method="POST"))
            else:
                _LOG.error("Workbench write failed (%s).", type(error).__name__)
                self._error(*resolve_post_unexpected_error(self.path))


def _check_schema(store):
    installed = store.query("human", """
        SELECT to_regprocedure('rm.proof_graph_basis_impact(uuid,uuid)') IS NOT NULL AS installed
    """)[0]["installed"]
    if not installed:
        raise _MissingSchema("The workbench requires database revision 0069. See docs/proof-workbench.md.")


def serve(workspace, *, claim_id=None, port=0, open_browser=True):
    if not 0 <= port <= 65535:
        raise ValueError("Choose a port from 0 to 65535.")
    with WorkbenchServer(workspace, claim_id, port) as server:
        server.read(_check_schema)
        if claim_id is not None:
            server.read(proof_graph.snapshot, claim_id)
        print(f"Research Multiplier workbench: {server.launch_url}", flush=True)
        print("Press Ctrl+C to close the workbench.", flush=True)
        if open_browser:
            webbrowser.open(server.launch_url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
