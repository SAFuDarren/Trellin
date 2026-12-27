# SPDX-License-Identifier: Apache-2.0
"""Self-hosted group pilot: accounts, email-code & OIDC sign-in, invitations, and sessions (#450).

Implements P3.2 (B4, D6) while keeping the existing single-user local principal
(rm.local_users) and original workspace binding completely intact.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from uuid import UUID


ROLES = ("owner", "admin", "member", "viewer")

ROLE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "owner": (
        "workspace:metadata:read",
        "workspace:members:read",
        "workspace:invite",
        "workspace:invite:owner",
        "workspace:membership:revoke",
        "workspace:session:revoke_any",
        "workspace:session:revoke_self",
        "workspace:audit:read",
    ),
    "admin": (
        "workspace:metadata:read",
        "workspace:members:read",
        "workspace:invite",
        "workspace:membership:revoke",
        "workspace:session:revoke_any",
        "workspace:session:revoke_self",
        "workspace:audit:read",
    ),
    "member": ("workspace:metadata:read", "workspace:session:revoke_self"),
    "viewer": ("workspace:metadata:read", "workspace:session:revoke_self"),
}

# PKCS#1 v1.5 ASN.1 DigestInfo prefix for SHA-256 (RFC 8017 Section 9.2).
_SHA256_DIGEST_INFO_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


class GroupAuthError(ValueError):
    """Structured error code for self-hosted group auth, invitations, and sessions."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class OidcProviderConfig:
    """Trusted OIDC issuer configuration for verifying signed ID tokens without external JWT deps."""

    issuer: str
    audience: str
    hs256_secret: bytes | None = None
    rsa_public_keys: dict[str, tuple[int, int]] | None = None  # kid -> (n, e)
    clock_skew_seconds: int = 60


def hash_secret(purpose: str, raw_secret: str) -> str:
    """Domain-separated SHA-256 digest so raw codes, invite tokens, and session tokens never hit disk/DB."""
    if not isinstance(raw_secret, str) or not raw_secret or not raw_secret.isascii():
        raise GroupAuthError("auth.invalid_secret", "Secret token must be a non-empty ASCII string.")
    payload = f"rm-group-v1:{purpose}:{raw_secret}".encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def generate_email_code() -> str:
    """Generate a high-entropy single-use sign-in code (formatted as XXXX-XXXX-XXXX)."""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    chars = "".join(secrets.choice(alphabet) for _ in range(12))
    return f"{chars[:4]}-{chars[4:8]}-{chars[8:]}"


def _b64url_decode(segment: str) -> bytes:
    if not isinstance(segment, str) or not segment.isascii():
        raise GroupAuthError("oidc.invalid_token", "OIDC token segment is not valid base64url.")
    padded = segment + "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise GroupAuthError("oidc.invalid_token", f"Malformed base64url encoding: {exc}") from None


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def create_hs256_id_token(claims: dict[str, Any], secret: bytes, *, kid: str | None = None) -> str:
    """Helper to sign an HS256 OIDC ID token (for tests and local OIDC provider integrations)."""
    header: dict[str, Any] = {"alg": "HS256", "typ": "JWT"}
    if kid is not None:
        header["kid"] = kid
    head_b64 = _b64url_encode(json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    body_b64 = _b64url_encode(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head_b64}.{body_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{head_b64}.{body_b64}.{_b64url_encode(sig)}"


def _verify_rs256_signature(signing_input: bytes, signature: bytes, n: int, e: int) -> bool:
    k = (n.bit_length() + 7) // 8
    if len(signature) != k or k < 64:
        return False
    sig_int = int.from_bytes(signature, "big")
    if not (0 <= sig_int < n):
        return False
    em = pow(sig_int, e, n).to_bytes(k, "big")
    digest = hashlib.sha256(signing_input).digest()
    t = _SHA256_DIGEST_INFO_PREFIX + digest
    ps_len = k - len(t) - 3
    if ps_len < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + t
    return secrets.compare_digest(em, expected)


def verify_oidc_id_token(
    id_token: str,
    provider: OidcProviderConfig,
    *,
    expected_nonce: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Cryptographically verify an OIDC ID token (HS256 or RS256) and return validated identity claims."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        raise GroupAuthError("oidc.invalid_token", "OIDC ID token must be a compact 3-part JWT.")
    head_seg, body_seg, sig_seg = id_token.split(".")
    try:
        header = json.loads(_b64url_decode(head_seg).decode("utf-8"))
        claims = json.loads(_b64url_decode(body_seg).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GroupAuthError("oidc.invalid_token", f"Invalid OIDC JSON payload: {exc}") from None
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise GroupAuthError("oidc.invalid_token", "OIDC header and claims must be JSON objects.")

    signing_input = f"{head_seg}.{body_seg}".encode("ascii")
    signature = _b64url_decode(sig_seg)
    alg = header.get("alg")

    if alg == "HS256":
        if provider.hs256_secret is None:
            raise GroupAuthError("oidc.unsupported_alg", "OIDC provider does not accept HS256 tokens.")
        expected_sig = hmac.new(provider.hs256_secret, signing_input, hashlib.sha256).digest()
        if not secrets.compare_digest(signature, expected_sig):
            raise GroupAuthError("oidc.invalid_signature", "OIDC ID token signature verification failed.")
    elif alg == "RS256":
        keys = provider.rsa_public_keys or {}
        kid = header.get("kid")
        if not isinstance(kid, str) or kid not in keys:
            raise GroupAuthError("oidc.unknown_key", "OIDC signing key ID is unknown.")
        n, e = keys[kid]
        if not _verify_rs256_signature(signing_input, signature, n, e):
            raise GroupAuthError("oidc.invalid_signature", "OIDC RS256 signature verification failed.")
    else:
        raise GroupAuthError("oidc.unsupported_alg", f"Unsupported OIDC signing algorithm: {alg!r}.")

    # Standard OIDC claim validation.
    if claims.get("iss") != provider.issuer:
        raise GroupAuthError("oidc.invalid_issuer", "OIDC token issuer does not match configured provider.")
    aud = claims.get("aud")
    aud_ok = (aud == provider.audience) or (isinstance(aud, list) and provider.audience in aud)
    if not aud_ok:
        raise GroupAuthError("oidc.invalid_audience", "OIDC token audience does not match this server.")

    current = time.time() if now is None else now
    skew = max(0, int(provider.clock_skew_seconds))
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or current > exp + skew:
        raise GroupAuthError("oidc.token_expired", "OIDC ID token has expired.")
    iat = claims.get("iat")
    if iat is not None and (not isinstance(iat, (int, float)) or isinstance(iat, bool) or iat > current + skew):
        raise GroupAuthError("oidc.invalid_claims", "OIDC token issued-at timestamp is invalid.")

    if expected_nonce is not None and claims.get("nonce") != expected_nonce:
        raise GroupAuthError("oidc.invalid_nonce", "OIDC nonce mismatch.")

    subject = claims.get("sub")
    email = claims.get("email")
    email_verified = claims.get("email_verified")
    if not isinstance(subject, str) or not subject.strip():
        raise GroupAuthError("oidc.invalid_claims", "OIDC token is missing subject (sub).")
    if not isinstance(email, str) or "@" not in email:
        raise GroupAuthError("oidc.invalid_claims", "OIDC token is missing a valid email claim.")
    if email_verified is not True:
        raise GroupAuthError("oidc.email_unverified", "OIDC email claim must be verified (email_verified=true).")

    display_name = claims.get("name") or email.split("@", 1)[0]
    return {
        "issuer": provider.issuer,
        "subject": subject.strip(),
        "email": email.strip().lower(),
        "display_name": str(display_name).strip()[:160],
    }


def _check_result(result: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(result, dict):
        raise GroupAuthError("group_auth.invalid_response", "Unexpected database response.")
    if result.get("ok") is False:
        raise GroupAuthError(
            str(result.get("error_code", "group_auth.failed")),
            str(result.get("message", "Group auth operation failed.")),
        )
    return result


def installed(store: Any, *, role: str = "human") -> bool:
    rows = store.query(role, "SELECT to_regclass('rm.group_users') IS NOT NULL AS ok")
    return bool(rows and rows[0]["ok"])


def bootstrap_workspace(
    store: Any,
    *,
    owner_email: str,
    owner_display_name: str,
    org_slug: str,
    org_name: str,
    workspace_slug: str,
    workspace_title: str,
    description: str = "",
) -> dict[str, Any]:
    """Create a group workspace with its initial owner identity and audit events."""
    [row] = store.query(
        "human",
        "SELECT rm.group_bootstrap_workspace(%s, %s, %s, %s, %s, %s, %s) AS result",
        owner_email,
        owner_display_name,
        org_slug,
        org_name,
        workspace_slug,
        workspace_title,
        description,
    )
    return row["result"]


def request_email_code(
    store: Any,
    *,
    email: str,
    ttl_seconds: int = 600,
) -> dict[str, Any]:
    """Issue a single-use expiring email sign-in code; stores ONLY the SHA-256 hash in PostgreSQL."""
    raw_code = generate_email_code()
    code_hash = hash_secret("email_code", raw_code)
    [row] = store.query(
        "human",
        "SELECT rm.group_issue_email_code(%s, %s, %s) AS result",
        email,
        code_hash,
        ttl_seconds,
    )
    return {**row["result"], "code": raw_code}


def verify_email_code_signin(
    store: Any,
    *,
    email: str,
    code: str,
    workspace_id: str | UUID | None = None,
    ttl_seconds: int = 86400,
) -> dict[str, Any]:
    """Verify email code, enforce active workspace membership, and return one-time Bearer session token."""
    code_hash = hash_secret("email_code", code.strip().upper())
    raw_session_token = generate_token(32)
    session_hash = hash_secret("session", raw_session_token)
    ws_uuid = UUID(str(workspace_id)) if workspace_id is not None else None
    [row] = store.query(
        "human",
        "SELECT rm.group_verify_email_code_and_create_session(%s, %s, %s, %s, %s) AS result",
        email,
        code_hash,
        session_hash,
        ws_uuid,
        ttl_seconds,
    )
    checked = _check_result(row["result"])
    return {**checked, "session_token": raw_session_token}


def oidc_signin(
    store: Any,
    *,
    id_token: str,
    provider: OidcProviderConfig,
    workspace_id: str | UUID | None = None,
    expected_nonce: str | None = None,
    ttl_seconds: int = 86400,
    now: float | None = None,
) -> dict[str, Any]:
    """Verify signed OIDC ID token, enforce active membership, and create a revocable session."""
    identity = verify_oidc_id_token(id_token, provider, expected_nonce=expected_nonce, now=now)
    raw_session_token = generate_token(32)
    session_hash = hash_secret("session", raw_session_token)
    ws_uuid = UUID(str(workspace_id)) if workspace_id is not None else None
    [row] = store.query(
        "human",
        "SELECT rm.group_oidc_signin_and_create_session(%s, %s, %s, %s, %s, %s, %s) AS result",
        identity["issuer"],
        identity["subject"],
        identity["email"],
        identity["display_name"],
        session_hash,
        ws_uuid,
        ttl_seconds,
    )
    checked = _check_result(row["result"])
    return {**checked, "session_token": raw_session_token}


def create_invitation(
    store: Any,
    *,
    actor_session_token: str,
    workspace_id: str | UUID,
    recipient_email: str,
    role: str,
    ttl_seconds: int = 86400,
) -> dict[str, Any]:
    """Issue a single-use expiring workspace invitation (owner/admin only); returns plaintext token once."""
    if role not in ROLES:
        raise GroupAuthError("invitation.invalid_role", f"Role must be one of {ROLES}.")
    actor_hash = hash_secret("session", actor_session_token)
    raw_invite_token = generate_token(32)
    invite_hash = hash_secret("invitation", raw_invite_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_create_invitation(%s, %s, %s, %s, %s, %s) AS result",
        actor_hash,
        UUID(str(workspace_id)),
        recipient_email,
        role,
        invite_hash,
        ttl_seconds,
    )
    checked = _check_result(row["result"])
    return {**checked, "invitation_token": raw_invite_token}


def accept_invitation(
    store: Any,
    *,
    invitation_token: str,
    recipient_email: str,
    display_name: str | None = None,
    oidc_issuer: str | None = None,
    oidc_subject: str | None = None,
) -> dict[str, Any]:
    """Atomically accept a single-use invitation (enforces expiry, recipient match, and single-use concurrency)."""
    invite_hash = hash_secret("invitation", invitation_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_accept_invitation(%s, %s, %s, %s, %s) AS result",
        invite_hash,
        recipient_email,
        display_name,
        oidc_issuer,
        oidc_subject,
    )
    return _check_result(row["result"])


def accept_invitation_with_oidc(
    store: Any,
    *,
    invitation_token: str,
    id_token: str,
    provider: OidcProviderConfig,
    expected_nonce: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Verify an OIDC ID token and atomically accept an invitation bound to that verified email."""
    identity = verify_oidc_id_token(id_token, provider, expected_nonce=expected_nonce, now=now)
    return accept_invitation(
        store,
        invitation_token=invitation_token,
        recipient_email=identity["email"],
        display_name=identity["display_name"],
        oidc_issuer=identity["issuer"],
        oidc_subject=identity["subject"],
    )


def revoke_session(
    store: Any,
    *,
    actor_session_token: str,
    target_session_id: str | UUID,
    reason: str = "Session revoked.",
) -> dict[str, Any]:
    """Revoke a session (self or workspace owner/admin); earlier tokens immediately lose access."""
    actor_hash = hash_secret("session", actor_session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_revoke_session(%s, %s, %s) AS result",
        actor_hash,
        UUID(str(target_session_id)),
        reason,
    )
    return _check_result(row["result"])


def revoke_membership(
    store: Any,
    *,
    actor_session_token: str,
    workspace_id: str | UUID,
    target_user_id: str | UUID,
    reason: str = "Membership revoked.",
) -> dict[str, Any]:
    """Revoke workspace membership and terminate affected active sessions."""
    actor_hash = hash_secret("session", actor_session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_revoke_membership(%s, %s, %s, %s) AS result",
        actor_hash,
        UUID(str(workspace_id)),
        UUID(str(target_user_id)),
        reason,
    )
    return _check_result(row["result"])


def list_accessible_workspaces(store: Any, *, session_token: str) -> dict[str, Any]:
    """Return authorized workspace metadata visible to an active group session."""
    session_hash = hash_secret("session", session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_list_accessible_workspaces(%s) AS result",
        session_hash,
    )
    return _check_result(row["result"])


def read_workspace_metadata(
    store: Any,
    *,
    session_token: str,
    workspace_id: str | UUID,
) -> dict[str, Any]:
    """Read authorized workspace metadata for one workspace (enforces active session & membership)."""
    session_hash = hash_secret("session", session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_read_workspace_metadata(%s, %s) AS result",
        session_hash,
        UUID(str(workspace_id)),
    )
    return _check_result(row["result"])


def list_audit_events(
    store: Any,
    *,
    actor_session_token: str,
    workspace_id: str | UUID,
    limit: int = 100,
) -> dict[str, Any]:
    """Read immutable group auth audit events (owner/admin only)."""
    actor_hash = hash_secret("session", actor_session_token)
    [row] = store.query(
        "human",
        "SELECT rm.group_list_audit_events(%s, %s, %s) AS result",
        actor_hash,
        UUID(str(workspace_id)),
        limit,
    )
    return _check_result(row["result"])
