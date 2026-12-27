# SPDX-License-Identifier: Apache-2.0
"""Offline cryptographic, OIDC, role-matrix, and CLI tests for self-hosted group auth (#450)."""

from __future__ import annotations

import hashlib
import json
import time

import pytest

from research_multiplier.cli import build_parser
from research_multiplier.workflows import group_auth as ga


pytestmark = pytest.mark.offline

# Deterministic synthetic 1024-bit RSA keypair (generated for test-only RS256 verification).
_RSA_P = (
    0xD3B7E8C9A1F4B26357891C3E5A7B9D0F123456789ABCDEF0123456789ABCDEF1 * 2**256
    + 0xA9C8E7F6B5D4C3A291807F6E5D4C3B2A1908F7E6D5C4B3A291807F6E5D4C3B4B
)
_RSA_Q = (
    0xE7A5C3B1908F6E5D4C3B2A1908F7E6D5C4B3A291807F6E5D4C3B2A1908F7E6D7 * 2**256
    + 0xB1C2D3E4F5A69788796A5B4C3D2E1F0F1E2D3C4B5A69788796A5B4C3D2E1F03B
)


def _is_probable_prime(n: int) -> bool:
    if n < 2 or n % 2 == 0:
        return n == 2
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23):
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _next_prime(start: int) -> int:
    cand = start | 1
    while not _is_probable_prime(cand):
        cand += 2
    return cand


def _sign_rs256_token(claims: dict, *, kid: str = "k1") -> tuple[str, tuple[int, int]]:
    p = _next_prime(_RSA_P)
    q = _next_prime(_RSA_Q)
    n = p * q
    e = 65537
    d = pow(e, -1, (p - 1) * (q - 1))
    k = (n.bit_length() + 7) // 8
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    head_b64 = ga._b64url_encode(json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    body_b64 = ga._b64url_encode(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head_b64}.{body_b64}".encode("ascii")
    digest = hashlib.sha256(signing_input).digest()
    t = ga._SHA256_DIGEST_INFO_PREFIX + digest
    em = b"\x00\x01" + (b"\xff" * (k - len(t) - 3)) + b"\x00" + t
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")
    return f"{head_b64}.{body_b64}.{ga._b64url_encode(sig)}", (n, e)


def test_secret_hashing_uses_domain_separation_and_validates_input():
    token = ga.generate_token(32)
    h_sess = ga.hash_secret("session", token)
    h_inv = ga.hash_secret("invitation", token)
    h_code = ga.hash_secret("email_code", token)
    assert len(h_sess) == 64
    assert len({h_sess, h_inv, h_code}) == 3
    assert token not in h_sess

    with pytest.raises(ga.GroupAuthError, match="auth.invalid_secret"):
        ga.hash_secret("session", "")


def test_role_permission_matrix_hierarchy():
    assert set(ga.ROLE_PERMISSIONS["admin"]) < set(ga.ROLE_PERMISSIONS["owner"])
    assert "workspace:invite:owner" in ga.ROLE_PERMISSIONS["owner"]
    assert "workspace:invite:owner" not in ga.ROLE_PERMISSIONS["admin"]
    assert "workspace:invite" in ga.ROLE_PERMISSIONS["admin"]
    assert "workspace:invite" not in ga.ROLE_PERMISSIONS["member"]
    assert "workspace:invite" not in ga.ROLE_PERMISSIONS["viewer"]
    assert "workspace:metadata:read" in ga.ROLE_PERMISSIONS["viewer"]


def test_oidc_hs256_and_rs256_verification_and_claim_enforcement():
    now = time.time()
    secret = b"test-oidc-hs256-signing-secret-32b"
    provider = ga.OidcProviderConfig(
        issuer="https://idp.example.test",
        audience="trellin-group-pilot",
        hs256_secret=secret,
    )
    base_claims = {
        "iss": "https://idp.example.test",
        "aud": "trellin-group-pilot",
        "sub": "oidc-sub-alice-001",
        "email": "Alice@Group.Test",
        "email_verified": True,
        "name": "Alice Researcher",
        "nonce": "nonce-123",
        "iat": int(now - 10),
        "exp": int(now + 600),
    }
    valid_token = ga.create_hs256_id_token(base_claims, secret)
    verified = ga.verify_oidc_id_token(valid_token, provider, expected_nonce="nonce-123", now=now)
    assert verified == {
        "issuer": "https://idp.example.test",
        "subject": "oidc-sub-alice-001",
        "email": "alice@group.test",
        "display_name": "Alice Researcher",
    }

    # Tampered signature rejected.
    parts = valid_token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    with pytest.raises(ga.GroupAuthError, match="oidc.invalid_signature"):
        ga.verify_oidc_id_token(tampered, provider, expected_nonce="nonce-123", now=now)

    # Expired token rejected.
    expired = ga.create_hs256_id_token({**base_claims, "exp": int(now - 120)}, secret)
    with pytest.raises(ga.GroupAuthError, match="oidc.token_expired"):
        ga.verify_oidc_id_token(expired, provider, now=now)

    # Wrong issuer, audience, nonce, unverified email rejected.
    with pytest.raises(ga.GroupAuthError, match="oidc.invalid_issuer"):
        ga.verify_oidc_id_token(
            ga.create_hs256_id_token({**base_claims, "iss": "https://evil.test"}, secret), provider, now=now
        )
    with pytest.raises(ga.GroupAuthError, match="oidc.invalid_audience"):
        ga.verify_oidc_id_token(
            ga.create_hs256_id_token({**base_claims, "aud": "other-app"}, secret), provider, now=now
        )
    with pytest.raises(ga.GroupAuthError, match="oidc.invalid_nonce"):
        ga.verify_oidc_id_token(valid_token, provider, expected_nonce="wrong-nonce", now=now)
    with pytest.raises(ga.GroupAuthError, match="oidc.email_unverified"):
        ga.verify_oidc_id_token(
            ga.create_hs256_id_token({**base_claims, "email_verified": False}, secret), provider, now=now
        )

    # Real RS256 signature verification!
    rs_token, pub = _sign_rs256_token(base_claims, kid="rsa-key-1")
    rs_provider = ga.OidcProviderConfig(
        issuer="https://idp.example.test",
        audience="trellin-group-pilot",
        rsa_public_keys={"rsa-key-1": pub},
    )
    rs_verified = ga.verify_oidc_id_token(rs_token, rs_provider, expected_nonce="nonce-123", now=now)
    assert rs_verified["subject"] == "oidc-sub-alice-001"
    rs_parts = rs_token.split(".")
    with pytest.raises(ga.GroupAuthError, match="oidc.invalid_signature"):
        ga.verify_oidc_id_token(f"{rs_parts[0]}.{rs_parts[1]}.{'B' * len(rs_parts[2])}", rs_provider, now=now)


def test_group_cli_parser_registers_subcommands():
    parser = build_parser()
    args = parser.parse_args(
        [
            "group",
            "bootstrap",
            "--owner-email",
            "owner@example.test",
            "--owner-name",
            "Owner",
            "--org-slug",
            "lab-a",
            "--org-name",
            "Lab A",
            "--workspace-slug",
            "ws-1",
            "--workspace-title",
            "Workspace 1",
        ]
    )
    assert args.command == "group"
    assert args.group_action == "bootstrap"
