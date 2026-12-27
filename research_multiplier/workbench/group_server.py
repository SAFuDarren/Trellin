# SPDX-License-Identifier: Apache-2.0
"""Self-hosted group authentication, invitation, and workspace-metadata HTTP server (#450).

Uses the same ThreadingHTTPServer + StorePool + structured request-ID logging architecture
as the local workbench while keeping local single-user routes and bindings completely separate.
"""

from __future__ import annotations

import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import sys
import threading
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from research_multiplier.protocol.serialization import json_default
from research_multiplier.storage.postgres import DatabaseOperationError, Store
from research_multiplier.workflows import group_auth, group_isolation


_LOG = logging.getLogger(__name__)
_ACCESS_LOG_LOCK = threading.Lock()
MAX_BODY_BYTES = 262_144

_ERROR_STATUS: dict[str, HTTPStatus] = {
    "auth.invalid_secret": HTTPStatus.BAD_REQUEST,
    "auth.invalid_code": HTTPStatus.UNAUTHORIZED,
    "auth.code_consumed": HTTPStatus.UNAUTHORIZED,
    "auth.code_expired": HTTPStatus.UNAUTHORIZED,
    "auth.code_locked": HTTPStatus.TOO_MANY_REQUESTS,
    "auth.membership_required": HTTPStatus.FORBIDDEN,
    "auth.user_disabled": HTTPStatus.FORBIDDEN,
    "oidc.invalid_token": HTTPStatus.UNAUTHORIZED,
    "oidc.unsupported_alg": HTTPStatus.UNAUTHORIZED,
    "oidc.invalid_signature": HTTPStatus.UNAUTHORIZED,
    "oidc.unknown_key": HTTPStatus.UNAUTHORIZED,
    "oidc.invalid_issuer": HTTPStatus.UNAUTHORIZED,
    "oidc.invalid_audience": HTTPStatus.UNAUTHORIZED,
    "oidc.token_expired": HTTPStatus.UNAUTHORIZED,
    "oidc.invalid_claims": HTTPStatus.UNAUTHORIZED,
    "oidc.invalid_nonce": HTTPStatus.UNAUTHORIZED,
    "oidc.email_unverified": HTTPStatus.FORBIDDEN,
    "oidc.not_configured": HTTPStatus.NOT_IMPLEMENTED,
    "invitation.invalid_role": HTTPStatus.BAD_REQUEST,
    "invitation.not_found": HTTPStatus.NOT_FOUND,
    "invitation.revoked": HTTPStatus.CONFLICT,
    "invitation.consumed": HTTPStatus.CONFLICT,
    "invitation.expired": HTTPStatus.GONE,
    "invitation.wrong_recipient": HTTPStatus.FORBIDDEN,
    "session.unauthorized": HTTPStatus.UNAUTHORIZED,
    "session.revoked": HTTPStatus.UNAUTHORIZED,
    "session.expired": HTTPStatus.UNAUTHORIZED,
    "session.not_found": HTTPStatus.NOT_FOUND,
    "membership.denied": HTTPStatus.FORBIDDEN,
    "membership.not_found": HTTPStatus.NOT_FOUND,
    "membership.last_owner": HTTPStatus.CONFLICT,
    "permission.denied": HTTPStatus.FORBIDDEN,
    "resource.not_found": HTTPStatus.NOT_FOUND,
    "import.invalid_source": HTTPStatus.BAD_REQUEST,
    "import.digest_mismatch": HTTPStatus.CONFLICT,
    "request.invalid": HTTPStatus.BAD_REQUEST,
    "request.not_found": HTTPStatus.NOT_FOUND,
    "database.unavailable": HTTPStatus.SERVICE_UNAVAILABLE,
}

EmailSender = Callable[[str, str, str], None]  # (email, code, expires_at) -> None


def _bearer_token(headers: Any) -> str | None:
    raw_headers = headers.get_all("Authorization") or []
    if len(raw_headers) != 1:
        return None
    header = raw_headers[0].strip()
    if not header.startswith("Bearer "):
        return None
    token = header[len("Bearer ") :].strip()
    return token if token and token.isascii() else None


def _parse_uuid(value: str, code: str = "request.invalid") -> UUID:
    try:
        parsed = UUID(value)
        if str(parsed) != value.lower():
            raise ValueError
        return parsed
    except ValueError:
        raise group_auth.GroupAuthError(code, f"Invalid UUID: {value!r}") from None


class _GroupHandler(BaseHTTPRequestHandler):
    server: "GroupAuthServer"
    request_id: str

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _headers(self, status: HTTPStatus, content_type: str, length: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Request-Id", self.request_id)
        self.end_headers()

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, default=json_default, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _send_error(self, code: str, message: str) -> HTTPStatus:
        status = _ERROR_STATUS.get(code, HTTPStatus.INTERNAL_SERVER_ERROR)
        self._send_json(
            status,
            {"error": {"code": code, "message": message, "request_id": self.request_id}},
        )
        return status

    def _read_json(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or not raw_len.isdigit():
            raise group_auth.GroupAuthError("request.invalid", "Content-Length header is required.")
        length = int(raw_len)
        if length > MAX_BODY_BYTES:
            raise group_auth.GroupAuthError("request.invalid", "Request body exceeds maximum allowed size.")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise group_auth.GroupAuthError("request.invalid", f"Invalid JSON body: {exc}") from None
        if not isinstance(doc, dict):
            raise group_auth.GroupAuthError("request.invalid", "Request body must be a JSON object.")
        return doc

    def _log_access(self, route: str, status: HTTPStatus, start: float) -> None:
        entry = {
            "route": route,
            "status": int(status),
            "request_id": self.request_id,
            "duration_ms": round((time.monotonic() - start) * 1000, 3),
        }
        with _ACCESS_LOG_LOCK:
            print(json.dumps(entry, separators=(",", ":")), file=sys.stderr)

    def do_GET(self) -> None:
        self.request_id = str(uuid4())
        start = time.monotonic()
        parsed = urlsplit(self.path)
        parts = parsed.path.strip("/").split("/")
        route = parsed.path
        status = HTTPStatus.OK
        try:
            token = _bearer_token(self.headers)
            if token is None:
                raise group_auth.GroupAuthError("session.unauthorized", "Authorization Bearer session token required.")
            if parts == ["api", "group", "v1", "workspaces"]:
                route = "/api/group/v1/workspaces"
                payload = self.server.call(group_auth.list_accessible_workspaces, session_token=token)
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 5 and parts[:4] == ["api", "group", "v1", "workspaces"]:
                route = "/api/group/v1/workspaces/{workspace_id}"
                ws_id = _parse_uuid(parts[4])
                payload = self.server.call(group_auth.read_workspace_metadata, session_token=token, workspace_id=ws_id)
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "audit":
                route = "/api/group/v1/workspaces/{workspace_id}/audit"
                ws_id = _parse_uuid(parts[4])
                query = parse_qs(parsed.query)
                limit = int(query.get("limit", ["100"])[0])
                payload = self.server.call(
                    group_auth.list_audit_events,
                    actor_session_token=token,
                    workspace_id=ws_id,
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "claims":
                route = "/api/group/v1/workspaces/{workspace_id}/claims"
                ws_id = _parse_uuid(parts[4])
                query = parse_qs(parsed.query)
                limit = int(query.get("limit", ["25"])[0])
                cursor = query.get("cursor", [None])[0]
                payload = self.server.call(
                    group_isolation.list_claims,
                    session_token=token,
                    workspace_id=ws_id,
                    limit=limit,
                    cursor=cursor,
                )
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 7 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "claims":
                route = "/api/group/v1/workspaces/{workspace_id}/claims/{claim_id}"
                ws_id = _parse_uuid(parts[4])
                claim_id = _parse_uuid(parts[6], code="resource.not_found")
                payload = self.server.call(
                    group_isolation.get_claim,
                    session_token=token,
                    workspace_id=ws_id,
                    claim_id=claim_id,
                )
                self._send_json(HTTPStatus.OK, payload)
            elif (
                len(parts) == 8
                and parts[:4] == ["api", "group", "v1", "workspaces"]
                and parts[5] == "claims"
                and parts[7] == "dependencies"
            ):
                route = "/api/group/v1/workspaces/{workspace_id}/claims/{claim_id}/dependencies"
                ws_id = _parse_uuid(parts[4])
                claim_id = _parse_uuid(parts[6], code="resource.not_found")
                items = self.server.call(
                    group_isolation.list_proof_dependencies,
                    session_token=token,
                    workspace_id=ws_id,
                    claim_id=claim_id,
                )
                self._send_json(HTTPStatus.OK, {"items": items})
            elif len(parts) == 7 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "attachments":
                route = "/api/group/v1/workspaces/{workspace_id}/attachments/{attachment_id}"
                ws_id = _parse_uuid(parts[4])
                att_id = _parse_uuid(parts[6], code="resource.not_found")
                payload = self.server.call(
                    group_isolation.get_attachment,
                    session_token=token,
                    workspace_id=ws_id,
                    attachment_id=att_id,
                )
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "work":
                route = "/api/group/v1/workspaces/{workspace_id}/work"
                ws_id = _parse_uuid(parts[4])
                query = parse_qs(parsed.query)
                limit = int(query.get("limit", ["25"])[0])
                items = self.server.call(
                    group_isolation.list_work_items,
                    session_token=token,
                    workspace_id=ws_id,
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, {"items": items})
            elif len(parts) == 7 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "work":
                route = "/api/group/v1/workspaces/{workspace_id}/work/{work_id}"
                ws_id = _parse_uuid(parts[4])
                work_id = _parse_uuid(parts[6], code="resource.not_found")
                payload = self.server.call(
                    group_isolation.get_work_item,
                    session_token=token,
                    workspace_id=ws_id,
                    work_id=work_id,
                )
                self._send_json(HTTPStatus.OK, payload)
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "reviews":
                route = "/api/group/v1/workspaces/{workspace_id}/reviews"
                ws_id = _parse_uuid(parts[4])
                query = parse_qs(parsed.query)
                raw_claim = query.get("claim_id", [None])[0]
                claim_id = _parse_uuid(raw_claim) if raw_claim else None
                items = self.server.call(
                    group_isolation.list_reviews,
                    session_token=token,
                    workspace_id=ws_id,
                    claim_id=claim_id,
                )
                self._send_json(HTTPStatus.OK, {"items": items})
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "workspaces"] and parts[5] == "events":
                route = "/api/group/v1/workspaces/{workspace_id}/events"
                ws_id = _parse_uuid(parts[4])
                query = parse_qs(parsed.query)
                after_seq = int(query.get("after_seq", ["0"])[0])
                limit = int(query.get("limit", ["100"])[0])
                payload = self.server.call(
                    group_isolation.list_workspace_events,
                    session_token=token,
                    workspace_id=ws_id,
                    after_seq=after_seq,
                    limit=limit,
                )
                self._send_json(HTTPStatus.OK, payload)
            else:
                raise group_auth.GroupAuthError("request.not_found", "Group endpoint not found.")
        except group_auth.GroupAuthError as exc:
            status = self._send_error(exc.code, exc.message)
        except DatabaseOperationError:
            status = self._send_error("database.unavailable", "Database unavailable.")
        except ValueError:
            status = self._send_error("request.invalid", "Invalid query parameter.")
        finally:
            self._log_access(route, status, start)

    def _require_token(self) -> str:
        token = _bearer_token(self.headers)
        if token is None:
            raise group_auth.GroupAuthError("session.unauthorized", "Bearer session token required.")
        return token

    def _handle_workspace_post(self, ws_id: UUID, tail: list[str]) -> tuple[str, HTTPStatus]:
        token = self._require_token()
        if tail == ["invitations"]:
            body = self._read_json()
            email = body.get("recipient_email")
            role = body.get("role")
            ttl = int(body.get("ttl_seconds", 86400))
            if not isinstance(email, str) or not isinstance(role, str):
                raise group_auth.GroupAuthError("request.invalid", "recipient_email and role are required.")
            created = self.server.call(
                group_auth.create_invitation,
                actor_session_token=token,
                workspace_id=ws_id,
                recipient_email=email,
                role=role,
                ttl_seconds=ttl,
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/invitations", HTTPStatus.CREATED
        if len(tail) == 3 and tail[0] == "members" and tail[2] == "revoke":
            target_user_id = _parse_uuid(tail[1])
            body = self._read_json()
            revoked = self.server.call(
                group_auth.revoke_membership,
                actor_session_token=token,
                workspace_id=ws_id,
                target_user_id=target_user_id,
                reason=str(body.get("reason", "Membership revoked.")),
            )
            self._send_json(HTTPStatus.OK, revoked)
            return "/api/group/v1/workspaces/{workspace_id}/members/{user_id}/revoke", HTTPStatus.OK
        if tail == ["claims"]:
            body = self._read_json()
            title = body.get("title")
            domain = body.get("domain")
            statement = body.get("statement")
            if not isinstance(title, str) or not isinstance(domain, str) or not isinstance(statement, str):
                raise group_auth.GroupAuthError("request.invalid", "title, domain, and statement are required.")
            created = self.server.call(
                group_isolation.create_claim,
                session_token=token,
                workspace_id=ws_id,
                title=title,
                domain=domain,
                statement=statement,
                audience=str(body.get("audience", "workspace")),
                status=str(body.get("status", "open")),
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/claims", HTTPStatus.CREATED
        if len(tail) == 3 and tail[0] == "claims" and tail[2] == "dependencies":
            claim_id = _parse_uuid(tail[1])
            body = self._read_json()
            dep_key = body.get("dependency_key")
            dep_sha = body.get("dependency_sha256")
            if not isinstance(dep_key, str) or not isinstance(dep_sha, str):
                raise group_auth.GroupAuthError("request.invalid", "dependency_key and dependency_sha256 required.")
            target_claim = _parse_uuid(body["target_claim_id"]) if body.get("target_claim_id") else None
            created = self.server.call(
                group_isolation.add_proof_dependency,
                session_token=token,
                workspace_id=ws_id,
                source_claim_id=claim_id,
                target_claim_id=target_claim,
                dependency_key=dep_key,
                dependency_sha256=dep_sha,
                relation=str(body.get("relation", "basis_premise")),
                audience=str(body.get("audience", "workspace")),
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/claims/{claim_id}/dependencies", HTTPStatus.CREATED
        if tail == ["attachments"]:
            body = self._read_json()
            filename = body.get("filename")
            media_type = body.get("media_type", "application/octet-stream")
            if not isinstance(filename, str) or not isinstance(media_type, str):
                raise group_auth.GroupAuthError("request.invalid", "filename and media_type are required.")
            if isinstance(body.get("content_b64"), str):
                content = base64.b64decode(body["content_b64"].encode("ascii"))
            elif isinstance(body.get("content_text"), str):
                content = body["content_text"].encode("utf-8")
            else:
                raise group_auth.GroupAuthError("request.invalid", "content_b64 or content_text is required.")
            claim_id = _parse_uuid(body["claim_id"]) if body.get("claim_id") else None
            created = self.server.call(
                group_isolation.add_attachment,
                session_token=token,
                workspace_id=ws_id,
                filename=filename,
                media_type=media_type,
                content_bytes=content,
                claim_id=claim_id,
                audience=str(body.get("audience", "workspace")),
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/attachments", HTTPStatus.CREATED
        if tail == ["work"]:
            body = self._read_json()
            title = body.get("title")
            question = body.get("question")
            deliverable = body.get("deliverable")
            if not isinstance(title, str) or not isinstance(question, str) or not isinstance(deliverable, str):
                raise group_auth.GroupAuthError("request.invalid", "title, question, and deliverable are required.")
            claim_id = _parse_uuid(body["claim_id"]) if body.get("claim_id") else None
            created = self.server.call(
                group_isolation.create_work_item,
                session_token=token,
                workspace_id=ws_id,
                title=title,
                question=question,
                deliverable=deliverable,
                claim_id=claim_id,
                audience=str(body.get("audience", "workspace")),
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/work", HTTPStatus.CREATED
        if tail == ["reviews"]:
            body = self._read_json()
            claim_id = _parse_uuid(str(body.get("claim_id", "")))
            work_id = _parse_uuid(body["work_item_id"]) if body.get("work_item_id") else None
            decision = body.get("decision")
            reason = body.get("reason")
            ev_sha = body.get("evidence_sha256")
            if not isinstance(decision, str) or not isinstance(reason, str) or not isinstance(ev_sha, str):
                raise group_auth.GroupAuthError(
                    "request.invalid", "claim_id, decision, reason, and evidence_sha256 are required."
                )
            created = self.server.call(
                group_isolation.record_review,
                session_token=token,
                workspace_id=ws_id,
                claim_id=claim_id,
                work_item_id=work_id,
                decision=decision,
                reason=reason,
                evidence_sha256=ev_sha,
                audience=str(body.get("audience", "workspace")),
            )
            self._send_json(HTTPStatus.CREATED, created)
            return "/api/group/v1/workspaces/{workspace_id}/reviews", HTTPStatus.CREATED
        raise group_auth.GroupAuthError("request.not_found", "Group endpoint not found.")

    def do_POST(self) -> None:
        self.request_id = str(uuid4())
        start = time.monotonic()
        parsed = urlsplit(self.path)
        parts = parsed.path.strip("/").split("/")
        route = parsed.path
        status = HTTPStatus.OK
        try:
            if parts == ["api", "group", "v1", "auth", "email", "request"]:
                route = "/api/group/v1/auth/email/request"
                body = self._read_json()
                email = body.get("email")
                ttl = int(body.get("ttl_seconds", 600))
                if not isinstance(email, str) or "@" not in email:
                    raise group_auth.GroupAuthError("request.invalid", "A valid email address is required.")
                issued = self.server.call(group_auth.request_email_code, email=email, ttl_seconds=ttl)
                if self.server.email_sender is not None:
                    self.server.email_sender(issued["email"], issued["code"], str(issued["expires_at"]))
                # Never return the plaintext code over HTTP!
                safe_reply = {
                    "challenge_id": issued["challenge_id"],
                    "email": issued["email"],
                    "expires_at": issued["expires_at"],
                }
                status = HTTPStatus.ACCEPTED
                self._send_json(status, safe_reply)
            elif parts == ["api", "group", "v1", "auth", "email", "verify"]:
                route = "/api/group/v1/auth/email/verify"
                body = self._read_json()
                email = body.get("email")
                code = body.get("code")
                ws_id = _parse_uuid(body["workspace_id"]) if body.get("workspace_id") else None
                ttl = int(body.get("ttl_seconds", 86400))
                if not isinstance(email, str) or not isinstance(code, str):
                    raise group_auth.GroupAuthError("request.invalid", "Email and sign-in code are required.")
                signed_in = self.server.call(
                    group_auth.verify_email_code_signin,
                    email=email,
                    code=code,
                    workspace_id=ws_id,
                    ttl_seconds=ttl,
                )
                status = HTTPStatus.CREATED
                self._send_json(status, signed_in)
            elif parts == ["api", "group", "v1", "auth", "oidc", "signin"]:
                route = "/api/group/v1/auth/oidc/signin"
                if self.server.oidc_provider is None:
                    raise group_auth.GroupAuthError("oidc.not_configured", "OIDC provider is not configured.")
                body = self._read_json()
                id_token = body.get("id_token")
                ws_id = _parse_uuid(body["workspace_id"]) if body.get("workspace_id") else None
                expected_nonce = body.get("nonce")
                ttl = int(body.get("ttl_seconds", 86400))
                if not isinstance(id_token, str):
                    raise group_auth.GroupAuthError("request.invalid", "OIDC id_token is required.")
                signed_in = self.server.call(
                    group_auth.oidc_signin,
                    id_token=id_token,
                    provider=self.server.oidc_provider,
                    workspace_id=ws_id,
                    expected_nonce=expected_nonce,
                    ttl_seconds=ttl,
                )
                status = HTTPStatus.CREATED
                self._send_json(status, signed_in)
            elif parts == ["api", "group", "v1", "invitations", "accept"]:
                route = "/api/group/v1/invitations/accept"
                body = self._read_json()
                inv_token = body.get("invitation_token")
                if not isinstance(inv_token, str) or not inv_token:
                    raise group_auth.GroupAuthError("request.invalid", "invitation_token is required.")
                if body.get("id_token"):
                    if self.server.oidc_provider is None:
                        raise group_auth.GroupAuthError("oidc.not_configured", "OIDC provider is not configured.")
                    accepted = self.server.call(
                        group_auth.accept_invitation_with_oidc,
                        invitation_token=inv_token,
                        id_token=str(body["id_token"]),
                        provider=self.server.oidc_provider,
                        expected_nonce=body.get("nonce"),
                    )
                else:
                    email = body.get("email")
                    if not isinstance(email, str) or "@" not in email:
                        raise group_auth.GroupAuthError("request.invalid", "Recipient email or OIDC id_token required.")
                    accepted = self.server.call(
                        group_auth.accept_invitation,
                        invitation_token=inv_token,
                        recipient_email=email,
                        display_name=body.get("display_name"),
                    )
                status = HTTPStatus.OK
                self._send_json(status, accepted)
            elif len(parts) == 6 and parts[:4] == ["api", "group", "v1", "sessions"] and parts[5] == "revoke":
                route = "/api/group/v1/sessions/{session_id}/revoke"
                token = self._require_token()
                sess_id = _parse_uuid(parts[4])
                body = self._read_json()
                revoked = self.server.call(
                    group_auth.revoke_session,
                    actor_session_token=token,
                    target_session_id=sess_id,
                    reason=str(body.get("reason", "Session revoked.")),
                )
                self._send_json(HTTPStatus.OK, revoked)
            elif len(parts) >= 6 and parts[:4] == ["api", "group", "v1", "workspaces"]:
                route, status = self._handle_workspace_post(_parse_uuid(parts[4]), parts[5:])
            else:
                raise group_auth.GroupAuthError("request.not_found", "Group endpoint not found.")
        except group_auth.GroupAuthError as exc:
            status = self._send_error(exc.code, exc.message)
        except DatabaseOperationError:
            status = self._send_error("database.unavailable", "Database unavailable.")
        except ValueError:
            status = self._send_error("request.invalid", "Invalid request parameters.")
        finally:
            self._log_access(route, status, start)


class GroupAuthServer:
    """Managed HTTP server for self-hosted group sign-in, invitations, and session revocation."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        oidc_provider: group_auth.OidcProviderConfig | None = None,
        email_sender: EmailSender | None = None,
    ):
        self.oidc_provider = oidc_provider
        self.email_sender = email_sender
        self._httpd = ThreadingHTTPServer((host, port), _GroupHandler)
        self._httpd.daemon_threads = True
        setattr(self._httpd, "oidc_provider", oidc_provider)
        setattr(self._httpd, "email_sender", email_sender)
        setattr(self._httpd, "call", self.call)
        self.host = self._httpd.server_address[0]
        self.port = self._httpd.server_address[1]
        self._thread: threading.Thread | None = None

    def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with Store() as store:
            return fn(store, *args, **kwargs)

    def start(self) -> "GroupAuthServer":
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> "GroupAuthServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.close()
