-- SPDX-License-Identifier: Apache-2.0
-- Self-hosted group remote runtime pairing, scoped revocable credentials, capability
-- advertisement, durable atomic task leases with generation fencing, and exactly-once
-- result completion (#452, P3.3).

-- Expand group_workspace_events resource_kind to record runtime & runtime_task lifecycle events.
ALTER TABLE rm.group_workspace_events
    DROP CONSTRAINT group_workspace_events_resource_kind_check;
ALTER TABLE rm.group_workspace_events
    ADD CONSTRAINT group_workspace_events_resource_kind_check
    CHECK (resource_kind IN ('claim', 'dependency', 'attachment', 'work', 'review', 'import', 'runtime', 'runtime_task'));

ALTER TABLE rm.group_auth_audit_events
    DROP CONSTRAINT group_auth_audit_events_event_type_check;
ALTER TABLE rm.group_auth_audit_events
    ADD CONSTRAINT group_auth_audit_events_event_type_check
    CHECK (event_type IN (
        'user.created', 'workspace.created',
        'auth.email_code_issued', 'auth.signin_succeeded', 'auth.signin_failed',
        'invitation.created', 'invitation.accepted', 'invitation.rejected', 'invitation.revoked',
        'membership.granted', 'membership.role_changed', 'membership.revoked',
        'session.created', 'session.revoked', 'session.denied',
        'runtime.pairing_created', 'runtime.paired', 'runtime.revoked'
    ));

-- 1. Single-use expiring scoped runtime pairing authorizations (issued from member browser session).
CREATE TABLE rm.group_runtime_pairings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    owner_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
    token_sha256 rm.sha256_hex NOT NULL UNIQUE,
    scopes text[] NOT NULL CHECK (
        coalesce(array_length(scopes, 1), 0) >= 1
        AND scopes <@ ARRAY['register', 'heartbeat', 'lease', 'upload', 'complete']::text[]
    ),
    credential_ttl_seconds integer NOT NULL DEFAULT 86400 CHECK (credential_ttl_seconds BETWEEN 60 AND 2592000),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    consumed_runtime_id uuid,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX group_runtime_pairings_ws ON rm.group_runtime_pairings (workspace_id, created_at DESC, id);

-- 2. Paired member runtimes advertising capabilities, load, and heartbeat.
CREATE TABLE rm.group_runtimes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    owner_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    label text NOT NULL CHECK (length(btrim(label)) BETWEEN 1 AND 120),
    hostname text NOT NULL DEFAULT '' CHECK (length(hostname) <= 255),
    capabilities jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(capabilities) = 'object'),
    max_concurrency integer NOT NULL DEFAULT 1 CHECK (max_concurrency BETWEEN 1 AND 64),
    active_leases integer NOT NULL DEFAULT 0 CHECK (active_leases >= 0),
    heartbeat_interval_seconds integer NOT NULL DEFAULT 15 CHECK (heartbeat_interval_seconds BETWEEN 1 AND 300),
    status text NOT NULL DEFAULT 'online' CHECK (status IN ('online', 'busy', 'revoked')),
    last_heartbeat_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz,
    revoked_by uuid REFERENCES rm.group_users(id),
    revocation_reason text CHECK (revocation_reason IS NULL OR length(btrim(revocation_reason)) BETWEEN 1 AND 1000),
    UNIQUE (workspace_id, id)
);
CREATE INDEX group_runtimes_ws_hb ON rm.group_runtimes (workspace_id, last_heartbeat_at DESC, id);

-- 3. Expiring, revocable, scoped runtime credentials (strictly separate from browser group_sessions).
CREATE TABLE rm.group_runtime_credentials (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    runtime_id uuid NOT NULL,
    owner_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    token_sha256 rm.sha256_hex NOT NULL UNIQUE,
    scopes text[] NOT NULL CHECK (
        coalesce(array_length(scopes, 1), 0) >= 1
        AND scopes <@ ARRAY['register', 'heartbeat', 'lease', 'upload', 'complete']::text[]
    ),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_by uuid REFERENCES rm.group_users(id),
    revocation_reason text CHECK (revocation_reason IS NULL OR length(btrim(revocation_reason)) BETWEEN 1 AND 1000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_used_at timestamptz,
    FOREIGN KEY (workspace_id, runtime_id) REFERENCES rm.group_runtimes(workspace_id, id)
);
CREATE INDEX group_runtime_creds_ws_rt ON rm.group_runtime_credentials (workspace_id, runtime_id, created_at DESC);

-- 4. Durable scoped work queue linked to reviewable Work items and immutable approved inputs.
CREATE TABLE rm.group_runtime_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    work_item_id uuid NOT NULL,
    claim_id uuid,
    task_kind text NOT NULL CHECK (task_kind IN ('lean_verify', 'proof_check', 'computation', 'analysis')),
    required_capabilities jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(required_capabilities) = 'object'),
    input_scope jsonb NOT NULL CHECK (jsonb_typeof(input_scope) = 'object'),
    input_sha256 rm.sha256_hex NOT NULL,
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    author_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'leased', 'completed', 'failed', 'cancelled')),
    max_attempts integer NOT NULL DEFAULT 2 CHECK (max_attempts BETWEEN 1 AND 10),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    lease_seconds integer NOT NULL DEFAULT 60 CHECK (lease_seconds BETWEEN 1 AND 3600),
    active_lease_generation integer NOT NULL DEFAULT 0 CHECK (active_lease_generation >= 0),
    active_lease_id uuid,
    active_runtime_id uuid,
    active_lease_until timestamptz,
    completed_attempt_id uuid,
    result_attachment_id uuid,
    result_sha256 rm.sha256_hex,
    result_receipt jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, work_item_id) REFERENCES rm.group_work_items(workspace_id, id),
    FOREIGN KEY (workspace_id, claim_id) REFERENCES rm.group_claims(workspace_id, id),
    FOREIGN KEY (workspace_id, active_runtime_id) REFERENCES rm.group_runtimes(workspace_id, id)
);
CREATE INDEX group_runtime_tasks_ws_queue ON rm.group_runtime_tasks (workspace_id, status, created_at, id);
CREATE INDEX group_runtime_tasks_ws_work ON rm.group_runtime_tasks (workspace_id, work_item_id, created_at DESC);

-- 5. Per-lease attempt records with monotonic generation fencing and DB-enforced single completion.
CREATE TABLE rm.group_runtime_attempts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    task_id uuid NOT NULL,
    runtime_id uuid NOT NULL,
    lease_generation integer NOT NULL CHECK (lease_generation > 0),
    status text NOT NULL DEFAULT 'leased'
        CHECK (status IN ('leased', 'uploaded', 'completed', 'expired', 'failed', 'superseded')),
    leased_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_until timestamptz NOT NULL,
    uploaded_at timestamptz,
    completed_at timestamptz,
    output_filename text,
    output_media_type text,
    output_sha256 rm.sha256_hex,
    output_bytes bytea,
    result_attachment_id uuid,
    receipt jsonb,
    failure_reason text,
    UNIQUE (task_id, lease_generation),
    FOREIGN KEY (workspace_id, task_id) REFERENCES rm.group_runtime_tasks(workspace_id, id),
    FOREIGN KEY (workspace_id, runtime_id) REFERENCES rm.group_runtimes(workspace_id, id)
);
CREATE UNIQUE INDEX group_runtime_attempts_one_completed
    ON rm.group_runtime_attempts (task_id) WHERE status = 'completed';
CREATE INDEX group_runtime_attempts_ws_task
    ON rm.group_runtime_attempts (workspace_id, task_id, lease_generation DESC);

-- Allow verified active runtime completions (rm.ctx_runtime_token_sha256 with 'complete' scope)
-- to satisfy rm.rls_can_contribute inside group_complete_runtime_attempt even under FORCE RLS
-- with a non-superuser table owner, while keeping browser and runtime tokens strictly separated.
CREATE OR REPLACE FUNCTION rm.rls_can_contribute(target_workspace uuid, row_audience text, row_author uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM rls_active_context(target_workspace) ctx
        WHERE ctx.role IN ('owner', 'admin', 'member')
          AND row_author IS NOT DISTINCT FROM ctx.user_id
          AND row_audience IN ('workspace', 'private', 'reviewers')
    )
    OR EXISTS (
        SELECT 1
        FROM group_runtime_credentials c
        JOIN group_runtimes rt ON rt.id = c.runtime_id AND rt.workspace_id = c.workspace_id
        JOIN group_users u ON u.id = c.owner_user_id
        JOIN group_memberships m ON m.workspace_id = target_workspace AND m.user_id = c.owner_user_id
        WHERE nullif(current_setting('rm.ctx_workspace_id', true), '') = target_workspace::text
          AND nullif(current_setting('rm.ctx_runtime_token_sha256', true), '') = c.token_sha256
          AND c.workspace_id = target_workspace
          AND c.revoked_at IS NULL
          AND c.expires_at > clock_timestamp()
          AND rt.revoked_at IS NULL
          AND u.disabled_at IS NULL
          AND m.revoked_at IS NULL
          AND m.role IN ('owner', 'admin', 'member')
          AND 'complete' = ANY(c.scopes)
          AND row_author IS NOT DISTINCT FROM c.owner_user_id
          AND row_audience IN ('workspace', 'private', 'reviewers')
    )
$$;

-- Return owner email/display_name ONLY when caller has active RLS context on target_workspace
-- and target_user belongs to that workspace (keeps rm.group_users locked down from direct SELECT).
CREATE FUNCTION rm.rls_workspace_user_label(target_workspace uuid, target_user uuid)
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT jsonb_build_object('email', u.email, 'display_name', u.display_name)
    FROM group_users u
    JOIN group_memberships m ON m.workspace_id = target_workspace AND m.user_id = u.id
    WHERE u.id = target_user
      AND EXISTS (SELECT 1 FROM rls_active_context(target_workspace))
    LIMIT 1
$$;

-- Resolve and validate a runtime credential + required scope (rejects browser sessions & revoked/expired creds).
CREATE FUNCTION rm.group_resolve_runtime_credential(
    p_token_sha256 text,
    p_required_scope text
) RETURNS TABLE (
    ok boolean,
    error_code text,
    error_message text,
    credential_id uuid,
    runtime_id uuid,
    workspace_id uuid,
    owner_user_id uuid,
    owner_role text,
    scopes text[],
    expires_at timestamptz
) LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    cred record;
    rt record;
    usr record;
    mem record;
BEGIN
    SELECT c.id, c.workspace_id, c.runtime_id, c.owner_user_id, c.scopes, c.expires_at, c.revoked_at
      INTO cred
    FROM group_runtime_credentials c
    WHERE c.token_sha256 = p_token_sha256;

    IF NOT FOUND THEN
        RETURN QUERY SELECT false, 'runtime.unauthorized'::text, 'Invalid runtime credential.'::text,
            NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid, NULL::text, NULL::text[], NULL::timestamptz;
        RETURN;
    END IF;

    IF cred.revoked_at IS NOT NULL THEN
        RETURN QUERY SELECT false, 'runtime.revoked'::text, 'Runtime credential has been revoked.'::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, NULL::text, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    IF cred.expires_at <= clock_timestamp() THEN
        RETURN QUERY SELECT false, 'runtime.expired'::text, 'Runtime credential has expired.'::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, NULL::text, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    SELECT r.id, r.revoked_at INTO rt
    FROM group_runtimes r
    WHERE r.workspace_id = cred.workspace_id AND r.id = cred.runtime_id;

    IF NOT FOUND OR rt.revoked_at IS NOT NULL THEN
        RETURN QUERY SELECT false, 'runtime.revoked'::text, 'Runtime has been revoked.'::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, NULL::text, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    SELECT u.id, u.disabled_at INTO usr FROM group_users u WHERE u.id = cred.owner_user_id;
    IF NOT FOUND OR usr.disabled_at IS NOT NULL THEN
        RETURN QUERY SELECT false, 'auth.user_disabled'::text, 'Runtime owner account is disabled.'::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, NULL::text, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    SELECT m.role, m.revoked_at INTO mem
    FROM group_memberships m
    WHERE m.workspace_id = cred.workspace_id AND m.user_id = cred.owner_user_id;

    IF NOT FOUND OR mem.revoked_at IS NOT NULL OR mem.role NOT IN ('owner', 'admin', 'member') THEN
        RETURN QUERY SELECT false, 'membership.denied'::text, 'Runtime owner lacks active contributor membership.'::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, NULL::text, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    IF p_required_scope IS NOT NULL AND NOT (p_required_scope = ANY(cred.scopes)) THEN
        RETURN QUERY SELECT false, 'runtime.scope_denied'::text,
            format('Runtime credential lacks required scope %L.', p_required_scope)::text,
            cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, mem.role, cred.scopes, cred.expires_at;
        RETURN;
    END IF;

    RETURN QUERY SELECT true, NULL::text, NULL::text,
        cred.id, cred.runtime_id, cred.workspace_id, cred.owner_user_id, mem.role, cred.scopes, cred.expires_at;
END $$;

-- Deterministic capability matcher used atomically inside lease selection.
CREATE FUNCTION rm.group_runtime_capabilities_match(
    p_advertised jsonb,
    p_required jsonb
) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    adv jsonb := coalesce(p_advertised, '{}'::jsonb);
    req jsonb := coalesce(p_required, '{}'::jsonb);
    req_item text;
BEGIN
    IF req ? 'domain' THEN
        IF NOT (
            (adv ? 'domains' AND jsonb_typeof(adv -> 'domains') = 'array'
             AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(adv -> 'domains') d WHERE d = req ->> 'domain'))
            OR (adv ->> 'domain' = req ->> 'domain')
        ) THEN
            RETURN false;
        END IF;
    END IF;

    IF req ? 'lean_version' THEN
        IF coalesce(adv ->> 'lean_version', '') <> (req ->> 'lean_version') THEN
            RETURN false;
        END IF;
    END IF;

    IF req ? 'mathlib_sha256' THEN
        IF coalesce(adv ->> 'mathlib_sha256', '') <> (req ->> 'mathlib_sha256') THEN
            RETURN false;
        END IF;
    END IF;

    IF req ? 'plugins' AND jsonb_typeof(req -> 'plugins') = 'array' THEN
        FOR req_item IN SELECT jsonb_array_elements_text(req -> 'plugins') LOOP
            IF NOT (
                adv ? 'plugins' AND jsonb_typeof(adv -> 'plugins') = 'array'
                AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(adv -> 'plugins') p WHERE p = req_item)
            ) THEN
                RETURN false;
            END IF;
        END LOOP;
    END IF;

    IF req ? 'model_clis' AND jsonb_typeof(req -> 'model_clis') = 'array' THEN
        FOR req_item IN SELECT jsonb_array_elements_text(req -> 'model_clis') LOOP
            IF NOT (
                adv ? 'model_clis' AND jsonb_typeof(adv -> 'model_clis') = 'array'
                AND EXISTS (SELECT 1 FROM jsonb_array_elements_text(adv -> 'model_clis') c WHERE c = req_item)
            ) THEN
                RETURN false;
            END IF;
        END LOOP;
    END IF;

    RETURN true;
END $$;

-- Issue a single-use expiring scoped runtime pairing token from an active member browser session.
CREATE FUNCTION rm.group_create_runtime_pairing(
    p_session_token_sha256 text,
    p_workspace_id uuid,
    p_label text,
    p_token_sha256 text,
    p_scopes text[],
    p_pairing_ttl_seconds integer DEFAULT 600,
    p_credential_ttl_seconds integer DEFAULT 86400
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    pairing_row record;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;
    IF auth.membership_role NOT IN ('owner', 'admin', 'member') THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Viewers cannot pair runtimes.');
    END IF;
    IF p_pairing_ttl_seconds < 1 OR p_pairing_ttl_seconds > 86400 THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'request.invalid',
            'message', 'pairing_ttl_seconds must be between 1 and 86400.');
    END IF;

    INSERT INTO group_runtime_pairings (
        workspace_id, owner_user_id, label, token_sha256, scopes, credential_ttl_seconds, expires_at
    ) VALUES (
        p_workspace_id, auth.user_id, btrim(p_label), p_token_sha256, p_scopes, p_credential_ttl_seconds,
        clock_timestamp() + make_interval(secs => p_pairing_ttl_seconds)
    )
    RETURNING id, workspace_id, owner_user_id, label, scopes, credential_ttl_seconds, expires_at, created_at
      INTO pairing_row;

    INSERT INTO group_auth_audit_events (workspace_id, actor_user_id, target_user_id, event_type, detail)
    VALUES (
        p_workspace_id, auth.user_id, auth.user_id, 'runtime.pairing_created',
        jsonb_build_object('pairing_id', pairing_row.id, 'label', pairing_row.label, 'scopes', to_jsonb(pairing_row.scopes))
    );

    RETURN jsonb_build_object(
        'ok', true,
        'pairing', jsonb_build_object(
            'id', pairing_row.id,
            'workspace_id', pairing_row.workspace_id,
            'owner_user_id', pairing_row.owner_user_id,
            'label', pairing_row.label,
            'scopes', to_jsonb(pairing_row.scopes),
            'credential_ttl_seconds', pairing_row.credential_ttl_seconds,
            'expires_at', pairing_row.expires_at,
            'created_at', pairing_row.created_at
        )
    );
END $$;

-- Consume a single-use pairing token atomically and issue a scoped, expiring runtime credential.
CREATE FUNCTION rm.group_pair_runtime(
    p_pairing_token_sha256 text,
    p_credential_token_sha256 text,
    p_hostname text DEFAULT '',
    p_capabilities jsonb DEFAULT '{}'::jsonb,
    p_max_concurrency integer DEFAULT 1,
    p_heartbeat_interval_seconds integer DEFAULT 15
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    pr record;
    mem record;
    rt record;
    cred record;
BEGIN
    SELECT * INTO pr FROM group_runtime_pairings WHERE token_sha256 = p_pairing_token_sha256 FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'pairing.not_found', 'message', 'Pairing token not found.');
    END IF;
    IF pr.revoked_at IS NOT NULL THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'pairing.revoked', 'message', 'Pairing token was revoked.');
    END IF;
    IF pr.consumed_at IS NOT NULL THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'pairing.consumed',
            'message', 'Pairing token has already been used.');
    END IF;
    IF pr.expires_at <= clock_timestamp() THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'pairing.expired', 'message', 'Pairing token has expired.');
    END IF;

    SELECT m.role, m.revoked_at INTO mem
    FROM group_memberships m
    JOIN group_users u ON u.id = m.user_id
    WHERE m.workspace_id = pr.workspace_id AND m.user_id = pr.owner_user_id AND u.disabled_at IS NULL;

    IF NOT FOUND OR mem.revoked_at IS NOT NULL OR mem.role NOT IN ('owner', 'admin', 'member') THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'membership.denied',
            'message', 'Pairing owner is no longer an active workspace contributor.');
    END IF;

    INSERT INTO group_runtimes (
        workspace_id, owner_user_id, label, hostname, capabilities,
        max_concurrency, heartbeat_interval_seconds, status, last_heartbeat_at
    ) VALUES (
        pr.workspace_id, pr.owner_user_id, pr.label, coalesce(p_hostname, ''), coalesce(p_capabilities, '{}'::jsonb),
        greatest(1, least(64, coalesce(p_max_concurrency, 1))),
        greatest(1, least(300, coalesce(p_heartbeat_interval_seconds, 15))),
        'online', clock_timestamp()
    )
    RETURNING id, workspace_id, owner_user_id, label, hostname, capabilities,
              max_concurrency, active_leases, heartbeat_interval_seconds, status, last_heartbeat_at
      INTO rt;

    INSERT INTO group_runtime_credentials (
        workspace_id, runtime_id, owner_user_id, token_sha256, scopes, expires_at
    ) VALUES (
        pr.workspace_id, rt.id, pr.owner_user_id, p_credential_token_sha256, pr.scopes,
        clock_timestamp() + make_interval(secs => pr.credential_ttl_seconds)
    )
    RETURNING id, scopes, expires_at, created_at INTO cred;

    UPDATE group_runtime_pairings
       SET consumed_at = clock_timestamp(), consumed_runtime_id = rt.id
     WHERE id = pr.id;

    INSERT INTO group_auth_audit_events (workspace_id, actor_user_id, target_user_id, event_type, detail)
    VALUES (
        pr.workspace_id, pr.owner_user_id, pr.owner_user_id, 'runtime.paired',
        jsonb_build_object('runtime_id', rt.id, 'label', rt.label, 'scopes', to_jsonb(cred.scopes), 'credential_id', cred.id)
    );

    RETURN jsonb_build_object(
        'ok', true,
        'runtime', jsonb_build_object(
            'id', rt.id,
            'workspace_id', rt.workspace_id,
            'owner_user_id', rt.owner_user_id,
            'label', rt.label,
            'hostname', rt.hostname,
            'capabilities', rt.capabilities,
            'max_concurrency', rt.max_concurrency,
            'active_leases', rt.active_leases,
            'heartbeat_interval_seconds', rt.heartbeat_interval_seconds,
            'status', rt.status,
            'last_heartbeat_at', rt.last_heartbeat_at
        ),
        'credential', jsonb_build_object(
            'id', cred.id,
            'scopes', to_jsonb(cred.scopes),
            'expires_at', cred.expires_at,
            'created_at', cred.created_at
        )
    );
END $$;

-- Update advertised runtime capabilities and concurrency (requires 'register' scope).
CREATE FUNCTION rm.group_runtime_register(
    p_runtime_token_sha256 text,
    p_capabilities jsonb,
    p_max_concurrency integer DEFAULT 1,
    p_hostname text DEFAULT NULL,
    p_heartbeat_interval_seconds integer DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    rt record;
BEGIN
    SELECT * INTO auth FROM group_resolve_runtime_credential(p_runtime_token_sha256, 'register');
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    UPDATE group_runtimes
       SET capabilities = coalesce(p_capabilities, '{}'::jsonb),
           max_concurrency = greatest(1, least(64, coalesce(p_max_concurrency, max_concurrency))),
           hostname = coalesce(p_hostname, hostname),
           heartbeat_interval_seconds = greatest(1, least(300, coalesce(p_heartbeat_interval_seconds, heartbeat_interval_seconds))),
           status = CASE WHEN active_leases >= greatest(1, least(64, coalesce(p_max_concurrency, max_concurrency)))
                         THEN 'busy' ELSE 'online' END,
           last_heartbeat_at = clock_timestamp()
     WHERE workspace_id = auth.workspace_id AND id = auth.runtime_id
     RETURNING id, workspace_id, owner_user_id, label, hostname, capabilities,
               max_concurrency, active_leases, heartbeat_interval_seconds, status, last_heartbeat_at
      INTO rt;

    UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;

    RETURN jsonb_build_object(
        'ok', true,
        'runtime', jsonb_build_object(
            'id', rt.id,
            'workspace_id', rt.workspace_id,
            'owner_user_id', rt.owner_user_id,
            'label', rt.label,
            'hostname', rt.hostname,
            'capabilities', rt.capabilities,
            'max_concurrency', rt.max_concurrency,
            'active_leases', rt.active_leases,
            'heartbeat_interval_seconds', rt.heartbeat_interval_seconds,
            'status', rt.status,
            'last_heartbeat_at', rt.last_heartbeat_at
        )
    );
END $$;

-- Record a runtime heartbeat and optional capability/load update (requires 'heartbeat' scope).
CREATE FUNCTION rm.group_runtime_heartbeat(
    p_runtime_token_sha256 text,
    p_capabilities jsonb DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    rt record;
BEGIN
    SELECT * INTO auth FROM group_resolve_runtime_credential(p_runtime_token_sha256, 'heartbeat');
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    UPDATE group_runtimes
       SET capabilities = coalesce(p_capabilities, capabilities),
           status = CASE WHEN active_leases >= max_concurrency THEN 'busy' ELSE 'online' END,
           last_heartbeat_at = clock_timestamp()
     WHERE workspace_id = auth.workspace_id AND id = auth.runtime_id
     RETURNING id, workspace_id, status, active_leases, max_concurrency, last_heartbeat_at, capabilities
      INTO rt;

    UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;

    RETURN jsonb_build_object(
        'ok', true,
        'runtime', jsonb_build_object(
            'id', rt.id,
            'workspace_id', rt.workspace_id,
            'status', rt.status,
            'active_leases', rt.active_leases,
            'max_concurrency', rt.max_concurrency,
            'last_heartbeat_at', rt.last_heartbeat_at,
            'capabilities', rt.capabilities
        )
    );
END $$;

-- Reclaim expired leases in one workspace according to each task's retry policy.
CREATE FUNCTION rm.group_reclaim_expired_runtime_leases(p_workspace_id uuid)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    t record;
    reclaimed integer := 0;
BEGIN
    FOR t IN
        SELECT id, active_lease_id, active_runtime_id, attempt_count, max_attempts
        FROM group_runtime_tasks
        WHERE workspace_id = p_workspace_id
          AND status = 'leased'
          AND active_lease_until <= clock_timestamp()
        FOR UPDATE SKIP LOCKED
    LOOP
        IF t.active_lease_id IS NOT NULL THEN
            UPDATE group_runtime_attempts
               SET status = 'expired',
                   failure_reason = coalesce(failure_reason, 'Lease expired before completion.')
             WHERE id = t.active_lease_id AND status IN ('leased', 'uploaded');
        END IF;

        IF t.active_runtime_id IS NOT NULL THEN
            UPDATE group_runtimes
               SET active_leases = greatest(0, active_leases - 1),
                   status = CASE WHEN revoked_at IS NOT NULL THEN 'revoked'
                                 WHEN greatest(0, active_leases - 1) >= max_concurrency THEN 'busy'
                                 ELSE 'online' END
             WHERE workspace_id = p_workspace_id AND id = t.active_runtime_id;
        END IF;

        UPDATE group_runtime_tasks
           SET status = CASE WHEN attempt_count < max_attempts THEN 'queued' ELSE 'failed' END,
               active_lease_id = NULL,
               active_runtime_id = NULL,
               active_lease_until = NULL
         WHERE id = t.id;

        reclaimed := reclaimed + 1;
    END LOOP;
    RETURN reclaimed;
END $$;

-- Immediately revoke a runtime, its credentials, and supersede any in-flight leases.
CREATE FUNCTION rm.group_revoke_runtime(
    p_session_token_sha256 text,
    p_workspace_id uuid,
    p_runtime_id uuid,
    p_reason text DEFAULT 'Runtime revoked.'
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    rt record;
    t record;
    released_tasks integer := 0;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT * INTO rt FROM group_runtimes
    WHERE workspace_id = p_workspace_id AND id = p_runtime_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'runtime.not_found', 'message', 'Runtime not found.');
    END IF;
    IF auth.membership_role NOT IN ('owner', 'admin') AND rt.owner_user_id <> auth.user_id THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Only the runtime owner or a workspace owner/admin may revoke this runtime.');
    END IF;

    UPDATE group_runtimes
       SET status = 'revoked',
           revoked_at = coalesce(revoked_at, clock_timestamp()),
           revoked_by = coalesce(revoked_by, auth.user_id),
           revocation_reason = coalesce(revocation_reason, btrim(p_reason)),
           active_leases = 0
     WHERE id = rt.id;

    UPDATE group_runtime_credentials
       SET revoked_at = coalesce(revoked_at, clock_timestamp()),
           revoked_by = coalesce(revoked_by, auth.user_id),
           revocation_reason = coalesce(revocation_reason, btrim(p_reason))
     WHERE runtime_id = rt.id AND revoked_at IS NULL;

    FOR t IN
        SELECT id, active_lease_id, attempt_count, max_attempts
        FROM group_runtime_tasks
        WHERE workspace_id = p_workspace_id AND status = 'leased' AND active_runtime_id = rt.id
        FOR UPDATE
    LOOP
        IF t.active_lease_id IS NOT NULL THEN
            UPDATE group_runtime_attempts
               SET status = 'superseded',
                   failure_reason = 'Runtime was revoked before completion.'
             WHERE id = t.active_lease_id AND status IN ('leased', 'uploaded');
        END IF;
        UPDATE group_runtime_tasks
           SET status = CASE WHEN attempt_count < max_attempts THEN 'queued' ELSE 'failed' END,
               active_lease_id = NULL,
               active_runtime_id = NULL,
               active_lease_until = NULL
         WHERE id = t.id;
        released_tasks := released_tasks + 1;
    END LOOP;

    INSERT INTO group_auth_audit_events (workspace_id, actor_user_id, target_user_id, event_type, detail)
    VALUES (
        p_workspace_id, auth.user_id, rt.owner_user_id, 'runtime.revoked',
        jsonb_build_object('runtime_id', rt.id, 'reason', btrim(p_reason), 'released_tasks', released_tasks)
    );

    RETURN jsonb_build_object('ok', true, 'runtime_id', rt.id, 'released_tasks', released_tasks);
END $$;

-- Queue a scoped work task linked to a reviewable Work item and approved immutable input.
CREATE FUNCTION rm.group_create_runtime_task(
    p_session_token_sha256 text,
    p_workspace_id uuid,
    p_work_item_id uuid,
    p_claim_id uuid,
    p_task_kind text,
    p_required_capabilities jsonb,
    p_input_scope jsonb,
    p_input_sha256 text,
    p_audience text DEFAULT 'workspace',
    p_max_attempts integer DEFAULT 2,
    p_lease_seconds integer DEFAULT 60
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    wk record;
    t record;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;
    IF auth.membership_role NOT IN ('owner', 'admin', 'member') THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'permission.denied',
            'message', 'Viewers cannot queue runtime tasks.');
    END IF;

    PERFORM set_config('rm.ctx_workspace_id', p_workspace_id::text, true);
    PERFORM set_config('rm.ctx_token_sha256', p_session_token_sha256, true);
    PERFORM set_config('rm.ctx_user_id', auth.user_id::text, true);
    PERFORM set_config('rm.ctx_role', auth.membership_role, true);
    PERFORM set_config('rm.ctx_session_id', auth.session_id::text, true);

    SELECT id, claim_id, audience, author_user_id INTO wk
    FROM group_work_items
    WHERE workspace_id = p_workspace_id AND id = p_work_item_id;

    IF NOT FOUND OR NOT rm.rls_can_view(p_workspace_id, wk.audience, wk.author_user_id) THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'resource.not_found',
            'message', 'Work item is unavailable in this workspace.');
    END IF;

    INSERT INTO group_runtime_tasks (
        workspace_id, work_item_id, claim_id, task_kind, required_capabilities,
        input_scope, input_sha256, audience, author_user_id, max_attempts, lease_seconds
    ) VALUES (
        p_workspace_id, p_work_item_id, coalesce(p_claim_id, wk.claim_id), p_task_kind,
        coalesce(p_required_capabilities, '{}'::jsonb), p_input_scope, p_input_sha256,
        p_audience, auth.user_id, p_max_attempts, p_lease_seconds
    )
    RETURNING id, workspace_id, work_item_id, claim_id, task_kind, required_capabilities,
              input_sha256, audience, author_user_id, status, max_attempts, attempt_count,
              lease_seconds, created_at
      INTO t;

    PERFORM rm.group_append_resource_event(
        p_workspace_id, 'runtime_task.created', 'runtime_task', t.id, t.audience, auth.user_id,
        jsonb_build_object('work_item_id', t.work_item_id, 'task_kind', t.task_kind, 'input_sha256', t.input_sha256)
    );

    RETURN jsonb_build_object(
        'ok', true,
        'task', jsonb_build_object(
            'id', t.id,
            'workspace_id', t.workspace_id,
            'work_item_id', t.work_item_id,
            'claim_id', t.claim_id,
            'task_kind', t.task_kind,
            'required_capabilities', t.required_capabilities,
            'input_sha256', t.input_sha256,
            'audience', t.audience,
            'author_user_id', t.author_user_id,
            'status', t.status,
            'max_attempts', t.max_attempts,
            'attempt_count', t.attempt_count,
            'lease_seconds', t.lease_seconds,
            'created_at', t.created_at
        )
    );
END $$;

-- Atomically lease one eligible queued task for an authorized runtime (requires 'lease' scope).
CREATE FUNCTION rm.group_lease_runtime_task(
    p_runtime_token_sha256 text,
    p_lease_seconds_override integer DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    rt record;
    t record;
    att record;
    eff_lease_seconds integer;
    next_gen integer;
    lease_deadline timestamptz;
BEGIN
    SELECT * INTO auth FROM group_resolve_runtime_credential(p_runtime_token_sha256, 'lease');
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    PERFORM rm.group_reclaim_expired_runtime_leases(auth.workspace_id);

    SELECT * INTO rt FROM group_runtimes
    WHERE workspace_id = auth.workspace_id AND id = auth.runtime_id FOR UPDATE;
    IF rt.revoked_at IS NOT NULL THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'runtime.revoked', 'message', 'Runtime has been revoked.');
    END IF;
    IF rt.active_leases >= rt.max_concurrency THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'runtime.at_capacity',
            'message', 'Runtime has reached its advertised max_concurrency.');
    END IF;

    SELECT * INTO t
    FROM group_runtime_tasks
    WHERE workspace_id = auth.workspace_id
      AND status = 'queued'
      AND attempt_count < max_attempts
      AND rm.group_runtime_capabilities_match(rt.capabilities, required_capabilities)
    ORDER BY created_at ASC, id ASC
    LIMIT 1
    FOR UPDATE SKIP LOCKED;

    IF NOT FOUND THEN
        UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;
        UPDATE group_runtimes SET last_heartbeat_at = clock_timestamp() WHERE id = rt.id;
        RETURN jsonb_build_object('ok', true, 'leased', false);
    END IF;

    UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;

    eff_lease_seconds := coalesce(p_lease_seconds_override, t.lease_seconds);
    IF eff_lease_seconds < 1 OR eff_lease_seconds > 3600 THEN
        eff_lease_seconds := t.lease_seconds;
    END IF;
    next_gen := t.active_lease_generation + 1;
    lease_deadline := clock_timestamp() + make_interval(secs => eff_lease_seconds);

    INSERT INTO group_runtime_attempts (
        workspace_id, task_id, runtime_id, lease_generation, status, lease_until
    ) VALUES (
        auth.workspace_id, t.id, rt.id, next_gen, 'leased', lease_deadline
    )
    RETURNING id, task_id, runtime_id, lease_generation, status, leased_at, lease_until INTO att;

    UPDATE group_runtime_tasks
       SET status = 'leased',
           attempt_count = attempt_count + 1,
           active_lease_generation = next_gen,
           active_lease_id = att.id,
           active_runtime_id = rt.id,
           active_lease_until = lease_deadline
     WHERE id = t.id;

    UPDATE group_runtimes
       SET active_leases = active_leases + 1,
           status = CASE WHEN active_leases + 1 >= max_concurrency THEN 'busy' ELSE 'online' END,
           last_heartbeat_at = clock_timestamp()
     WHERE id = rt.id;

    RETURN jsonb_build_object(
        'ok', true,
        'leased', true,
        'attempt', jsonb_build_object(
            'id', att.id,
            'task_id', att.task_id,
            'runtime_id', att.runtime_id,
            'lease_generation', att.lease_generation,
            'status', att.status,
            'leased_at', att.leased_at,
            'lease_until', att.lease_until
        ),
        'task', jsonb_build_object(
            'id', t.id,
            'workspace_id', t.workspace_id,
            'work_item_id', t.work_item_id,
            'claim_id', t.claim_id,
            'task_kind', t.task_kind,
            'required_capabilities', t.required_capabilities,
            'input_scope', t.input_scope,
            'input_sha256', t.input_sha256,
            'max_attempts', t.max_attempts,
            'attempt_count', t.attempt_count + 1
        )
    );
END $$;

-- Upload verified output artifact & receipt for an active lease attempt (requires 'upload' scope).
CREATE FUNCTION rm.group_upload_runtime_result(
    p_runtime_token_sha256 text,
    p_attempt_id uuid,
    p_lease_generation integer,
    p_filename text,
    p_media_type text,
    p_output_sha256 text,
    p_output_bytes bytea,
    p_receipt jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    att record;
    t record;
BEGIN
    SELECT * INTO auth FROM group_resolve_runtime_credential(p_runtime_token_sha256, 'upload');
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT * INTO att FROM group_runtime_attempts
    WHERE workspace_id = auth.workspace_id AND id = p_attempt_id FOR UPDATE;
    IF NOT FOUND OR att.runtime_id <> auth.runtime_id THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'lease.stale',
            'message', 'Lease attempt does not belong to this runtime.');
    END IF;

    SELECT * INTO t FROM group_runtime_tasks
    WHERE workspace_id = auth.workspace_id AND id = att.task_id FOR UPDATE;
    IF t.status <> 'leased'
       OR t.active_lease_id IS DISTINCT FROM att.id
       OR t.active_lease_generation <> p_lease_generation
       OR att.lease_generation <> p_lease_generation
       OR att.status NOT IN ('leased', 'uploaded')
       OR att.lease_until <= clock_timestamp() THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'lease.stale',
            'message', 'Lease has expired or been superseded by a newer attempt.');
    END IF;

    UPDATE group_runtime_attempts
       SET status = 'uploaded',
           uploaded_at = clock_timestamp(),
           output_filename = btrim(p_filename),
           output_media_type = btrim(p_media_type),
           output_sha256 = p_output_sha256,
           output_bytes = p_output_bytes,
           receipt = coalesce(p_receipt, '{}'::jsonb)
     WHERE id = att.id;

    UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;

    RETURN jsonb_build_object(
        'ok', true,
        'attempt_id', att.id,
        'task_id', t.id,
        'lease_generation', att.lease_generation,
        'output_sha256', p_output_sha256
    );
END $$;

-- Finalize an active uploaded attempt exactly once, persisting the shared attachment linked to the Work item.
CREATE FUNCTION rm.group_complete_runtime_attempt(
    p_runtime_token_sha256 text,
    p_attempt_id uuid,
    p_lease_generation integer,
    p_result_sha256 text,
    p_receipt jsonb DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    auth record;
    att record;
    t record;
    att_id uuid;
    final_receipt jsonb;
BEGIN
    SELECT * INTO auth FROM group_resolve_runtime_credential(p_runtime_token_sha256, 'complete');
    IF NOT auth.ok THEN
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    SELECT * INTO att FROM group_runtime_attempts
    WHERE workspace_id = auth.workspace_id AND id = p_attempt_id FOR UPDATE;
    IF NOT FOUND OR att.runtime_id <> auth.runtime_id THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'lease.stale',
            'message', 'Lease attempt does not belong to this runtime.');
    END IF;

    SELECT * INTO t FROM group_runtime_tasks
    WHERE workspace_id = auth.workspace_id AND id = att.task_id FOR UPDATE;
    IF t.status = 'completed' THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'lease.stale',
            'message', 'Task was already completed by another attempt.');
    END IF;
    IF t.status <> 'leased'
       OR t.active_lease_id IS DISTINCT FROM att.id
       OR t.active_lease_generation <> p_lease_generation
       OR att.lease_generation <> p_lease_generation
       OR att.lease_until <= clock_timestamp() THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'lease.stale',
            'message', 'Lease has expired or been superseded.');
    END IF;
    IF att.status <> 'uploaded' OR att.output_bytes IS NULL OR att.output_sha256 IS DISTINCT FROM p_result_sha256 THEN
        RETURN jsonb_build_object('ok', false, 'error_code', 'upload.missing',
            'message', 'Matching uploaded output is required before completing the attempt.');
    END IF;

    -- Set verified transaction-local runtime RLS context so FORCE RLS on group_attachments & events passes.
    PERFORM set_config('rm.ctx_workspace_id', auth.workspace_id::text, true);
    PERFORM set_config('rm.ctx_runtime_token_sha256', p_runtime_token_sha256, true);

    INSERT INTO group_attachments (
        workspace_id, claim_id, filename, media_type, content_sha256,
        byte_size, content_bytes, audience, author_user_id
    ) VALUES (
        auth.workspace_id, t.claim_id, att.output_filename, att.output_media_type, att.output_sha256,
        octet_length(att.output_bytes), att.output_bytes, t.audience, auth.owner_user_id
    )
    RETURNING id INTO att_id;

    final_receipt := coalesce(p_receipt, att.receipt, '{}'::jsonb);

    UPDATE group_runtime_attempts
       SET status = 'completed',
           completed_at = clock_timestamp(),
           result_attachment_id = att_id,
           receipt = final_receipt
     WHERE id = att.id;

    UPDATE group_runtime_tasks
       SET status = 'completed',
           active_lease_id = NULL,
           active_runtime_id = NULL,
           active_lease_until = NULL,
           completed_attempt_id = att.id,
           result_attachment_id = att_id,
           result_sha256 = p_result_sha256,
           result_receipt = final_receipt,
           completed_at = clock_timestamp()
     WHERE id = t.id;

    UPDATE group_runtimes
       SET active_leases = greatest(0, active_leases - 1),
           status = CASE WHEN revoked_at IS NOT NULL THEN 'revoked'
                         WHEN greatest(0, active_leases - 1) >= max_concurrency THEN 'busy'
                         ELSE 'online' END,
           last_heartbeat_at = clock_timestamp()
     WHERE id = auth.runtime_id;

    UPDATE group_runtime_credentials SET last_used_at = clock_timestamp() WHERE id = auth.credential_id;

    PERFORM rm.group_append_resource_event(
        auth.workspace_id, 'runtime_task.completed', 'runtime_task', t.id, t.audience, auth.owner_user_id,
        jsonb_build_object(
            'work_item_id', t.work_item_id,
            'claim_id', t.claim_id,
            'attempt_id', att.id,
            'lease_generation', att.lease_generation,
            'runtime_id', auth.runtime_id,
            'result_attachment_id', att_id,
            'result_sha256', p_result_sha256
        )
    );

    RETURN jsonb_build_object(
        'ok', true,
        'task_id', t.id,
        'work_item_id', t.work_item_id,
        'attempt_id', att.id,
        'lease_generation', att.lease_generation,
        'result_attachment_id', att_id,
        'result_sha256', p_result_sha256,
        'receipt', final_receipt
    );
END $$;

-- ENABLE and FORCE Row-Level Security on EVERY new runtime table.
ALTER TABLE rm.group_runtime_pairings ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_pairings FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtimes ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtimes FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_credentials FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_tasks FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_runtime_attempts FORCE ROW LEVEL SECURITY;

CREATE POLICY group_runtime_pairings_select ON rm.group_runtime_pairings FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, 'reviewers', owner_user_id)
    );

CREATE POLICY group_runtimes_select ON rm.group_runtimes FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, 'workspace', owner_user_id)
    );

CREATE POLICY group_runtime_creds_select ON rm.group_runtime_credentials FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, 'reviewers', owner_user_id)
    );

CREATE POLICY group_runtime_tasks_select ON rm.group_runtime_tasks FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, audience, author_user_id)
    );

CREATE POLICY group_runtime_attempts_select ON rm.group_runtime_attempts FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND EXISTS (
            SELECT 1 FROM rm.group_runtime_tasks t
            WHERE t.workspace_id = group_runtime_attempts.workspace_id
              AND t.id = group_runtime_attempts.task_id
              AND rm.rls_can_view(t.workspace_id, t.audience, t.author_user_id)
        )
    );

-- Application-role grants (SELECT under FORCE RLS; mutations go through atomic SECURITY DEFINER RPCs).
REVOKE ALL ON
    rm.group_runtime_pairings, rm.group_runtimes, rm.group_runtime_credentials,
    rm.group_runtime_tasks, rm.group_runtime_attempts
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT SELECT ON
    rm.group_runtime_pairings, rm.group_runtimes, rm.group_runtime_credentials,
    rm.group_runtime_tasks, rm.group_runtime_attempts
TO rm_human;

-- Event-coverage triggers for every new table (test_workspace_event_coverage.py).
CREATE CONSTRAINT TRIGGER publish_group_runtime_pairings AFTER INSERT OR UPDATE ON rm.group_runtime_pairings
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_runtimes AFTER INSERT OR UPDATE ON rm.group_runtimes
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_runtime_credentials AFTER INSERT OR UPDATE ON rm.group_runtime_credentials
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_runtime_tasks AFTER INSERT OR UPDATE ON rm.group_runtime_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_runtime_attempts AFTER INSERT OR UPDATE ON rm.group_runtime_attempts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();

REVOKE ALL ON FUNCTION
    rm.rls_workspace_user_label(uuid,uuid),
    rm.group_resolve_runtime_credential(text,text),
    rm.group_runtime_capabilities_match(jsonb,jsonb),
    rm.group_create_runtime_pairing(text,uuid,text,text,text[],integer,integer),
    rm.group_pair_runtime(text,text,text,jsonb,integer,integer),
    rm.group_runtime_register(text,jsonb,integer,text,integer),
    rm.group_runtime_heartbeat(text,jsonb),
    rm.group_reclaim_expired_runtime_leases(uuid),
    rm.group_revoke_runtime(text,uuid,uuid,text),
    rm.group_create_runtime_task(text,uuid,uuid,uuid,text,jsonb,jsonb,text,text,integer,integer),
    rm.group_lease_runtime_task(text,integer),
    rm.group_upload_runtime_result(text,uuid,integer,text,text,text,bytea,jsonb),
    rm.group_complete_runtime_attempt(text,uuid,integer,text,jsonb)
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.rls_workspace_user_label(uuid,uuid),
    rm.group_resolve_runtime_credential(text,text),
    rm.group_runtime_capabilities_match(jsonb,jsonb),
    rm.group_create_runtime_pairing(text,uuid,text,text,text[],integer,integer),
    rm.group_pair_runtime(text,text,text,jsonb,integer,integer),
    rm.group_runtime_register(text,jsonb,integer,text,integer),
    rm.group_runtime_heartbeat(text,jsonb),
    rm.group_reclaim_expired_runtime_leases(uuid),
    rm.group_revoke_runtime(text,uuid,uuid,text),
    rm.group_create_runtime_task(text,uuid,uuid,uuid,text,jsonb,jsonb,text,text,integer,integer),
    rm.group_lease_runtime_task(text,integer),
    rm.group_upload_runtime_result(text,uuid,integer,text,text,text,bytea,jsonb),
    rm.group_complete_runtime_attempt(text,uuid,integer,text,jsonb)
TO rm_human;
