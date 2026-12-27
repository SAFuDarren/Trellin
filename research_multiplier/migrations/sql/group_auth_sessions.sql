-- SPDX-License-Identifier: Apache-2.0
-- Self-hosted group pilot: accounts, email-code & OIDC sign-in, workspace memberships/roles,
-- single-use expiring invitations, revocable sessions, hashed secret storage, and audit events (#450).
-- Keeps rm.local_users and rm.database_identity intact so existing single-user local projects keep working.

CREATE TABLE rm.group_users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL UNIQUE
        CHECK (email = lower(btrim(email)) AND length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1),
    display_name text NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 160),
    disabled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE rm.group_oidc_identities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES rm.group_users(id),
    issuer text NOT NULL CHECK (length(btrim(issuer)) BETWEEN 1 AND 512),
    subject text NOT NULL CHECK (length(btrim(subject)) BETWEEN 1 AND 256),
    email text NOT NULL
        CHECK (email = lower(btrim(email)) AND length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (issuer, subject)
);
CREATE INDEX group_oidc_identities_by_user ON rm.group_oidc_identities (user_id);

CREATE TABLE rm.group_organizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9_-]{1,62}$'),
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 160),
    created_by uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE rm.group_workspaces (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL REFERENCES rm.group_organizations(id),
    slug text NOT NULL CHECK (slug ~ '^[a-z0-9][a-z0-9_-]{1,62}$'),
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    description text NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    visibility text NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'group')),
    created_by uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (org_id, slug)
);
CREATE INDEX group_workspaces_by_org ON rm.group_workspaces (org_id, created_at, id);

CREATE TABLE rm.group_memberships (
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    user_id uuid NOT NULL REFERENCES rm.group_users(id),
    role text NOT NULL CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    granted_by uuid REFERENCES rm.group_users(id),
    granted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz,
    revoked_by uuid REFERENCES rm.group_users(id),
    revocation_reason text CHECK (revocation_reason IS NULL OR length(btrim(revocation_reason)) BETWEEN 1 AND 1000),
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX group_memberships_by_user ON rm.group_memberships (user_id, workspace_id) WHERE revoked_at IS NULL;

CREATE TABLE rm.group_invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    recipient_email text NOT NULL
        CHECK (recipient_email = lower(btrim(recipient_email)) AND length(recipient_email) BETWEEN 3 AND 320
               AND position('@' in recipient_email) > 1),
    role text NOT NULL CHECK (role IN ('owner', 'admin', 'member', 'viewer')),
    token_sha256 rm.sha256_hex NOT NULL UNIQUE,
    invited_by uuid NOT NULL REFERENCES rm.group_users(id),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    consumed_at timestamptz,
    consumed_by uuid REFERENCES rm.group_users(id),
    revoked_at timestamptz,
    revoked_by uuid REFERENCES rm.group_users(id),
    CHECK (consumed_at IS NULL OR consumed_by IS NOT NULL),
    CHECK (NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL))
);
CREATE INDEX group_invitations_by_workspace ON rm.group_invitations (workspace_id, created_at DESC, id);

CREATE TABLE rm.group_email_challenges (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email text NOT NULL
        CHECK (email = lower(btrim(email)) AND length(email) BETWEEN 3 AND 320 AND position('@' in email) > 1),
    code_sha256 rm.sha256_hex NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts integer NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 20),
    consumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX group_email_challenges_by_email ON rm.group_email_challenges (email, created_at DESC, id);

CREATE TABLE rm.group_sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES rm.group_users(id),
    workspace_id uuid REFERENCES rm.group_workspaces(id),
    token_sha256 rm.sha256_hex NOT NULL UNIQUE,
    auth_method text NOT NULL CHECK (auth_method IN ('email_code', 'oidc')),
    oidc_issuer text,
    oidc_subject text,
    scopes text[] NOT NULL DEFAULT ARRAY['workspace:metadata:read'],
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    last_seen_at timestamptz,
    revoked_at timestamptz,
    revoked_by uuid REFERENCES rm.group_users(id),
    revocation_reason text CHECK (revocation_reason IS NULL OR length(btrim(revocation_reason)) BETWEEN 1 AND 1000)
);
CREATE INDEX group_sessions_by_user ON rm.group_sessions (user_id, created_at DESC, id);

CREATE TABLE rm.group_auth_audit_events (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    event_type text NOT NULL CHECK (event_type IN (
        'user.created', 'workspace.created',
        'auth.email_code_issued', 'auth.signin_succeeded', 'auth.signin_failed',
        'invitation.created', 'invitation.accepted', 'invitation.rejected', 'invitation.revoked',
        'membership.granted', 'membership.role_changed', 'membership.revoked',
        'session.created', 'session.revoked', 'session.denied'
    )),
    actor_user_id uuid REFERENCES rm.group_users(id),
    target_user_id uuid REFERENCES rm.group_users(id),
    workspace_id uuid REFERENCES rm.group_workspaces(id),
    session_id uuid REFERENCES rm.group_sessions(id),
    invitation_id uuid REFERENCES rm.group_invitations(id),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(detail) = 'object'),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX group_auth_audit_by_workspace ON rm.group_auth_audit_events (workspace_id, seq DESC);
CREATE TRIGGER group_auth_audit_append_only BEFORE UPDATE OR DELETE ON rm.group_auth_audit_events
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

REVOKE ALL ON
    rm.group_users, rm.group_oidc_identities, rm.group_organizations, rm.group_workspaces,
    rm.group_memberships, rm.group_invitations, rm.group_email_challenges,
    rm.group_sessions, rm.group_auth_audit_events
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE FUNCTION rm.append_group_audit(
    p_event_type text,
    p_actor_user_id uuid DEFAULT NULL,
    p_target_user_id uuid DEFAULT NULL,
    p_workspace_id uuid DEFAULT NULL,
    p_session_id uuid DEFAULT NULL,
    p_invitation_id uuid DEFAULT NULL,
    p_detail jsonb DEFAULT '{}'::jsonb
) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE new_id uuid;
BEGIN
    INSERT INTO group_auth_audit_events (
        event_type, actor_user_id, target_user_id, workspace_id, session_id, invitation_id, detail
    ) VALUES (
        p_event_type, p_actor_user_id, p_target_user_id, p_workspace_id, p_session_id, p_invitation_id,
        coalesce(p_detail, '{}'::jsonb)
    ) RETURNING event_id INTO new_id;
    RETURN new_id;
END $$;

CREATE FUNCTION rm.group_resolve_or_create_user(
    p_email text,
    p_display_name text DEFAULT NULL
) RETURNS rm.group_users
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE norm_email text := lower(btrim(coalesce(p_email, '')));
DECLARE clean_name text;
DECLARE u_row group_users;
BEGIN
    IF length(norm_email) NOT BETWEEN 3 AND 320 OR position('@' in norm_email) <= 1 THEN
        RAISE EXCEPTION 'Invalid email address' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO u_row FROM group_users WHERE email = norm_email FOR UPDATE;
    IF FOUND THEN
        RETURN u_row;
    END IF;
    clean_name := btrim(coalesce(nullif(p_display_name, ''), split_part(norm_email, '@', 1)));
    INSERT INTO group_users (email, display_name)
    VALUES (norm_email, left(clean_name, 160))
    ON CONFLICT (email) DO NOTHING
    RETURNING * INTO u_row;
    IF FOUND THEN
        PERFORM append_group_audit('user.created', u_row.id, u_row.id, NULL, NULL, NULL,
            jsonb_build_object('email', u_row.email));
        RETURN u_row;
    END IF;
    SELECT * INTO STRICT u_row FROM group_users WHERE email = norm_email FOR UPDATE;
    RETURN u_row;
END $$;

CREATE FUNCTION rm.group_role_permissions(p_role text) RETURNS text[]
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT CASE p_role
        WHEN 'owner' THEN ARRAY[
            'workspace:metadata:read', 'workspace:members:read', 'workspace:invite',
            'workspace:invite:owner', 'workspace:membership:revoke',
            'workspace:session:revoke_any', 'workspace:session:revoke_self', 'workspace:audit:read'
        ]
        WHEN 'admin' THEN ARRAY[
            'workspace:metadata:read', 'workspace:members:read', 'workspace:invite',
            'workspace:membership:revoke', 'workspace:session:revoke_any',
            'workspace:session:revoke_self', 'workspace:audit:read'
        ]
        WHEN 'member' THEN ARRAY['workspace:metadata:read', 'workspace:session:revoke_self']
        WHEN 'viewer' THEN ARRAY['workspace:metadata:read', 'workspace:session:revoke_self']
        ELSE ARRAY[]::text[]
    END
$$;

CREATE FUNCTION rm.group_bootstrap_workspace(
    p_owner_email text,
    p_owner_display_name text,
    p_org_slug text,
    p_org_name text,
    p_workspace_slug text,
    p_workspace_title text,
    p_description text DEFAULT ''
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE owner_row group_users;
DECLARE org_row group_organizations;
DECLARE ws_row group_workspaces;
DECLARE mem_row group_memberships;
BEGIN
    owner_row := group_resolve_or_create_user(p_owner_email, p_owner_display_name);

    SELECT * INTO org_row FROM group_organizations WHERE slug = lower(btrim(p_org_slug)) FOR UPDATE;
    IF NOT FOUND THEN
        INSERT INTO group_organizations (slug, name, created_by)
        VALUES (lower(btrim(p_org_slug)), btrim(p_org_name), owner_row.id)
        RETURNING * INTO org_row;
    END IF;

    INSERT INTO group_workspaces (org_id, slug, title, description, created_by)
    VALUES (org_row.id, lower(btrim(p_workspace_slug)), btrim(p_workspace_title),
            coalesce(p_description, ''), owner_row.id)
    RETURNING * INTO ws_row;

    INSERT INTO group_memberships (workspace_id, user_id, role, granted_by)
    VALUES (ws_row.id, owner_row.id, 'owner', owner_row.id)
    RETURNING * INTO mem_row;

    PERFORM append_group_audit('workspace.created', owner_row.id, owner_row.id, ws_row.id, NULL, NULL,
        jsonb_build_object('org_slug', org_row.slug, 'workspace_slug', ws_row.slug, 'title', ws_row.title));
    PERFORM append_group_audit('membership.granted', owner_row.id, owner_row.id, ws_row.id, NULL, NULL,
        jsonb_build_object('role', 'owner', 'source', 'bootstrap'));

    RETURN jsonb_build_object(
        'user', jsonb_build_object('id', owner_row.id, 'email', owner_row.email, 'display_name', owner_row.display_name),
        'organization', to_jsonb(org_row),
        'workspace', to_jsonb(ws_row),
        'membership', to_jsonb(mem_row)
    );
END $$;

CREATE FUNCTION rm.group_issue_email_code(
    p_email text,
    p_code_sha256 text,
    p_ttl_seconds integer DEFAULT 600
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE norm_email text := lower(btrim(coalesce(p_email, '')));
DECLARE ch_row group_email_challenges;
BEGIN
    IF length(norm_email) NOT BETWEEN 3 AND 320 OR position('@' in norm_email) <= 1 THEN
        RAISE EXCEPTION 'Invalid email address' USING ERRCODE = '22023';
    END IF;
    IF p_ttl_seconds IS NULL OR p_ttl_seconds NOT BETWEEN 1 AND 3600 THEN
        RAISE EXCEPTION 'Email code TTL must be between 1 and 3600 seconds' USING ERRCODE = '22023';
    END IF;

    INSERT INTO group_email_challenges (email, code_sha256, expires_at)
    VALUES (norm_email, p_code_sha256, clock_timestamp() + make_interval(secs => p_ttl_seconds))
    RETURNING * INTO ch_row;

    PERFORM append_group_audit('auth.email_code_issued', NULL, NULL, NULL, NULL, NULL,
        jsonb_build_object('challenge_id', ch_row.id, 'email', norm_email, 'expires_at', ch_row.expires_at));

    RETURN jsonb_build_object(
        'challenge_id', ch_row.id,
        'email', ch_row.email,
        'expires_at', ch_row.expires_at
    );
END $$;

CREATE FUNCTION rm.group_verify_email_code_and_create_session(
    p_email text,
    p_code_sha256 text,
    p_session_token_sha256 text,
    p_workspace_id uuid DEFAULT NULL,
    p_ttl_seconds integer DEFAULT 86400
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE norm_email text := lower(btrim(coalesce(p_email, '')));
DECLARE ch_row group_email_challenges;
DECLARE u_row group_users;
DECLARE mem_row group_memberships;
DECLARE sess_row group_sessions;
BEGIN
    IF p_ttl_seconds IS NULL OR p_ttl_seconds NOT BETWEEN 1 AND 604800 THEN
        RAISE EXCEPTION 'Session TTL must be between 1 and 604800 seconds' USING ERRCODE = '22023';
    END IF;

    SELECT * INTO ch_row FROM group_email_challenges
    WHERE email = norm_email AND code_sha256 = p_code_sha256
    FOR UPDATE;

    IF NOT FOUND THEN
        -- Increment attempts on the latest unconsumed challenge for this email to bound brute force.
        UPDATE group_email_challenges
        SET attempts = attempts + 1
        WHERE id = (
            SELECT id FROM group_email_challenges
            WHERE email = norm_email AND consumed_at IS NULL
            ORDER BY created_at DESC, id DESC LIMIT 1
        );
        PERFORM append_group_audit('auth.signin_failed', NULL, NULL, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'email_code', 'email', norm_email, 'reason', 'invalid_code'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.invalid_code',
            'message', 'Invalid or unknown sign-in code.');
    END IF;

    IF ch_row.consumed_at IS NOT NULL THEN
        PERFORM append_group_audit('auth.signin_failed', NULL, NULL, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'email_code', 'email', norm_email, 'reason', 'code_consumed'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.code_consumed',
            'message', 'Sign-in code has already been used.');
    END IF;

    IF ch_row.attempts >= ch_row.max_attempts THEN
        PERFORM append_group_audit('auth.signin_failed', NULL, NULL, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'email_code', 'email', norm_email, 'reason', 'too_many_attempts'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.code_locked',
            'message', 'Sign-in code exceeded maximum verification attempts.');
    END IF;

    IF ch_row.expires_at <= clock_timestamp() THEN
        PERFORM append_group_audit('auth.signin_failed', NULL, NULL, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'email_code', 'email', norm_email, 'reason', 'code_expired'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.code_expired',
            'message', 'Sign-in code has expired.');
    END IF;

    -- Consume code atomically before checking membership so codes are strictly single-use.
    UPDATE group_email_challenges
    SET consumed_at = clock_timestamp(), attempts = attempts + 1
    WHERE id = ch_row.id;

    SELECT * INTO u_row FROM group_users WHERE email = norm_email FOR UPDATE;
    IF NOT FOUND OR u_row.disabled_at IS NOT NULL THEN
        PERFORM append_group_audit('auth.signin_failed', NULL, u_row.id, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'email_code', 'email', norm_email, 'reason', 'membership_required'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
            'message', 'An active workspace membership is required to create a group session.');
    END IF;

    IF p_workspace_id IS NOT NULL THEN
        SELECT * INTO mem_row FROM group_memberships
        WHERE workspace_id = p_workspace_id AND user_id = u_row.id AND revoked_at IS NULL;
        IF NOT FOUND THEN
            PERFORM append_group_audit('auth.signin_failed', u_row.id, u_row.id, p_workspace_id, NULL, NULL,
                jsonb_build_object('method', 'email_code', 'reason', 'workspace_membership_denied'));
            RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
                'message', 'User is not an active member of the requested workspace.');
        END IF;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM group_memberships WHERE user_id = u_row.id AND revoked_at IS NULL) THEN
            PERFORM append_group_audit('auth.signin_failed', u_row.id, u_row.id, NULL, NULL, NULL,
                jsonb_build_object('method', 'email_code', 'reason', 'no_active_membership'));
            RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
                'message', 'User has no active group workspace memberships.');
        END IF;
    END IF;

    INSERT INTO group_sessions (
        user_id, workspace_id, token_sha256, auth_method, expires_at
    ) VALUES (
        u_row.id, p_workspace_id, p_session_token_sha256, 'email_code',
        clock_timestamp() + make_interval(secs => p_ttl_seconds)
    ) RETURNING * INTO sess_row;

    PERFORM append_group_audit('auth.signin_succeeded', u_row.id, u_row.id, p_workspace_id, sess_row.id, NULL,
        jsonb_build_object('method', 'email_code'));
    PERFORM append_group_audit('session.created', u_row.id, u_row.id, p_workspace_id, sess_row.id, NULL,
        jsonb_build_object('method', 'email_code', 'expires_at', sess_row.expires_at));

    RETURN jsonb_build_object(
        'ok', true,
        'user', jsonb_build_object('id', u_row.id, 'email', u_row.email, 'display_name', u_row.display_name),
        'session', jsonb_build_object(
            'id', sess_row.id, 'user_id', sess_row.user_id, 'workspace_id', sess_row.workspace_id,
            'auth_method', sess_row.auth_method, 'scopes', sess_row.scopes,
            'created_at', sess_row.created_at, 'expires_at', sess_row.expires_at
        )
    );
END $$;

CREATE FUNCTION rm.group_oidc_signin_and_create_session(
    p_issuer text,
    p_subject text,
    p_email text,
    p_display_name text,
    p_session_token_sha256 text,
    p_workspace_id uuid DEFAULT NULL,
    p_ttl_seconds integer DEFAULT 86400
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE norm_email text := lower(btrim(coalesce(p_email, '')));
DECLARE oidc_row group_oidc_identities;
DECLARE u_row group_users;
DECLARE sess_row group_sessions;
BEGIN
    IF p_ttl_seconds IS NULL OR p_ttl_seconds NOT BETWEEN 1 AND 604800 THEN
        RAISE EXCEPTION 'Session TTL must be between 1 and 604800 seconds' USING ERRCODE = '22023';
    END IF;

    SELECT * INTO oidc_row FROM group_oidc_identities
    WHERE issuer = btrim(p_issuer) AND subject = btrim(p_subject)
    FOR UPDATE;

    IF FOUND THEN
        SELECT * INTO u_row FROM group_users WHERE id = oidc_row.user_id FOR UPDATE;
    ELSE
        SELECT * INTO u_row FROM group_users WHERE email = norm_email FOR UPDATE;
        IF FOUND THEN
            INSERT INTO group_oidc_identities (user_id, issuer, subject, email)
            VALUES (u_row.id, btrim(p_issuer), btrim(p_subject), norm_email)
            ON CONFLICT (issuer, subject) DO NOTHING;
        END IF;
    END IF;

    IF NOT FOUND OR u_row.id IS NULL OR u_row.disabled_at IS NOT NULL THEN
        PERFORM append_group_audit('auth.signin_failed', NULL, u_row.id, p_workspace_id, NULL, NULL,
            jsonb_build_object('method', 'oidc', 'issuer', btrim(p_issuer), 'email', norm_email,
                'reason', 'membership_required'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
            'message', 'An active workspace membership is required for OIDC sign-in.');
    END IF;

    IF p_workspace_id IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM group_memberships
            WHERE workspace_id = p_workspace_id AND user_id = u_row.id AND revoked_at IS NULL
        ) THEN
            PERFORM append_group_audit('auth.signin_failed', u_row.id, u_row.id, p_workspace_id, NULL, NULL,
                jsonb_build_object('method', 'oidc', 'issuer', btrim(p_issuer), 'reason', 'workspace_membership_denied'));
            RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
                'message', 'User is not an active member of the requested workspace.');
        END IF;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM group_memberships WHERE user_id = u_row.id AND revoked_at IS NULL) THEN
            PERFORM append_group_audit('auth.signin_failed', u_row.id, u_row.id, NULL, NULL, NULL,
                jsonb_build_object('method', 'oidc', 'issuer', btrim(p_issuer), 'reason', 'no_active_membership'));
            RETURN jsonb_build_object('ok', false, 'error_code', 'auth.membership_required',
                'message', 'User has no active group workspace memberships.');
        END IF;
    END IF;

    INSERT INTO group_sessions (
        user_id, workspace_id, token_sha256, auth_method, oidc_issuer, oidc_subject, expires_at
    ) VALUES (
        u_row.id, p_workspace_id, p_session_token_sha256, 'oidc', btrim(p_issuer), btrim(p_subject),
        clock_timestamp() + make_interval(secs => p_ttl_seconds)
    ) RETURNING * INTO sess_row;

    PERFORM append_group_audit('auth.signin_succeeded', u_row.id, u_row.id, p_workspace_id, sess_row.id, NULL,
        jsonb_build_object('method', 'oidc', 'issuer', btrim(p_issuer), 'subject', btrim(p_subject)));
    PERFORM append_group_audit('session.created', u_row.id, u_row.id, p_workspace_id, sess_row.id, NULL,
        jsonb_build_object('method', 'oidc', 'expires_at', sess_row.expires_at));

    RETURN jsonb_build_object(
        'ok', true,
        'user', jsonb_build_object('id', u_row.id, 'email', u_row.email, 'display_name', u_row.display_name),
        'session', jsonb_build_object(
            'id', sess_row.id, 'user_id', sess_row.user_id, 'workspace_id', sess_row.workspace_id,
            'auth_method', sess_row.auth_method, 'oidc_issuer', sess_row.oidc_issuer,
            'scopes', sess_row.scopes, 'created_at', sess_row.created_at, 'expires_at', sess_row.expires_at
        )
    );
END $$;

CREATE FUNCTION rm.group_resolve_active_session(
    p_token_sha256 text,
    p_required_workspace_id uuid DEFAULT NULL
) RETURNS TABLE (
    ok boolean,
    error_code text,
    error_message text,
    session_id uuid,
    user_id uuid,
    user_email text,
    user_display_name text,
    session_workspace_id uuid,
    membership_role text
)
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE s_row group_sessions;
DECLARE u_row group_users;
DECLARE m_row group_memberships;
BEGIN
    SELECT s.* INTO s_row FROM group_sessions s WHERE s.token_sha256 = p_token_sha256 FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM append_group_audit('session.denied', NULL, NULL, p_required_workspace_id, NULL, NULL,
            jsonb_build_object('reason', 'unknown_session'));
        RETURN QUERY SELECT false, 'session.unauthorized', 'Session token is invalid.',
            NULL::uuid, NULL::uuid, NULL::text, NULL::text, NULL::uuid, NULL::text;
        RETURN;
    END IF;

    SELECT u.* INTO u_row FROM group_users u WHERE u.id = s_row.user_id;
    IF s_row.revoked_at IS NOT NULL THEN
        PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, p_required_workspace_id,
            s_row.id, NULL, jsonb_build_object('reason', 'session_revoked'));
        RETURN QUERY SELECT false, 'session.revoked', 'Session has been revoked.',
            s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
        RETURN;
    END IF;

    IF s_row.expires_at <= clock_timestamp() THEN
        PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, p_required_workspace_id,
            s_row.id, NULL, jsonb_build_object('reason', 'session_expired'));
        RETURN QUERY SELECT false, 'session.expired', 'Session has expired.',
            s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
        RETURN;
    END IF;

    IF u_row.disabled_at IS NOT NULL THEN
        PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, p_required_workspace_id,
            s_row.id, NULL, jsonb_build_object('reason', 'user_disabled'));
        RETURN QUERY SELECT false, 'session.unauthorized', 'User account is disabled.',
            s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
        RETURN;
    END IF;

    IF p_required_workspace_id IS NOT NULL THEN
        IF s_row.workspace_id IS NOT NULL AND s_row.workspace_id <> p_required_workspace_id THEN
            PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, p_required_workspace_id,
                s_row.id, NULL, jsonb_build_object('reason', 'session_workspace_scope_mismatch'));
            RETURN QUERY SELECT false, 'membership.denied', 'Session is scoped to a different workspace.',
                s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
            RETURN;
        END IF;

        SELECT m.* INTO m_row FROM group_memberships m
        WHERE m.workspace_id = p_required_workspace_id AND m.user_id = s_row.user_id AND m.revoked_at IS NULL;
        IF NOT FOUND THEN
            PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, p_required_workspace_id,
                s_row.id, NULL, jsonb_build_object('reason', 'membership_revoked_or_missing'));
            RETURN QUERY SELECT false, 'membership.denied', 'Active workspace membership is required.',
                s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
            RETURN;
        END IF;
    ELSE
        IF NOT EXISTS (
            SELECT 1 FROM group_memberships m
            WHERE m.user_id = s_row.user_id AND m.revoked_at IS NULL
              AND (s_row.workspace_id IS NULL OR m.workspace_id = s_row.workspace_id)
        ) THEN
            PERFORM append_group_audit('session.denied', s_row.user_id, s_row.user_id, s_row.workspace_id,
                s_row.id, NULL, jsonb_build_object('reason', 'no_active_membership'));
            RETURN QUERY SELECT false, 'membership.denied', 'User has no active workspace memberships.',
                s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, NULL::text;
            RETURN;
        END IF;
    END IF;

    UPDATE group_sessions s SET last_seen_at = clock_timestamp() WHERE s.id = s_row.id;
    RETURN QUERY SELECT true, NULL::text, NULL::text,
        s_row.id, s_row.user_id, u_row.email, u_row.display_name, s_row.workspace_id, m_row.role;
END $$;

CREATE FUNCTION rm.group_create_invitation(
    p_actor_session_sha256 text,
    p_workspace_id uuid,
    p_recipient_email text,
    p_role text,
    p_token_sha256 text,
    p_ttl_seconds integer DEFAULT 86400
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE norm_email text := lower(btrim(coalesce(p_recipient_email, '')));
DECLARE inv_row group_invitations;
BEGIN
    IF p_role NOT IN ('owner', 'admin', 'member', 'viewer') THEN
        RAISE EXCEPTION 'Invalid target role' USING ERRCODE = '22023';
    END IF;
    IF p_ttl_seconds IS NULL OR p_ttl_seconds NOT BETWEEN 1 AND 2592000 THEN
        RAISE EXCEPTION 'Invitation TTL must be between 1 and 2592000 seconds' USING ERRCODE = '22023';
    END IF;

    SELECT * INTO auth FROM group_resolve_active_session(p_actor_session_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    IF auth.membership_role NOT IN ('owner', 'admin')
        OR (p_role = 'owner' AND auth.membership_role <> 'owner') THEN
        PERFORM append_group_audit('invitation.rejected', auth.user_id, NULL, p_workspace_id, auth.session_id, NULL,
            jsonb_build_object('reason', 'insufficient_role', 'actor_role', auth.membership_role, 'target_role', p_role));
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Your workspace role cannot create an invitation for this target role.');
    END IF;

    INSERT INTO group_invitations (workspace_id, recipient_email, role, token_sha256, invited_by, expires_at)
    VALUES (p_workspace_id, norm_email, p_role, p_token_sha256, auth.user_id,
            clock_timestamp() + make_interval(secs => p_ttl_seconds))
    RETURNING * INTO inv_row;

    PERFORM append_group_audit('invitation.created', auth.user_id, NULL, p_workspace_id, auth.session_id, inv_row.id,
        jsonb_build_object('recipient_email', norm_email, 'role', p_role, 'expires_at', inv_row.expires_at));

    RETURN jsonb_build_object(
        'ok', true,
        'invitation', jsonb_build_object(
            'id', inv_row.id,
            'workspace_id', inv_row.workspace_id,
            'recipient_email', inv_row.recipient_email,
            'role', inv_row.role,
            'invited_by', inv_row.invited_by,
            'expires_at', inv_row.expires_at,
            'created_at', inv_row.created_at
        )
    );
END $$;

CREATE FUNCTION rm.group_accept_invitation(
    p_token_sha256 text,
    p_recipient_email text,
    p_display_name text DEFAULT NULL,
    p_oidc_issuer text DEFAULT NULL,
    p_oidc_subject text DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE norm_email text := lower(btrim(coalesce(p_recipient_email, '')));
DECLARE inv_row group_invitations;
DECLARE u_row group_users;
DECLARE mem_row group_memberships;
BEGIN
    -- Row lock strictly serializes concurrent acceptance attempts for the same invitation!
    SELECT * INTO inv_row FROM group_invitations WHERE token_sha256 = p_token_sha256 FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM append_group_audit('invitation.rejected', NULL, NULL, NULL, NULL, NULL,
            jsonb_build_object('reason', 'not_found', 'attempted_email', norm_email));
        RETURN jsonb_build_object('ok', false, 'error_code', 'invitation.not_found',
            'message', 'Invitation token was not found.');
    END IF;

    IF inv_row.revoked_at IS NOT NULL THEN
        PERFORM append_group_audit('invitation.rejected', NULL, NULL, inv_row.workspace_id, NULL, inv_row.id,
            jsonb_build_object('reason', 'revoked', 'attempted_email', norm_email));
        RETURN jsonb_build_object('ok', false, 'error_code', 'invitation.revoked',
            'message', 'Invitation has been revoked.');
    END IF;

    IF inv_row.consumed_at IS NOT NULL THEN
        PERFORM append_group_audit('invitation.rejected', NULL, NULL, inv_row.workspace_id, NULL, inv_row.id,
            jsonb_build_object('reason', 'consumed', 'attempted_email', norm_email));
        RETURN jsonb_build_object('ok', false, 'error_code', 'invitation.consumed',
            'message', 'Invitation has already been used.');
    END IF;

    IF inv_row.expires_at <= clock_timestamp() THEN
        PERFORM append_group_audit('invitation.rejected', NULL, NULL, inv_row.workspace_id, NULL, inv_row.id,
            jsonb_build_object('reason', 'expired', 'attempted_email', norm_email));
        RETURN jsonb_build_object('ok', false, 'error_code', 'invitation.expired',
            'message', 'Invitation has expired.');
    END IF;

    IF norm_email <> inv_row.recipient_email THEN
        PERFORM append_group_audit('invitation.rejected', NULL, NULL, inv_row.workspace_id, NULL, inv_row.id,
            jsonb_build_object('reason', 'wrong_recipient', 'attempted_email', norm_email));
        RETURN jsonb_build_object('ok', false, 'error_code', 'invitation.wrong_recipient',
            'message', 'Invitation is issued for a different recipient email.');
    END IF;

    u_row := group_resolve_or_create_user(norm_email, p_display_name);
    IF u_row.disabled_at IS NOT NULL THEN
        PERFORM append_group_audit('invitation.rejected', u_row.id, u_row.id, inv_row.workspace_id, NULL, inv_row.id,
            jsonb_build_object('reason', 'user_disabled'));
        RETURN jsonb_build_object('ok', false, 'error_code', 'auth.user_disabled',
            'message', 'User account is disabled.');
    END IF;

    IF p_oidc_issuer IS NOT NULL AND p_oidc_subject IS NOT NULL THEN
        INSERT INTO group_oidc_identities (user_id, issuer, subject, email)
        VALUES (u_row.id, btrim(p_oidc_issuer), btrim(p_oidc_subject), norm_email)
        ON CONFLICT (issuer, subject) DO NOTHING;
    END IF;

    UPDATE group_invitations
    SET consumed_at = clock_timestamp(), consumed_by = u_row.id
    WHERE id = inv_row.id;

    INSERT INTO group_memberships (workspace_id, user_id, role, granted_by)
    VALUES (inv_row.workspace_id, u_row.id, inv_row.role, inv_row.invited_by)
    ON CONFLICT (workspace_id, user_id) DO UPDATE
    SET role = EXCLUDED.role,
        granted_by = EXCLUDED.granted_by,
        granted_at = clock_timestamp(),
        revoked_at = NULL,
        revoked_by = NULL,
        revocation_reason = NULL
    RETURNING * INTO mem_row;

    PERFORM append_group_audit('invitation.accepted', u_row.id, u_row.id, inv_row.workspace_id, NULL, inv_row.id,
        jsonb_build_object('role', inv_row.role));
    PERFORM append_group_audit('membership.granted', inv_row.invited_by, u_row.id, inv_row.workspace_id,
        NULL, inv_row.id, jsonb_build_object('role', inv_row.role, 'source', 'invitation'));

    RETURN jsonb_build_object(
        'ok', true,
        'user', jsonb_build_object('id', u_row.id, 'email', u_row.email, 'display_name', u_row.display_name),
        'membership', to_jsonb(mem_row),
        'invitation_id', inv_row.id
    );
END $$;

CREATE FUNCTION rm.group_revoke_session(
    p_actor_session_sha256 text,
    p_target_session_id uuid,
    p_reason text DEFAULT 'Revoked by user or workspace administrator.'
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE target_sess group_sessions;
DECLARE can_revoke boolean := false;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_actor_session_sha256, NULL);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT * INTO target_sess FROM group_sessions WHERE id = p_target_session_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'session.not_found',
            'message', 'Target session was not found.');
    END IF;

    IF target_sess.user_id = auth.user_id THEN
        can_revoke := true;
    ELSE
        -- Owner or admin of a workspace where target user holds (or held) membership can revoke target's session.
        SELECT EXISTS (
            SELECT 1
            FROM group_memberships actor_m
            JOIN group_memberships target_m ON target_m.workspace_id = actor_m.workspace_id
            WHERE actor_m.user_id = auth.user_id
              AND actor_m.revoked_at IS NULL
              AND actor_m.role IN ('owner', 'admin')
              AND target_m.user_id = target_sess.user_id
              AND (target_sess.workspace_id IS NULL OR target_sess.workspace_id = actor_m.workspace_id)
              AND NOT (actor_m.role = 'admin' AND target_m.role = 'owner')
        ) INTO can_revoke;
    END IF;

    IF NOT can_revoke THEN
        PERFORM append_group_audit('session.denied', auth.user_id, target_sess.user_id, target_sess.workspace_id,
            auth.session_id, NULL, jsonb_build_object('reason', 'revoke_permission_denied', 'target_session_id', p_target_session_id));
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Insufficient permissions to revoke this session.');
    END IF;

    IF target_sess.revoked_at IS NULL THEN
        UPDATE group_sessions
        SET revoked_at = clock_timestamp(),
            revoked_by = auth.user_id,
            revocation_reason = left(coalesce(nullif(btrim(p_reason), ''), 'Session revoked.'), 1000)
        WHERE id = target_sess.id
        RETURNING * INTO target_sess;

        PERFORM append_group_audit('session.revoked', auth.user_id, target_sess.user_id, target_sess.workspace_id,
            target_sess.id, NULL, jsonb_build_object('reason', target_sess.revocation_reason));
    END IF;

    RETURN jsonb_build_object(
        'ok', true,
        'session_id', target_sess.id,
        'revoked_at', target_sess.revoked_at,
        'revoked_by', target_sess.revoked_by
    );
END $$;

CREATE FUNCTION rm.group_revoke_membership(
    p_actor_session_sha256 text,
    p_workspace_id uuid,
    p_target_user_id uuid,
    p_reason text DEFAULT 'Membership revoked by administrator.'
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE target_mem group_memberships;
DECLARE owner_count integer;
DECLARE revoked_sessions integer := 0;
DECLARE sess_row group_sessions;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_actor_session_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    IF auth.membership_role NOT IN ('owner', 'admin') THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Only workspace owners or admins can revoke memberships.');
    END IF;

    SELECT * INTO target_mem FROM group_memberships
    WHERE workspace_id = p_workspace_id AND user_id = p_target_user_id FOR UPDATE;
    IF NOT FOUND OR target_mem.revoked_at IS NOT NULL THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'membership.not_found',
            'message', 'Active membership was not found.');
    END IF;

    IF target_mem.role = 'owner' THEN
        IF auth.membership_role <> 'owner' THEN
            RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
                'message', 'Only a workspace owner can revoke another owner.');
        END IF;
        SELECT count(*) INTO owner_count FROM group_memberships
        WHERE workspace_id = p_workspace_id AND role = 'owner' AND revoked_at IS NULL;
        IF owner_count <= 1 THEN
            RETURN jsonb_build_object('ok', false, 'error_code', 'membership.last_owner',
                'message', 'Cannot revoke the last active owner of a workspace.');
        END IF;
    END IF;

    UPDATE group_memberships
    SET revoked_at = clock_timestamp(),
        revoked_by = auth.user_id,
        revocation_reason = left(coalesce(nullif(btrim(p_reason), ''), 'Membership revoked.'), 1000)
    WHERE workspace_id = p_workspace_id AND user_id = p_target_user_id
    RETURNING * INTO target_mem;

    PERFORM append_group_audit('membership.revoked', auth.user_id, p_target_user_id, p_workspace_id,
        auth.session_id, NULL, jsonb_build_object('previous_role', target_mem.role, 'reason', target_mem.revocation_reason));

    -- Revoke workspace-scoped sessions (and unscoped sessions if user has no remaining active workspaces).
    FOR sess_row IN
        SELECT * FROM group_sessions
        WHERE user_id = p_target_user_id
          AND revoked_at IS NULL
          AND (
              workspace_id = p_workspace_id
              OR (workspace_id IS NULL AND NOT EXISTS (
                  SELECT 1 FROM group_memberships m
                  WHERE m.user_id = p_target_user_id AND m.revoked_at IS NULL
              ))
          )
        FOR UPDATE
    LOOP
        UPDATE group_sessions
        SET revoked_at = clock_timestamp(),
            revoked_by = auth.user_id,
            revocation_reason = 'Membership revoked for workspace.'
        WHERE id = sess_row.id;
        revoked_sessions := revoked_sessions + 1;
        PERFORM append_group_audit('session.revoked', auth.user_id, p_target_user_id, p_workspace_id,
            sess_row.id, NULL, jsonb_build_object('reason', 'membership_revoked'));
    END LOOP;

    RETURN jsonb_build_object(
        'ok', true,
        'workspace_id', p_workspace_id,
        'user_id', p_target_user_id,
        'revoked_at', target_mem.revoked_at,
        'revoked_sessions', revoked_sessions
    );
END $$;

CREATE FUNCTION rm.group_list_accessible_workspaces(
    p_session_token_sha256 text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE items jsonb;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, NULL);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT coalesce(jsonb_agg(
        jsonb_build_object(
            'id', w.id,
            'org_id', o.id,
            'org_slug', o.slug,
            'org_name', o.name,
            'slug', w.slug,
            'title', w.title,
            'description', w.description,
            'visibility', w.visibility,
            'role', m.role,
            'permissions', to_jsonb(group_role_permissions(m.role)),
            'created_at', w.created_at
        ) ORDER BY w.created_at, w.id
    ), '[]'::jsonb) INTO items
    FROM group_memberships m
    JOIN group_workspaces w ON w.id = m.workspace_id
    JOIN group_organizations o ON o.id = w.org_id
    WHERE m.user_id = auth.user_id
      AND m.revoked_at IS NULL
      AND (auth.session_workspace_id IS NULL OR w.id = auth.session_workspace_id);

    RETURN jsonb_build_object(
        'ok', true,
        'user', jsonb_build_object('id', auth.user_id, 'email', auth.user_email, 'display_name', auth.user_display_name),
        'session_id', auth.session_id,
        'workspaces', items
    );
END $$;

CREATE FUNCTION rm.group_read_workspace_metadata(
    p_session_token_sha256 text,
    p_workspace_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE ws_meta jsonb;
DECLARE member_list jsonb := '[]'::jsonb;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT jsonb_build_object(
        'id', w.id,
        'org_id', o.id,
        'org_slug', o.slug,
        'org_name', o.name,
        'slug', w.slug,
        'title', w.title,
        'description', w.description,
        'visibility', w.visibility,
        'role', auth.membership_role,
        'permissions', to_jsonb(group_role_permissions(auth.membership_role)),
        'created_at', w.created_at
    ) INTO ws_meta
    FROM group_workspaces w
    JOIN group_organizations o ON o.id = w.org_id
    WHERE w.id = p_workspace_id;

    IF auth.membership_role IN ('owner', 'admin') THEN
        SELECT coalesce(jsonb_agg(
            jsonb_build_object(
                'user_id', u.id,
                'email', u.email,
                'display_name', u.display_name,
                'role', m.role,
                'granted_at', m.granted_at
            ) ORDER BY m.granted_at, u.id
        ), '[]'::jsonb) INTO member_list
        FROM group_memberships m
        JOIN group_users u ON u.id = m.user_id
        WHERE m.workspace_id = p_workspace_id AND m.revoked_at IS NULL;
    END IF;

    RETURN jsonb_build_object(
        'ok', true,
        'user', jsonb_build_object('id', auth.user_id, 'email', auth.user_email, 'display_name', auth.user_display_name),
        'workspace', ws_meta,
        'members', member_list
    );
END $$;

CREATE FUNCTION rm.group_list_audit_events(
    p_actor_session_sha256 text,
    p_workspace_id uuid,
    p_limit integer DEFAULT 100
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
DECLARE events jsonb;
BEGIN
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 500 THEN
        RAISE EXCEPTION 'Audit limit must be between 1 and 500' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO auth FROM group_resolve_active_session(p_actor_session_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;
    IF auth.membership_role NOT IN ('owner', 'admin') THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Only workspace owners or admins can read group audit events.');
    END IF;

    SELECT coalesce(jsonb_agg(to_jsonb(e) ORDER BY e.seq DESC), '[]'::jsonb) INTO events
    FROM (
        SELECT seq, event_id, event_type, actor_user_id, target_user_id,
               workspace_id, session_id, invitation_id, detail, occurred_at
        FROM group_auth_audit_events
        WHERE workspace_id = p_workspace_id OR workspace_id IS NULL
        ORDER BY seq DESC
        LIMIT p_limit
    ) e;

    RETURN jsonb_build_object('ok', true, 'events', events);
END $$;

-- Workspace event triggers covering all 9 group-auth tables (safe when database_identity.workspace_id IS NULL).
CREATE FUNCTION rm.capture_group_auth_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE bound_ws uuid;
BEGIN
    SELECT b.workspace_id INTO bound_ws FROM current_workspace_binding() b;
    IF bound_ws IS NOT NULL THEN
        PERFORM append_workspace_event(
            'group_auth.' || TG_TABLE_NAME,
            clock_timestamp(),
            NULL,
            'workspace',
            NULL,
            jsonb_build_object('table', TG_TABLE_NAME, 'op', TG_OP)
        );
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER publish_group_users AFTER INSERT OR UPDATE ON rm.group_users
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_oidc_identities AFTER INSERT ON rm.group_oidc_identities
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_organizations AFTER INSERT ON rm.group_organizations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_workspaces AFTER INSERT ON rm.group_workspaces
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_memberships AFTER INSERT OR UPDATE ON rm.group_memberships
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_invitations AFTER INSERT OR UPDATE ON rm.group_invitations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_email_challenges AFTER INSERT OR UPDATE ON rm.group_email_challenges
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_sessions AFTER INSERT OR UPDATE ON rm.group_sessions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_auth_audit_events AFTER INSERT ON rm.group_auth_audit_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();

REVOKE ALL ON FUNCTION
    rm.append_group_audit(text,uuid,uuid,uuid,uuid,uuid,jsonb),
    rm.group_resolve_or_create_user(text,text),
    rm.group_role_permissions(text),
    rm.group_bootstrap_workspace(text,text,text,text,text,text,text),
    rm.group_issue_email_code(text,text,integer),
    rm.group_verify_email_code_and_create_session(text,text,text,uuid,integer),
    rm.group_oidc_signin_and_create_session(text,text,text,text,text,uuid,integer),
    rm.group_resolve_active_session(text,uuid),
    rm.group_create_invitation(text,uuid,text,text,text,integer),
    rm.group_accept_invitation(text,text,text,text,text),
    rm.group_revoke_session(text,uuid,text),
    rm.group_revoke_membership(text,uuid,uuid,text),
    rm.group_list_accessible_workspaces(text),
    rm.group_read_workspace_metadata(text,uuid),
    rm.group_list_audit_events(text,uuid,integer),
    rm.capture_group_auth_event()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.group_bootstrap_workspace(text,text,text,text,text,text,text),
    rm.group_issue_email_code(text,text,integer),
    rm.group_verify_email_code_and_create_session(text,text,text,uuid,integer),
    rm.group_oidc_signin_and_create_session(text,text,text,text,text,uuid,integer),
    rm.group_create_invitation(text,uuid,text,text,text,integer),
    rm.group_accept_invitation(text,text,text,text,text),
    rm.group_revoke_session(text,uuid,text),
    rm.group_revoke_membership(text,uuid,uuid,text),
    rm.group_list_accessible_workspaces(text),
    rm.group_read_workspace_metadata(text,uuid),
    rm.group_list_audit_events(text,uuid,integer)
TO rm_human;
