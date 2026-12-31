"""Coordinate multi-agent research work from a Personal Agent conversation (#116)."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import UUID, uuid4

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import has_table, private_database, settings_directory
from research_multiplier.storage.managed_workspaces import LibraryError

MAX_REQUEST_BYTES = 64_000
_MAX_PLANS = 100
_MAX_REVISION = 2**53 - 1
_MAX_CONCURRENT_STEPS = 2
_STEP_ACTIONS = {"complete", "fail", "retry", "cancel", "approve"}

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS coordinator_plans (
        workspace_id TEXT NOT NULL,
        id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision > 0),
        thread_id TEXT,
        claim_id TEXT,
        status TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, id)
    );
    CREATE INDEX IF NOT EXISTS coordinator_plans_ws_idx
        ON coordinator_plans (workspace_id, updated_at DESC);
"""

_AMBIGUOUS_PATTERNS = (
    re.compile(r"\b(?:something|stuff|things|it|this|that)\b", re.IGNORECASE),
    re.compile(r"(?:看看这个|随便|处理一下|弄一下|优化一下)"),
)


class CoordinatorError(ValueError):
    pass


def _settings_file():
    return settings_directory() / "personal-coordinator.sqlite3"


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _uuid_str(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value:
        raise ValueError
    return value


def _text(value, limit, *, required=False, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError
    value.encode("utf-8")
    allowed = "\t\r\n" if multiline else ""
    if any((ord(ch) < 32 or 127 <= ord(ch) < 160) and ch not in allowed for ch in value):
        raise ValueError
    value = value.strip()
    if required and not value:
        raise ValueError
    return value


def _match_agent(agents, keywords, used_ids):
    """Select the best matching saved Team agent for a stage while balancing across distinct specialists."""
    if not agents:
        return None
    scored = []
    for agent in agents:
        haystack = " ".join(
            [
                str(agent.get("name", "")),
                str(agent.get("description", "")),
                str(agent.get("instructions", "")),
                " ".join(agent.get("skills", []) or []),
            ]
        ).lower()
        score = sum(2 for kw in keywords if kw in haystack)
        if agent.get("id") not in used_ids:
            score += 1
        scored.append((score, str(agent.get("name", "")).lower(), agent))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored[0][2]


def _build_steps(directive, agents, claim_id, claim_title):
    """Decompose a directive into a multi-stage dependency plan assigned to saved Team agents."""
    lower = directive.lower()
    wants_lit = any(k in lower for k in ("literature", "paper", "citation", "survey", "prior", "文献", "论文", "调研"))
    wants_proof = any(k in lower for k in ("proof", "prove", "lean", "lemma", "theorem", "证明", "引理", "定理"))
    wants_review = any(k in lower for k in ("review", "audit", "verify", "check", "审阅", "审查", "复核", "核验"))

    stage_specs = []
    if wants_lit:
        stage_specs.append(
            (
                "literature",
                "Gather prior literature and evidence bounds",
                ("literature", "scout", "paper", "citation", "文献"),
                False,
            )
        )
    if wants_proof or not stage_specs:
        stage_specs.append(
            (
                "execute",
                "Draft and check formal proof / core derivation",
                ("prover", "lean", "proof", "implement", "证明"),
                False,
            )
        )
    if wants_review or len(stage_specs) == 1:
        stage_specs.append(
            (
                "review",
                "Independent review and verification gate",
                ("reviewer", "review", "audit", "verify", "审阅", "审查"),
                True,
            )
        )

    used_ids: set[str] = set()
    steps = []
    prev_id: str | None = None
    for idx, (role_hint, default_title, keywords, gated) in enumerate(stage_specs, start=1):
        step_id = f"step-{idx}"
        agent = _match_agent(agents, keywords, used_ids)
        if agent is not None:
            used_ids.add(str(agent["id"]))
        depends_on = [prev_id] if prev_id else []
        target_suffix = f" ({claim_title})" if claim_title else ""
        steps.append(
            {
                "id": step_id,
                "order": idx,
                "title": f"{default_title}{target_suffix}",
                "role_hint": role_hint,
                "assigned_agent_id": str(agent["id"]) if agent else None,
                "assigned_agent_name": str(agent["name"]) if agent else "Workspace workflow",
                "depends_on": depends_on,
                "status": "needs_approval" if idx == 1 else "waiting_dependency",
                "waiting_reason": (
                    "Waiting for researcher plan approval" if idx == 1 else f"Waiting on {steps[-1]['title']}"
                ),
                "requires_approval": gated or idx == 1,
                "approved": False,
                "result_summary": "",
                "result_href": f"#claims/{claim_id}" if claim_id else "#agent-work",
                "error_message": "",
                "attempt_count": 0,
                "updated_at": _now_iso(),
            }
        )
        prev_id = step_id
    return steps


def _detect_clarifications(directive, claim_id):
    items = []
    words = directive.split()
    has_ambiguous = any(pat.search(directive) for pat in _AMBIGUOUS_PATTERNS)
    if (len(words) < 6 and len(directive) < 24) or (has_ambiguous and not claim_id):
        items.append(
            {
                "id": "clarify-scope",
                "question": "Which specific claim, theorem, or acceptance criterion should bound this delegated work?",
                "resolved": False,
                "answer": "",
            }
        )
    return items


def _recompute_plan_status(plan):
    steps = plan["steps"]
    step_by_id = {s["id"]: s for s in steps}
    running_count = sum(1 for s in steps if s["status"] == "running")

    for step in steps:
        if step["status"] in {"completed", "failed", "cancelled", "running"}:
            continue
        deps = [step_by_id[dep_id] for dep_id in step["depends_on"] if dep_id in step_by_id]
        failed_deps = [d for d in deps if d["status"] in {"failed", "cancelled"}]
        incomplete_deps = [d for d in deps if d["status"] != "completed"]

        if failed_deps:
            step["status"] = "waiting_dependency"
            step["waiting_reason"] = f"Blocked by {failed_deps[0]['title']} ({failed_deps[0]['status']})"
        elif incomplete_deps:
            step["status"] = "waiting_dependency"
            step["waiting_reason"] = f"Waiting on {incomplete_deps[0]['title']}"
        elif step["requires_approval"] and not step["approved"]:
            step["status"] = "needs_approval"
            step["waiting_reason"] = "Requires researcher approval before starting"
        elif running_count < _MAX_CONCURRENT_STEPS:
            step["status"] = "running"
            step["waiting_reason"] = ""
            step["attempt_count"] = max(1, step["attempt_count"])
            running_count += 1
        else:
            step["status"] = "ready"
            step["waiting_reason"] = f"Queued by concurrency limit ({_MAX_CONCURRENT_STEPS} active steps)"

    statuses = [s["status"] for s in steps]
    if all(st == "completed" for st in statuses):
        plan["status"] = "completed"
        plan["next_action"] = "reopen_results"
    elif any(st == "failed" for st in statuses):
        plan["status"] = "attention_needed"
        plan["next_action"] = "retry_or_cancel"
    elif all(st == "cancelled" for st in statuses):
        plan["status"] = "cancelled"
        plan["next_action"] = "start_new_directive"
    elif any(st == "needs_approval" for st in statuses):
        plan["status"] = "awaiting_approval"
        plan["next_action"] = "approve_step"
    elif any(st == "running" for st in statuses):
        plan["status"] = "running"
        plan["next_action"] = "monitor_progress"
    else:
        plan["status"] = "planned"
        plan["next_action"] = "approve_plan"


class PersonalCoordinator:
    """Coordinate multi-agent plans from a Personal Agent conversation."""

    def __init__(self, workspace, *, settings_file=None):
        try:
            identifier = paths.workspace_id(workspace)
        except (OSError, ValueError):
            identifier = None
        self._workspace_id = str(identifier) if identifier is not None else None
        self._file = Path(settings_file) if settings_file is not None else None

    @property
    def workspace_id(self):
        return self._workspace_id

    @contextmanager
    def _database(self):
        if self._workspace_id is None:
            raise CoordinatorError("coordinator.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=False) as db:
                if db is not None:
                    db.row_factory = sqlite3.Row
                    db.execute("BEGIN")
                yield db
        except (OSError, sqlite3.Error, LibraryError):
            raise CoordinatorError("coordinator.unavailable") from None

    @contextmanager
    def _write_database(self):
        if self._workspace_id is None:
            raise CoordinatorError("coordinator.unavailable")
        try:
            file = self._file if self._file is not None else _settings_file()
            with private_database(file, write=True) as db:
                if db is None:
                    raise CoordinatorError("coordinator.unavailable")
                db.row_factory = sqlite3.Row
                db.executescript(_SCHEMA)
                yield db
        except CoordinatorError:
            raise
        except (OSError, sqlite3.Error, LibraryError):
            raise CoordinatorError("coordinator.unavailable") from None

    def list_plans(self, *, thread_id=None):
        if thread_id is not None:
            try:
                thread_id = _uuid_str(thread_id)
            except ValueError:
                raise CoordinatorError("coordinator.invalid") from None
        with self._database() as db:
            if db is None or not has_table(db, "coordinator_plans"):
                return {"workspace_id": self._workspace_id, "plans": []}
            if thread_id is not None:
                rows = db.execute(
                    """
                    SELECT payload, revision FROM coordinator_plans
                    WHERE workspace_id = ? AND thread_id = ?
                    ORDER BY updated_at DESC, id DESC
                    """,
                    (self._workspace_id, thread_id),
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT payload, revision FROM coordinator_plans
                    WHERE workspace_id = ?
                    ORDER BY updated_at DESC, id DESC
                    """,
                    (self._workspace_id,),
                ).fetchall()
        plans = [{**json.loads(row["payload"]), "revision": row["revision"]} for row in rows]
        return {"workspace_id": self._workspace_id, "plans": plans}

    def create_plan(self, document, *, agents=None, preferences_store=None):
        allowed = {"directive", "thread_id", "claim_id", "claim_title"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise CoordinatorError("coordinator.invalid")
        try:
            directive = _text(document.get("directive"), 2000, required=True, multiline=True)
            thread_id = _uuid_str(document["thread_id"]) if document.get("thread_id") else None
            claim_id = _uuid_str(document["claim_id"]) if document.get("claim_id") else None
            claim_title = _text(document.get("claim_title", ""), 200) if document.get("claim_title") is not None else ""
        except ValueError:
            raise CoordinatorError("coordinator.invalid") from None

        applied_prefs = []
        if preferences_store is not None:
            try:
                ctx = preferences_store.list(include_disabled=False)
                applied_prefs = [
                    {
                        "id": str(pref["id"]),
                        "title": str(pref["title"]),
                        "scope": str(pref["scope"]),
                        "kind": str(pref["kind"]),
                    }
                    for pref in ctx.get("preferences", [])
                ]
            except Exception:
                applied_prefs = []

        now = _now_iso()
        plan_id = str(uuid4())
        steps = _build_steps(directive, agents or [], claim_id, claim_title)
        clarifications = _detect_clarifications(directive, claim_id)
        origin_href = f"#chat/{thread_id}" if thread_id else "#chat/coordinator"

        plan = {
            "id": plan_id,
            "revision": 1,
            "workspace_id": self._workspace_id,
            "thread_id": thread_id,
            "origin_href": origin_href,
            "claim_id": claim_id,
            "claim_title": claim_title,
            "directive": directive,
            "status": "awaiting_approval",
            "next_action": "approve_plan",
            "applied_preferences": applied_prefs,
            "clarifications": clarifications,
            "steps": steps,
            "reports": [
                {
                    "id": f"rep-{uuid4().hex[:8]}",
                    "kind": "plan_created",
                    "message": f"Planned {len(steps)} coordinated steps from Personal Agent directive.",
                    "href": origin_href,
                    "created_at": now,
                }
            ],
            "linked_notification_ids": [],
            "created_at": now,
            "updated_at": now,
        }
        _recompute_plan_status(plan)

        with self._write_database() as db:
            (count,) = db.execute(
                "SELECT count(*) FROM coordinator_plans WHERE workspace_id = ?",
                (self._workspace_id,),
            ).fetchone()
            if count >= _MAX_PLANS:
                raise CoordinatorError("coordinator.limit")
            db.execute(
                """
                INSERT INTO coordinator_plans (
                    workspace_id, id, revision, thread_id, claim_id, status, payload, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._workspace_id,
                    plan_id,
                    1,
                    thread_id,
                    claim_id,
                    plan["status"],
                    json.dumps(plan, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return {"plan": plan}

    def _load_for_update(self, db, plan_id, expected_revision):
        row = db.execute(
            "SELECT revision, payload FROM coordinator_plans WHERE workspace_id = ? AND id = ?",
            (self._workspace_id, plan_id),
        ).fetchone()
        if row is None:
            raise CoordinatorError("coordinator.not_found")
        if expected_revision is not None and row["revision"] != expected_revision:
            raise CoordinatorError("coordinator.conflict")
        if row["revision"] >= _MAX_REVISION:
            raise CoordinatorError("coordinator.conflict")
        return row["revision"], json.loads(row["payload"])

    def _persist(self, db, plan, next_revision):
        plan["revision"] = next_revision
        plan["updated_at"] = _now_iso()
        db.execute(
            """
            UPDATE coordinator_plans
            SET revision = ?, status = ?, payload = ?, updated_at = ?
            WHERE workspace_id = ? AND id = ?
            """,
            (
                next_revision,
                plan["status"],
                json.dumps(plan, ensure_ascii=False),
                plan["updated_at"],
                self._workspace_id,
                plan["id"],
            ),
        )
        return plan

    def _maybe_notify(self, notifications_store, plan, *, event_type, title, body, href):
        if notifications_store is None:
            return
        try:
            saved = notifications_store.save_reminder(
                {
                    "title": title[:120],
                    "note": f"[{event_type}] {body}"[:400],
                    "due_at": _now_iso(),
                    "timezone": "UTC",
                    "target_href": href,
                }
            )
            rem = saved.get("reminder")
            if rem and rem.get("id"):
                plan["linked_notification_ids"].append(str(rem["id"]))
        except Exception:
            return

    def approve(self, document):
        allowed = {"plan_id", "revision", "step_id", "clarification_answers"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise CoordinatorError("coordinator.invalid")
        try:
            plan_id = _uuid_str(document.get("plan_id"))
            expected_rev = document.get("revision")
            if expected_rev is not None and (type(expected_rev) is not int or not 1 <= expected_rev <= _MAX_REVISION):
                raise ValueError
            step_id = _text(document["step_id"], 64, required=True) if document.get("step_id") is not None else None
            answers = document.get("clarification_answers")
            if answers is not None and (
                not isinstance(answers, dict)
                or any(not isinstance(k, str) or not isinstance(v, str) for k, v in answers.items())
            ):
                raise ValueError
        except ValueError:
            raise CoordinatorError("coordinator.invalid") from None

        with self._write_database() as db:
            cur_rev, plan = self._load_for_update(db, plan_id, expected_rev)
            if answers:
                for item in plan["clarifications"]:
                    if item["id"] in answers and answers[item["id"]].strip():
                        item["answer"] = _text(answers[item["id"]], 400, multiline=True)
                        item["resolved"] = True
            now = _now_iso()
            matched = False
            for step in plan["steps"]:
                if step_id is None:
                    if step["order"] == 1 or step["status"] == "needs_approval":
                        step["approved"] = True
                        step["updated_at"] = now
                        matched = True
                elif step["id"] == step_id:
                    step["approved"] = True
                    step["updated_at"] = now
                    matched = True
            if step_id is not None and not matched:
                raise CoordinatorError("coordinator.not_found")
            _recompute_plan_status(plan)
            plan["reports"].append(
                {
                    "id": f"rep-{uuid4().hex[:8]}",
                    "kind": "approved",
                    "message": f"Approved {step_id or 'plan'} and dispatched eligible step(s).",
                    "href": plan["origin_href"],
                    "created_at": now,
                }
            )
            saved = self._persist(db, plan, cur_rev + 1)
        return {"plan": saved}

    def update_step(self, document, *, notifications_store=None):
        allowed = {"plan_id", "step_id", "action", "revision", "result_summary", "result_href", "error_message"}
        if not isinstance(document, dict) or not set(document).issubset(allowed):
            raise CoordinatorError("coordinator.invalid")
        try:
            plan_id = _uuid_str(document.get("plan_id"))
            step_id = _text(document.get("step_id"), 64, required=True)
            action = document.get("action")
            if action not in _STEP_ACTIONS:
                raise ValueError
            expected_rev = document.get("revision")
            if expected_rev is not None and (type(expected_rev) is not int or not 1 <= expected_rev <= _MAX_REVISION):
                raise ValueError
            result_summary = (
                _text(document["result_summary"], 600, multiline=True)
                if document.get("result_summary") is not None
                else ""
            )
            result_href = _text(document["result_href"], 240) if document.get("result_href") is not None else ""
            error_message = (
                _text(document["error_message"], 400, multiline=True)
                if document.get("error_message") is not None
                else ""
            )
        except ValueError:
            raise CoordinatorError("coordinator.invalid") from None

        with self._write_database() as db:
            cur_rev, plan = self._load_for_update(db, plan_id, expected_rev)
            step = next((item for item in plan["steps"] if item["id"] == step_id), None)
            if step is None:
                raise CoordinatorError("coordinator.not_found")
            now = _now_iso()

            if action == "approve":
                step["approved"] = True
                step["updated_at"] = now
            elif action == "complete":
                step["status"] = "completed"
                step["waiting_reason"] = ""
                step["error_message"] = ""
                step["result_summary"] = result_summary or f"Completed {step['title']}."
                if result_href:
                    step["result_href"] = result_href
                step["updated_at"] = now
                plan["reports"].append(
                    {
                        "id": f"rep-{uuid4().hex[:8]}",
                        "kind": "step_completed",
                        "message": f"{step['assigned_agent_name']} completed: {step['result_summary']}",
                        "href": step["result_href"],
                        "created_at": now,
                    }
                )
            elif action == "fail":
                step["status"] = "failed"
                step["error_message"] = error_message or "Step execution failed and can be retried."
                step["waiting_reason"] = ""
                step["updated_at"] = now
                plan["reports"].append(
                    {
                        "id": f"rep-{uuid4().hex[:8]}",
                        "kind": "step_failed",
                        "message": f"{step['assigned_agent_name']} failed on {step['title']}: {step['error_message']}",
                        "href": plan["origin_href"],
                        "created_at": now,
                    }
                )
                self._maybe_notify(
                    notifications_store,
                    plan,
                    event_type="decision_needed",
                    title=f"Action needed: {step['title']}",
                    body=step["error_message"],
                    href="#chat/coordinator",
                )
            elif action == "retry":
                step["status"] = "running"
                step["error_message"] = ""
                step["waiting_reason"] = ""
                step["attempt_count"] = int(step.get("attempt_count", 0)) + 1
                step["updated_at"] = now
                plan["reports"].append(
                    {
                        "id": f"rep-{uuid4().hex[:8]}",
                        "kind": "step_retried",
                        "message": f"Retried {step['title']} (attempt {step['attempt_count']}).",
                        "href": plan["origin_href"],
                        "created_at": now,
                    }
                )
            elif action == "cancel":
                step["status"] = "cancelled"
                step["waiting_reason"] = "Cancelled by researcher"
                step["updated_at"] = now
                plan["reports"].append(
                    {
                        "id": f"rep-{uuid4().hex[:8]}",
                        "kind": "step_cancelled",
                        "message": f"Cancelled {step['title']}.",
                        "href": plan["origin_href"],
                        "created_at": now,
                    }
                )

            _recompute_plan_status(plan)
            if plan["status"] == "completed":
                final_href = plan["steps"][-1]["result_href"]
                plan["reports"].append(
                    {
                        "id": f"rep-{uuid4().hex[:8]}",
                        "kind": "plan_completed",
                        "message": "All coordinated steps finished; reopen the linked result in context.",
                        "href": final_href,
                        "created_at": now,
                    }
                )
                self._maybe_notify(
                    notifications_store,
                    plan,
                    event_type="review_ready",
                    title=f"Coordinated work complete: {plan['claim_title'] or plan['directive'][:60]}",
                    body=plan["steps"][-1]["result_summary"],
                    href=final_href,
                )
            saved = self._persist(db, plan, cur_rev + 1)
        return {"plan": saved}
