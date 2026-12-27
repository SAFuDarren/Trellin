# Self-Hosted Group Accounts, Invitations, and Sessions

Implements the account, sign-in, invitation, and revocable session slice of architecture P3.2 (B4, D6; #450) while preserving the single-user local principal (`rm.local_users`) and original workspace binding (`rm.database_identity`).

## Identity & Role Permission Matrix

Every user has a stable UUID in `rm.group_users` (optionally linked to verified `(issuer, subject)` records in `rm.group_oidc_identities`). Group memberships in `rm.group_memberships` assign one of four roles per workspace:

| Role | Read Workspace Metadata | Read Member List | Invite `admin`/`member`/`viewer` | Invite `owner` | Revoke Memberships & Sessions | Read Audit Log |
| --- | :---: | :---: | :---: | :---: | :---: | :---: |
| `owner` | Yes | Yes | Yes | Yes | Yes (cannot revoke last owner) | Yes |
| `admin` | Yes | Yes | Yes | No | Yes (non-owners only) | Yes |
| `member` | Yes | No | No | No | Own sessions only | No |
| `viewer` | Yes | No | No | No | Own sessions only | No |

Research records remain gated on the subsequent workspace row-level security isolation slice (#451); this slice exposes authorized workspace metadata only.

## Sign-In Paths & Secret Protection

- **Email code** (`POST /api/group/v1/auth/email/request` -> `POST /api/group/v1/auth/email/verify`): generates high-entropy single-use expiring codes, delivers them via the configured sender callback (never echoed in HTTP responses), and stores only domain-separated SHA-256 digests (`rm-group-v1:email_code:...`) in `rm.group_email_challenges`.
- **OIDC** (`POST /api/group/v1/auth/oidc/signin`): cryptographically verifies signed ID tokens (`RS256` or `HS256`) plus `iss`, `aud`, `exp`, `iat`, optional `nonce`, `sub`, and `email_verified=true` before resolving/binding `(issuer, subject)` and creating a session.
- **Sessions**: Bearer tokens are returned once at creation and stored solely as SHA-256 hashes (`rm.group_sessions.token_sha256`). Active workspace membership is checked both when creating and on every use of a session. Revoking a session or membership immediately denies subsequent reads with HTTP `401`/`403`.

## Single-Use Expiring Invitations

- Invitations (`rm.group_invitations`) pin target `workspace_id`, `recipient_email`, target `role`, expiry timestamp, and hashed token (`token_sha256`).
- `rm.group_accept_invitation` locks the invitation row `FOR UPDATE`, rejecting expired, consumed, revoked, wrong-recipient, and losing concurrent acceptance attempts while persisting immutable audit rows in `rm.group_auth_audit_events`.

## Audit Trail & Local Project Compatibility

- `rm.group_auth_audit_events` is append-only (`rm.reject_mutation()`) and records `user.created`, `workspace.created`, `auth.email_code_issued`, `auth.signin_succeeded`, `auth.signin_failed`, `invitation.created`, `invitation.accepted`, `invitation.rejected`, `membership.granted`, `membership.revoked`, `session.created`, `session.revoked`, and `session.denied` without ever storing raw tokens or codes.
- Existing local single-user projects keep using `rm.local_users` and `rm.database_identity` unchanged.
