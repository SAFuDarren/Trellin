"""Query parameter and JSON request body validation for the local workbench."""

import json
from typing import overload
from urllib.parse import parse_qs
from uuid import UUID

from research_multiplier.workflows import workbench_results

from .errors import BadRequest


MAX_GUIDANCE_BYTES = 16_384
MAX_CLARIFICATION_BYTES = 64_000
MAX_PROJECT_BYTES = 240_000


def uuid_parameters(query, *fields):
    try:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=len(fields))
        if values.keys() != set(fields) or any(len(value) != 1 for value in values.values()):
            raise ValueError
        return tuple(UUID(values[field][0]) for field in fields)
    except (ValueError, KeyError):
        raise BadRequest("Supply one valid UUID for each requested reference.") from None


@overload
def results_page_parameters(query, *, reference: None = None) -> tuple[int | None, str | None]: ...


@overload
def results_page_parameters(query, *, reference: str) -> tuple[int | None, str | None, UUID]: ...


def results_page_parameters(query, *, reference: str | None = None):
    if not query and reference is None:
        return None, None
    allowed = {"limit", "cursor"}
    if reference is not None:
        allowed.add(reference)
    try:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=len(allowed))
    except ValueError:
        raise BadRequest("results.invalid_limit") from None
    if not values.keys() <= allowed:
        raise BadRequest("results.invalid_limit")
    limit = None
    if "limit" in values:
        if len(values["limit"]) != 1:
            raise BadRequest("results.invalid_limit")
        try:
            limit = workbench_results.parse_page_limit(values["limit"][0])
        except workbench_results.ResultsError as error:
            raise BadRequest(str(error)) from None
    cursor = None
    if "cursor" in values:
        if len(values["cursor"]) != 1 or not values["cursor"][0]:
            raise BadRequest("results.invalid_cursor")
        cursor = values["cursor"][0]
    if reference is not None:
        try:
            value, = values[reference]
            return limit, cursor, UUID(value)
        except (KeyError, ValueError):
            raise BadRequest("Supply one valid UUID for each requested reference.") from None
    return limit, cursor


def reference_parameter(query):
    try:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
        if values.keys() != {"code"} or len(values["code"]) != 1:
            raise ValueError
        return values["code"][0]
    except ValueError:
        raise BadRequest("claim_code.invalid") from None


def proof_draft_query(query):
    try:
        parameters = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
        if parameters.keys() != {"claim_id", "node_id"} or any(len(v) != 1 for v in parameters.values()):
            raise ValueError
        return UUID(parameters["claim_id"][0]), parameters["node_id"][0]
    except ValueError:
        raise BadRequest("proof_draft_invalid") from None


def parse_json_body(headers, rfile, limit=MAX_GUIDANCE_BYTES):
    if (headers.get_content_type() != "application/json" or headers.get_all("Transfer-Encoding")
            or headers.get_all("Content-Encoding")):
        raise BadRequest("Send a UTF-8 JSON message.")
    lengths = headers.get_all("Content-Length", ())
    try:
        length = int(lengths[0]) if len(lengths) == 1 and lengths[0].isascii() and lengths[0].isdigit() else 0
        if not 0 < length <= limit:
            raise ValueError
        return json.loads(rfile.read(length).decode("utf-8"))
    except (ValueError, RecursionError):
        raise BadRequest("Send one UTF-8 JSON message.") from None


def parse_review_body(body):
    try:
        required = {"evidence_id", "action", "reason"}
        if not isinstance(body, dict) or not required <= body.keys() <= required | {"actor"}:
            raise ValueError
        actor = body["actor"].strip() if "actor" in body else None
        reason = body["reason"].strip()
        if (body["action"] not in ("approve", "return") or not 0 < len(reason) <= 2000
                or (actor is not None and not 0 < len(actor) <= 120)):
            raise ValueError
        return UUID(body["evidence_id"]), body["action"], actor, reason
    except (ValueError, AttributeError, TypeError):
        raise BadRequest("Supply the evidence, approve or return, and a reason.") from None


def parse_guidance_body(body):
    try:
        required = {"claim_id", "statement_id", "request_id", "node_id", "text"}
        if not isinstance(body, dict) or not required <= body.keys() <= required | {
            "audience", "confirm_release", "draft_revision",
        }:
            raise ValueError
        return (
            UUID(body["claim_id"]),
            UUID(body["statement_id"]),
            UUID(body["request_id"]),
            body["node_id"],
            body["text"],
            body.get("audience", "local"),
            body.get("confirm_release", False),
            UUID(body["draft_revision"]) if "draft_revision" in body else None,
        )
    except (ValueError, AttributeError, TypeError, RecursionError):
        raise BadRequest("Supply one valid guidance message with a claim, a node and a request ID.") from None


def parse_proof_draft_body(body, *, discard):
    fields = {"claim_id", "node_id", "expected_revision"}
    if not discard:
        fields.add("text")
    try:
        if not isinstance(body, dict) or body.keys() != fields:
            raise ValueError
        revision = body["expected_revision"]
        values = (UUID(body["claim_id"]), body["node_id"], UUID(revision) if discard or revision is not None else None)
    except (ValueError, AttributeError, TypeError):
        raise BadRequest("proof_draft_invalid") from None
    return values, None if discard else body["text"]
