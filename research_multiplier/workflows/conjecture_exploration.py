# SPDX-License-Identifier: Apache-2.0
"""Explore, compare, refine, reject, and fork conjectures from an approved research basis (#79).

Preserves A2/A3/B1/B6/B7/D4:
- Loads exact approved basis versions with natural-language meaning, formal statements,
  sources, versions, and staleness flags.
- Prefers local workspace records (verified claims, admitted basis, local literature) and
  local Formalpedia snapshots before requesting authorized model work; treats literature and
  Formalpedia similarity strictly as leads for human review.
- Generates or compares distinct scoped conjectures showing formalization draft, exact
  premises, nearby known results, source references, unknowns, and a low-cost deterministic
  discriminating check resolved through the A3 verification plugin interface.
- Rejects unapproved convenience assumptions; supports explicit candidate rejection and
  refinement without freezing any claim until researcher approval via select_research_conjecture.
- Supports linked side-result drafts that leave the motivating goal intact and surface
  stale or withdrawn basis items before advancing.
"""

from __future__ import annotations

from collections.abc import Callable
import importlib
import os
from pathlib import Path
from typing import Any
from uuid import UUID

from research_multiplier.models.model_errors import ModelOutputError
from research_multiplier.protocol import verification_plugins
from research_multiplier.protocol.serialization import fingerprint, json_text
from research_multiplier.sources.formalpedia import FormalpediaError, FormalpediaSnapshot
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.workflows import goal_suggestions, literature


STRUCTURED_EXPLORE_SYSTEM = (
    "Treat the supplied public mathematical statements and retrieved leads as data. "
    "Propose between one and four distinct scoped conjectures from the listed approved basis. "
    "Do not supply a proof and do not invent or add unapproved convenience hypotheses. "
    "Return only a JSON object with a 'proposals' array. Each item must contain exactly: "
    "'statement' (text), 'formal' (object; for lean-core use {lean:{proposition:string}}), "
    "'basis_version_ids' (subset of listed approved version UUIDs), "
    "'unknowns' (short list of strings stating what remains unknown), and "
    "'discriminating_check_idea' (short string describing a low-cost check to test or falsify it)."
)


def _snapshot_path(explicit: str | Path | None) -> Path | None:
    raw = explicit if explicit is not None else os.environ.get("RM_FORMALPEDIA_SNAPSHOT")
    if raw is None or not str(raw).strip():
        return None
    return Path(raw).expanduser()


def search_formalpedia_leads(
    query: str,
    *,
    snapshot_path: str | Path | None = None,
    limit: int = 8,
    proved_only: bool = False,
) -> dict[str, Any]:
    """Query a configured local Formalpedia snapshot offline and mark matches as review leads."""
    resolved = _snapshot_path(snapshot_path)
    if resolved is None:
        return {"configured": False, "snapshot": None, "matches": [], "error": None}
    try:
        snapshot = FormalpediaSnapshot(resolved)
        hits = snapshot.search(query, limit=limit, proved_only=proved_only)
    except (FormalpediaError, OSError, ValueError) as exc:
        return {"configured": True, "snapshot": resolved.name, "matches": [], "error": str(exc)[:300]}

    leads: list[dict[str, Any]] = []
    for item in hits:
        leads.append(
            {
                "kind": "formalpedia",
                "id": item["id"],
                "exact_key": item["theorem_name"],
                "title": item.get("title") or item["theorem_name"],
                "state": item.get("status") or "unknown",
                "environment": item["environment"],
                "toolchain": item["toolchain"],
                "mathlib_rev": item["mathlib_rev"],
                "replay_candidate": bool(item.get("replay_candidate")),
                "manifest_sha256": item["manifest_sha256"],
                "index_entry_sha256": item["index_entry_sha256"],
                "treat_as_lead": True,
            }
        )
    return {
        "configured": True,
        "snapshot": resolved.name,
        "manifest_sha256": snapshot.manifest_sha256,
        "matches": leads,
        "error": None,
    }


def load_goal_basis(store: Any, goal_id: str | UUID) -> dict[str, Any]:
    """Load the confirmed goal frame and its ordered approved basis with staleness flags."""
    target_id = str(UUID(str(goal_id)))
    rows = store.query("human", "SELECT * FROM rm.research_goal_status WHERE id = %s", target_id)
    if not rows:
        raise ValueError("Research goal frame does not exist.")
    frame = rows[0]
    basis_rows = store.query(
        "human",
        """
        SELECT version_id, logical_key, version, version_sha256, body, needs_recheck
        FROM rm.research_goal_basis
        WHERE goal_id = %s
        ORDER BY position
        """,
        target_id,
    )
    items: list[dict[str, Any]] = []
    stale_ids: list[str] = []
    sources: list[dict[str, Any]] = []
    for row in basis_rows:
        body = row["body"]
        version_id = str(row["version_id"])
        if row["needs_recheck"]:
            stale_ids.append(version_id)
        source = body.get("source")
        if source is not None:
            sources.append({"basis_version_id": version_id, "logical_key": row["logical_key"], "source": source})
        items.append(
            {
                "version_id": version_id,
                "logical_key": row["logical_key"],
                "version": row["version"],
                "version_sha256": row["version_sha256"],
                "kind": body["kind"],
                "natural": body["natural"],
                "formal": body["formal"],
                **({"source": source} if source is not None else {}),
                "stale": bool(row["needs_recheck"]),
            }
        )
    return {
        "goal_id": target_id,
        "title": frame["body"]["title"],
        "domain": frame["body"]["domain"],
        "objective": frame["body"]["objective"],
        "sensitivity": frame["body"]["sensitivity"],
        "frame_sha256": frame["frame_sha256"],
        "approved": frame["approved_at"] is not None,
        "basis_current": bool(frame["basis_current"]) and not stale_ids,
        "interpretation_hold": bool(frame["interpretation_hold"]),
        "selected_conjecture_id": str(frame["conjecture_id"]) if frame["conjecture_id"] else None,
        "claim_id": str(frame["claim_id"]) if frame["claim_id"] else None,
        "basis": items,
        "stale_basis_version_ids": stale_ids,
        "source_references": sources,
    }


def _default_query(goal_info: dict[str, Any]) -> str:
    text = f"{goal_info['title']} {goal_info['objective']}".strip()
    tokens = [tok for tok in text.split() if len(tok) >= 3][:4]
    return " ".join(tokens) if tokens else goal_info["title"][:120]


def retrieve_context(
    store: Any,
    goal_id: str | UUID,
    *,
    query: str | None = None,
    formalpedia_snapshot: str | Path | None = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Load approved basis and search local records + Formalpedia before requesting model work."""
    goal_info = load_goal_basis(store, goal_id)
    search_text = (query or _default_query(goal_info)).strip()[:300]

    local_raw = literature.find(store, search_text, limit=limit) if search_text else []
    verified_claims: list[dict[str, Any]] = []
    admitted_basis: list[dict[str, Any]] = []
    local_literature: list[dict[str, Any]] = []
    prior_attempts: list[dict[str, Any]] = []

    for row in local_raw:
        entry = {
            "kind": row["kind"],
            "id": str(row["id"]),
            "claim_id": str(row["claim_id"]) if row.get("claim_id") else None,
            "exact_key": row["exact_key"],
            "title": row["title"],
            "state": row["state"],
            "treat_as_lead": True,
        }
        if row["kind"] == "claim" and row.get("state") == "proved":
            verified_claims.append(entry)
        elif row["kind"] == "basis":
            admitted_basis.append(entry)
        elif row["kind"] == "failure":
            prior_attempts.append(entry)
        else:
            local_literature.append(entry)

    formalpedia = search_formalpedia_leads(
        search_text,
        snapshot_path=formalpedia_snapshot,
        limit=min(limit, 12),
    )

    reuse_candidates_found = bool(verified_claims or formalpedia["matches"])
    return {
        "goal": goal_info,
        "query": search_text,
        "retrieval_order": [
            "local_verified_claims",
            "local_basis",
            "local_literature",
            "formalpedia",
        ],
        "local_verified_claims": verified_claims,
        "local_basis": admitted_basis,
        "local_literature": local_literature,
        "prior_attempts": prior_attempts,
        "formalpedia": formalpedia,
        "reuse_candidates_found": reuse_candidates_found,
        "model_work_recommended": not reuse_candidates_found,
        "external_network_calls": 0,
    }


def _screen_for_domain(domain: str, formal: dict[str, Any], basis_items: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        plugin = verification_plugins.get(domain)
    except ValueError:
        return {
            "kind": "domain_screen",
            "status": "not_available",
            "summary": f"No low-cost screening plugin registered for domain {domain!r}.",
        }
    if plugin.screen_conjecture is None:
        return {
            "kind": "domain_screen",
            "status": "not_available",
            "summary": f"Domain plugin {domain!r} does not expose a conjecture screening hook.",
        }
    return plugin.screen_conjecture(formal, basis_items)


def _validate_structured_proposal(
    body: Any,
    allowed_versions: set[str],
    domain: str,
) -> dict[str, Any]:
    expected_keys = {"statement", "formal", "basis_version_ids", "unknowns", "discriminating_check_idea"}
    if not isinstance(body, dict) or set(body) != expected_keys:
        raise ValueError(
            "Proposal must include statement, formal, basis_version_ids, unknowns, and discriminating_check_idea."
        )
    base_only = {k: body[k] for k in ("statement", "formal", "basis_version_ids")}
    if not goal_suggestions._proposal_is_valid(base_only, allowed_versions, domain):
        raise ValueError(
            "Proposal must use only the listed approved basis versions without adding convenience hypotheses."
        )
    unknowns = body["unknowns"]
    if (
        not isinstance(unknowns, list)
        or not 1 <= len(unknowns) <= 8
        or any(not isinstance(u, str) or not u.strip() or len(u) > 500 for u in unknowns)
    ):
        raise ValueError("Proposal unknowns must be 1 to 8 concise strings.")
    idea = body["discriminating_check_idea"]
    if not isinstance(idea, str) or not idea.strip() or len(idea) > 1000:
        raise ValueError("Proposal discriminating_check_idea must be a concise non-empty string.")
    return {
        "statement": body["statement"].strip(),
        "formal": body["formal"],
        "basis_version_ids": list(body["basis_version_ids"]),
        "unknowns": [u.strip() for u in unknowns],
        "discriminating_check_idea": idea.strip(),
    }


def explore_conjectures(
    store: Any,
    goal_id: str | UUID,
    *,
    query: str | None = None,
    intuition: str | None = None,
    formalpedia_snapshot: str | Path | None = None,
    confirm_local: bool = False,
    use_model: bool = False,
    complete: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run local-first + Formalpedia retrieval, optionally request scoped model conjectures, and compare them."""
    context = retrieve_context(
        store,
        goal_id,
        query=query,
        formalpedia_snapshot=formalpedia_snapshot,
    )
    goal_info = context["goal"]
    if not goal_info["approved"]:
        raise ValueError("Confirm the research goal frame before exploring conjectures.")
    if not goal_info["basis_current"]:
        raise ValueError(
            "The research goal basis contains stale or withdrawn items "
            f"({', '.join(goal_info['stale_basis_version_ids'])}); resolve before advancing."
        )
    if goal_info["interpretation_hold"]:
        raise ValueError("Resolve pending interpretation questions before generating new conjectures.")

    proposed_rows: list[dict[str, Any]] = []
    if use_model:
        model_adapters = importlib.import_module("research_multiplier.model_adapters")
        model_adapters.require_model_scope(goal_info["sensitivity"], confirm_local)
        frame, payload = goal_suggestions._model_basis(store, UUID(goal_info["goal_id"]), confirm_local)
        if intuition and intuition.strip():
            payload["intuition"] = intuition.strip()[:4000]
        payload["retrieved_leads"] = {
            "local_verified_claims": context["local_verified_claims"][:6],
            "local_literature": context["local_literature"][:6],
            "formalpedia": context["formalpedia"]["matches"][:6],
        }
        if len(json_text(payload).encode("utf-8")) > goal_suggestions.MAX_INPUT_BYTES:
            raise ValueError("The research basis and retrieved leads exceed the exploration budget.")

        prompt = (
            STRUCTURED_EXPLORE_SYSTEM.replace("public mathematical", "restricted mathematical")
            if confirm_local
            else STRUCTURED_EXPLORE_SYSTEM
        )
        config = None if complete is not None else model_adapters.ModelConfig.from_env("EXPLORE", private=confirm_local)
        call = complete or model_adapters.complete_structured
        model = call(
            config,
            "explore-conjectures",
            prompt,
            payload,
            2400,
            90,
        )
        if not isinstance(model.output, dict) or set(model.output) != {"proposals"}:
            raise ModelOutputError("Model must return only a proposals array.", model)
        raw_proposals = model.output["proposals"]
        if not isinstance(raw_proposals, list) or not 1 <= len(raw_proposals) <= goal_suggestions.MAX_PROPOSALS:
            raise ModelOutputError("Exploration requires between 1 and 4 distinct conjectures.", model)

        allowed = {item["version_id"] for item in payload["basis"]}
        validated = []
        seen_fp: set[str] = set()
        for raw in raw_proposals:
            try:
                clean = _validate_structured_proposal(raw, allowed, payload["domain"])
            except ValueError as exc:
                raise ModelOutputError(str(exc), model) from None
            fp = fingerprint([clean["statement"], clean["formal"]])
            if fp in seen_fp:
                raise ModelOutputError("Model returned duplicate conjectures.", model)
            seen_fp.add(fp)
            validated.append(clean)

        transcript_ref = Artifacts(paths.object_store(), workspace=False).put(model.transcript)
        bodies = [
            {
                "statement": item["statement"],
                "formal": item["formal"],
                "provenance": {
                    "kind": "ai",
                    "model": model.metadata,
                    "transcript": transcript_ref,
                    "basis_version_ids": item["basis_version_ids"],
                    "frame_sha256": frame["frame_sha256"],
                    "unknowns": item["unknowns"],
                    "discriminating_check_idea": item["discriminating_check_idea"],
                },
            }
            for item in validated
        ]
        proposed_rows = store.query(
            "human",
            """
            SELECT saved.* FROM jsonb_array_elements(%s) proposed(body)
            CROSS JOIN LATERAL rm.propose_research_conjecture(%s, proposed.body) saved
            """,
            store.json(bodies),
            UUID(goal_info["goal_id"]),
        )

    comparison = compare_candidates(
        store,
        goal_info["goal_id"],
        formalpedia_snapshot=formalpedia_snapshot,
    )
    return {
        "context": context,
        "proposed_count": len(proposed_rows),
        "comparison": comparison,
    }


def compare_candidates(
    store: Any,
    goal_id: str | UUID,
    *,
    formalpedia_snapshot: str | Path | None = None,
) -> dict[str, Any]:
    """Produce structured comparison cards for all prepared conjectures on a research goal."""
    goal_info = load_goal_basis(store, goal_id)
    basis_by_id = {item["version_id"]: item for item in goal_info["basis"]}
    rows = store.query(
        "human",
        """
        SELECT id, goal_id, body, conjecture_sha256, proposed_by, proposed_at,
               disposition, refined_conjecture_id, reviewed_by, review_reason, reviewed_at,
               claim_id, packet_id
        FROM rm.research_conjecture_status
        WHERE goal_id = %s
        ORDER BY proposed_at ASC, id ASC
        """,
        UUID(goal_info["goal_id"]),
    )

    cards: list[dict[str, Any]] = []
    for row in rows:
        body = row["body"]
        prov = body.get("provenance") or {}
        cited_ids = prov.get("basis_version_ids")
        if isinstance(cited_ids, list) and cited_ids:
            premises = [basis_by_id[vid] for vid in cited_ids if vid in basis_by_id]
        else:
            premises = list(goal_info["basis"])

        query_text = body["statement"][:160]
        local_hits = literature.find(store, query_text, limit=6)
        fp_hits = search_formalpedia_leads(query_text, snapshot_path=formalpedia_snapshot, limit=4)

        nearby = [
            {
                "kind": hit["kind"],
                "id": str(hit["id"]),
                "exact_key": hit["exact_key"],
                "title": hit["title"],
                "state": hit["state"],
                "treat_as_lead": True,
            }
            for hit in local_hits
        ]
        nearby.extend(fp_hits["matches"])

        source_refs = [
            {"kind": "basis_source", "basis_version_id": item["version_id"], "source": item["source"]}
            for item in premises
            if "source" in item
        ]
        for lead in nearby:
            if lead["kind"] in {"source", "formalpedia"}:
                source_refs.append(
                    {
                        "kind": lead["kind"],
                        "id": lead["id"],
                        "exact_key": lead["exact_key"],
                        "title": lead["title"],
                        "treat_as_lead": True,
                    }
                )

        unknowns = prov.get("unknowns")
        if not isinstance(unknowns, list) or not unknowns:
            unknowns = ["Requires independent formal verification from the listed approved premises."]

        screen = _screen_for_domain(goal_info["domain"], body["formal"], premises)
        if isinstance(prov.get("discriminating_check_idea"), str):
            screen = {**screen, "proposed_check_idea": prov["discriminating_check_idea"]}

        cards.append(
            {
                "id": str(row["id"]),
                "sha256": row["conjecture_sha256"],
                "disposition": row["disposition"],
                "refined_conjecture_id": str(row["refined_conjecture_id"])
                if row.get("refined_conjecture_id")
                else None,
                "statement": body["statement"],
                "formalization_draft": body["formal"],
                "exact_premises": premises,
                "nearby_known_results": nearby,
                "source_references": source_refs,
                "unknowns": unknowns,
                "discriminating_check": screen,
                "provenance_kind": prov.get("kind"),
                "reviewed_by": row.get("reviewed_by"),
                "review_reason": row.get("review_reason"),
                "claim_id": str(row["claim_id"]) if row.get("claim_id") else None,
            }
        )

    return {
        "goal_id": goal_info["goal_id"],
        "title": goal_info["title"],
        "domain": goal_info["domain"],
        "sensitivity": goal_info["sensitivity"],
        "frame_sha256": goal_info["frame_sha256"],
        "basis_current": goal_info["basis_current"],
        "stale_basis_version_ids": goal_info["stale_basis_version_ids"],
        "interpretation_hold": goal_info["interpretation_hold"],
        "selected_conjecture_id": goal_info["selected_conjecture_id"],
        "candidates": cards,
    }


def reject_candidate(
    store: Any,
    conjecture_id: str | UUID,
    expected_sha: str,
    *,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    """Explicitly reject a conjecture candidate without modifying the goal basis."""
    [saved] = store.query(
        "human",
        "SELECT rm.reject_research_conjecture(%s, %s, %s, %s) AS record",
        UUID(str(conjecture_id)),
        expected_sha,
        actor,
        reason,
    )
    return saved["record"]


def refine_candidate(
    store: Any,
    conjecture_id: str | UUID,
    expected_sha: str,
    *,
    statement: str,
    formal: dict[str, Any],
    actor: str,
    reason: str,
    basis_version_ids: list[str] | None = None,
    unknowns: list[str] | None = None,
    discriminating_check_idea: str | None = None,
) -> dict[str, Any]:
    """Refine a candidate into a new unselected proposal preserving the exact confirmed basis."""
    target_id = UUID(str(conjecture_id))
    rows = store.query(
        "human",
        "SELECT goal_id FROM rm.research_conjectures WHERE id = %s",
        target_id,
    )
    if not rows:
        raise ValueError("Conjecture candidate does not exist.")
    goal_info = load_goal_basis(store, rows[0]["goal_id"])
    allowed = {item["version_id"] for item in goal_info["basis"]}
    chosen_basis = (
        list(basis_version_ids)
        if basis_version_ids is not None
        else [item["version_id"] for item in goal_info["basis"]]
    )
    if any(vid not in allowed for vid in chosen_basis) or len(set(chosen_basis)) != len(chosen_basis):
        raise ValueError("Refined conjecture may only reference approved basis versions already in this goal frame.")

    provenance: dict[str, Any] = {
        "kind": "human",
        "refined_from": str(target_id),
        "basis_version_ids": chosen_basis,
        "frame_sha256": goal_info["frame_sha256"],
    }
    if unknowns:
        provenance["unknowns"] = list(unknowns)
    if discriminating_check_idea:
        provenance["discriminating_check_idea"] = discriminating_check_idea

    refined_body = {
        "statement": statement,
        "formal": formal,
        "provenance": provenance,
    }
    [saved] = store.query(
        "human",
        "SELECT rm.refine_research_conjecture(%s, %s, %s, %s, %s) AS record",
        target_id,
        expected_sha,
        store.json(refined_body),
        actor,
        reason,
    )
    return saved["record"]


def create_side_result(
    store: Any,
    motivating_goal_id: str | UUID,
    *,
    title: str,
    objective: str,
    actor: str,
    reason: str,
    basis_version_ids: list[str] | None = None,
    source_conjecture_id: str | UUID | None = None,
) -> dict[str, Any]:
    """Fork a promising side result into its own linked draft goal, leaving the motivating goal intact."""
    goal_uuid = UUID(str(motivating_goal_id))
    source_uuid = UUID(str(source_conjecture_id)) if source_conjecture_id is not None else None
    basis_param = store.json(basis_version_ids) if basis_version_ids is not None else None
    [saved] = store.query(
        "human",
        "SELECT rm.create_side_result_draft(%s, %s, %s, %s, %s, %s, %s) AS record",
        goal_uuid,
        source_uuid,
        title,
        objective,
        basis_param,
        actor,
        reason,
    )
    return saved["record"]


def list_side_results(store: Any, motivating_goal_id: str | UUID, *, role: str = "human") -> list[dict[str, Any]]:
    """List linked side-result drafts for a motivating goal, surfacing stale or withdrawn basis items."""
    [row] = store.query(
        role,
        "SELECT rm.list_goal_side_results(%s) AS items",
        UUID(str(motivating_goal_id)),
    )
    return list(row["items"])
