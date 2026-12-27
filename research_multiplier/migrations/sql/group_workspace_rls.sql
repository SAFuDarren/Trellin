-- SPDX-License-Identifier: Apache-2.0
-- Forced Row-Level Security (RLS), transaction-local verified workspace context (SET LOCAL),
-- role + audience permission enforcement (view / contribute / review), workspace-scoped
-- protected resources, and read-only single-project import provenance (#451, P3.1/P3.4).

-- Transaction-local verified session helper called by RLS policies on every row access.
-- Even if a caller executes raw SET LOCAL on rm.ctx_workspace_id directly, this SECURITY DEFINER
-- helper re-verifies rm.ctx_token_sha256 against active unrevoked group_sessions and group_memberships.
CREATE FUNCTION rm.rls_active_context(target_workspace uuid)
RETURNS TABLE (user_id uuid, role text, session_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT s.user_id, m.role, s.id
    FROM group_sessions s
    JOIN group_users u ON u.id = s.user_id
    JOIN group_memberships m
      ON m.workspace_id = target_workspace AND m.user_id = s.user_id
    WHERE nullif(current_setting('rm.ctx_workspace_id', true), '') = target_workspace::text
      AND nullif(current_setting('rm.ctx_token_sha256', true), '') = s.token_sha256
      AND s.revoked_at IS NULL
      AND s.expires_at > clock_timestamp()
      AND u.disabled_at IS NULL
      AND m.revoked_at IS NULL
      AND (s.workspace_id IS NULL OR s.workspace_id = target_workspace)
    LIMIT 1
$$;

CREATE FUNCTION rm.rls_can_view(target_workspace uuid, row_audience text, row_author uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM rls_active_context(target_workspace) ctx
        WHERE row_audience = 'workspace'
           OR (row_audience = 'reviewers' AND (ctx.role IN ('owner', 'admin') OR ctx.user_id = row_author))
           OR (row_audience = 'private' AND (ctx.role = 'owner' OR ctx.user_id = row_author))
    )
$$;

CREATE FUNCTION rm.rls_can_contribute(target_workspace uuid, row_audience text, row_author uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM rls_active_context(target_workspace) ctx
        WHERE ctx.role IN ('owner', 'admin', 'member')
          AND row_author IS NOT DISTINCT FROM ctx.user_id
          AND row_audience IN ('workspace', 'private', 'reviewers')
    )
$$;

CREATE FUNCTION rm.rls_can_review(target_workspace uuid, row_reviewer uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM rls_active_context(target_workspace) ctx
        WHERE ctx.role IN ('owner', 'admin')
          AND row_reviewer IS NOT DISTINCT FROM ctx.user_id
    )
$$;

-- Sets transaction-local (SET LOCAL) context after validating the live session and membership.
-- Context automatically clears at COMMIT or ROLLBACK, preventing pool cross-request leakage.
CREATE FUNCTION rm.group_enter_workspace_context(
    p_session_token_sha256 text,
    p_workspace_id uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE auth record;
BEGIN
    SELECT * INTO auth FROM group_resolve_active_session(p_session_token_sha256, p_workspace_id);
    IF NOT auth.ok THEN
        -- Clear any stale transaction-local settings defensively.
        PERFORM set_config('rm.ctx_workspace_id', '', true);
        PERFORM set_config('rm.ctx_token_sha256', '', true);
        PERFORM set_config('rm.ctx_user_id', '', true);
        PERFORM set_config('rm.ctx_role', '', true);
        PERFORM set_config('rm.ctx_session_id', '', true);
        RETURN jsonb_build_object('ok', false, 'error_code', auth.error_code, 'message', auth.error_message);
    END IF;

    PERFORM set_config('rm.ctx_workspace_id', p_workspace_id::text, true);
    PERFORM set_config('rm.ctx_token_sha256', p_session_token_sha256, true);
    PERFORM set_config('rm.ctx_user_id', auth.user_id::text, true);
    PERFORM set_config('rm.ctx_role', auth.membership_role, true);
    PERFORM set_config('rm.ctx_session_id', auth.session_id::text, true);

    RETURN jsonb_build_object(
        'ok', true,
        'workspace_id', p_workspace_id,
        'user_id', auth.user_id,
        'role', auth.membership_role,
        'session_id', auth.session_id
    );
END $$;

-- 1. Workspace-scoped claims
CREATE TABLE rm.group_claims (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    source_claim_id uuid,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    domain text NOT NULL CHECK (length(btrim(domain)) BETWEEN 1 AND 80),
    statement text NOT NULL CHECK (length(btrim(statement)) BETWEEN 1 AND 8000),
    contract_sha256 rm.sha256_hex NOT NULL,
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'proved', 'refuted', 'needs_recheck', 'archived')),
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    author_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, id)
);
CREATE INDEX group_claims_ws_page ON rm.group_claims (workspace_id, created_at DESC, id DESC);
CREATE INDEX group_claims_ws_status ON rm.group_claims (workspace_id, status, id);

-- 2. Workspace-scoped proof dependencies (graph edges)
CREATE TABLE rm.group_proof_dependencies (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    source_claim_id uuid NOT NULL,
    target_claim_id uuid,
    dependency_key text NOT NULL CHECK (length(btrim(dependency_key)) BETWEEN 1 AND 160),
    dependency_sha256 rm.sha256_hex NOT NULL,
    relation text NOT NULL CHECK (relation IN ('basis_premise', 'depends_on', 'lemma_use', 'reduction')),
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    author_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (workspace_id, source_claim_id) REFERENCES rm.group_claims(workspace_id, id),
    FOREIGN KEY (workspace_id, target_claim_id) REFERENCES rm.group_claims(workspace_id, id)
);
CREATE INDEX group_proof_deps_ws_source ON rm.group_proof_dependencies (workspace_id, source_claim_id, id);

-- 3. Workspace-scoped immutable attachments / evidence blobs
CREATE TABLE rm.group_attachments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    claim_id uuid,
    filename text NOT NULL CHECK (length(btrim(filename)) BETWEEN 1 AND 255),
    media_type text NOT NULL CHECK (length(btrim(media_type)) BETWEEN 1 AND 128),
    content_sha256 rm.sha256_hex NOT NULL,
    byte_size integer NOT NULL CHECK (byte_size >= 0),
    content_bytes bytea NOT NULL,
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    author_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (workspace_id, claim_id) REFERENCES rm.group_claims(workspace_id, id)
);
CREATE INDEX group_attachments_ws_claim ON rm.group_attachments (workspace_id, claim_id, created_at DESC, id);
CREATE TRIGGER group_attachments_append_only BEFORE UPDATE OR DELETE ON rm.group_attachments
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

-- 4. Workspace-scoped research Work items
CREATE TABLE rm.group_work_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    claim_id uuid,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    question text NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 6000),
    deliverable text NOT NULL CHECK (length(btrim(deliverable)) BETWEEN 1 AND 2000),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'completed', 'cancelled')),
    spec_sha256 rm.sha256_hex NOT NULL,
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    author_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, claim_id) REFERENCES rm.group_claims(workspace_id, id)
);
CREATE INDEX group_work_items_ws_page ON rm.group_work_items (workspace_id, created_at DESC, id DESC);

-- 5. Workspace-scoped append-only reviews (owner/admin ONLY)
CREATE TABLE rm.group_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    claim_id uuid NOT NULL,
    work_item_id uuid,
    decision text NOT NULL CHECK (decision IN ('approve', 'return')),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 2000),
    evidence_sha256 rm.sha256_hex NOT NULL,
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    reviewer_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (workspace_id, claim_id) REFERENCES rm.group_claims(workspace_id, id),
    FOREIGN KEY (workspace_id, work_item_id) REFERENCES rm.group_work_items(workspace_id, id)
);
CREATE INDEX group_reviews_ws_claim ON rm.group_reviews (workspace_id, claim_id, decided_at DESC, id);
CREATE TRIGGER group_reviews_append_only BEFORE UPDATE OR DELETE ON rm.group_reviews
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

-- 6. Workspace-scoped append-only event stream
CREATE TABLE rm.group_workspace_event_heads (
    workspace_id uuid PRIMARY KEY REFERENCES rm.group_workspaces(id),
    last_seq bigint NOT NULL DEFAULT 0 CHECK (last_seq >= 0)
);

CREATE TABLE rm.group_workspace_events (
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    seq bigint NOT NULL CHECK (seq > 0),
    event_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    event_type text NOT NULL CHECK (length(btrim(event_type)) BETWEEN 1 AND 80),
    resource_kind text NOT NULL CHECK (resource_kind IN ('claim', 'dependency', 'attachment', 'work', 'review', 'import')),
    resource_id uuid NOT NULL,
    audience text NOT NULL DEFAULT 'workspace' CHECK (audience IN ('workspace', 'private', 'reviewers')),
    actor_user_id uuid NOT NULL REFERENCES rm.group_users(id),
    detail jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(detail) = 'object'),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, seq)
);
CREATE INDEX group_workspace_events_ws_seq ON rm.group_workspace_events (workspace_id, seq DESC);
CREATE TRIGGER group_workspace_events_append_only BEFORE UPDATE OR DELETE ON rm.group_workspace_events
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

-- 7. Workspace-scoped append-only single-project import provenance records
CREATE TABLE rm.group_workspace_imports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES rm.group_workspaces(id),
    source_database_id uuid NOT NULL,
    source_workspace_id uuid,
    claim_count integer NOT NULL CHECK (claim_count >= 0),
    dependency_count integer NOT NULL CHECK (dependency_count >= 0),
    attachment_count integer NOT NULL CHECK (attachment_count >= 0),
    review_count integer NOT NULL CHECK (review_count >= 0),
    manifest_sha256 rm.sha256_hex NOT NULL,
    imported_by uuid NOT NULL REFERENCES rm.group_users(id),
    imported_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX group_workspace_imports_ws ON rm.group_workspace_imports (workspace_id, imported_at DESC, id);
CREATE TRIGGER group_workspace_imports_append_only BEFORE UPDATE OR DELETE ON rm.group_workspace_imports
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

-- Helper to emit a workspace-scoped event under the active transaction context.
CREATE FUNCTION rm.group_append_resource_event(
    p_workspace_id uuid,
    p_event_type text,
    p_resource_kind text,
    p_resource_id uuid,
    p_audience text,
    p_actor_user_id uuid,
    p_detail jsonb DEFAULT '{}'::jsonb
) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE next_seq bigint;
BEGIN
    -- Explicit RLS guard so even a superuser-owned SECURITY DEFINER cannot append events without contribute permission.
    IF NOT rm.rls_can_contribute(p_workspace_id, p_audience, p_actor_user_id) THEN
        RAISE EXCEPTION 'Workspace row-level security denied event append for caller role.' USING ERRCODE = '42501';
    END IF;

    INSERT INTO group_workspace_event_heads (workspace_id, last_seq)
    VALUES (p_workspace_id, 1)
    ON CONFLICT (workspace_id) DO UPDATE SET last_seq = group_workspace_event_heads.last_seq + 1
    RETURNING last_seq INTO next_seq;

    INSERT INTO group_workspace_events (
        workspace_id, seq, event_type, resource_kind, resource_id, audience, actor_user_id, detail
    ) VALUES (
        p_workspace_id, next_seq, p_event_type, p_resource_kind, p_resource_id,
        p_audience, p_actor_user_id, coalesce(p_detail, '{}'::jsonb)
    );
    RETURN next_seq;
END $$;

-- ENABLE and FORCE Row-Level Security on EVERY workspace-owned resource table!
ALTER TABLE rm.group_claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_claims FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_proof_dependencies ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_proof_dependencies FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_attachments FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_work_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_work_items FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_reviews FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_workspace_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_workspace_events FORCE ROW LEVEL SECURITY;
ALTER TABLE rm.group_workspace_imports ENABLE ROW LEVEL SECURITY;
ALTER TABLE rm.group_workspace_imports FORCE ROW LEVEL SECURITY;

-- Strict RLS policies on every protected table:
-- Explicit workspace_id equality on the transaction-local setting enables PostgreSQL to push
-- workspace_id into B-tree index scans even on direct SQL queries that omit WHERE workspace_id = ...,
-- while rm.rls_can_view/contribute/review re-verifies the active session token & membership.
CREATE POLICY group_claims_select ON rm.group_claims FOR SELECT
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
CREATE POLICY group_claims_insert ON rm.group_claims FOR INSERT
    WITH CHECK (rm.rls_can_contribute(workspace_id, audience, author_user_id));

CREATE POLICY group_proof_deps_select ON rm.group_proof_dependencies FOR SELECT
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
CREATE POLICY group_proof_deps_insert ON rm.group_proof_dependencies FOR INSERT
    WITH CHECK (rm.rls_can_contribute(workspace_id, audience, author_user_id));

CREATE POLICY group_attachments_select ON rm.group_attachments FOR SELECT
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
CREATE POLICY group_attachments_insert ON rm.group_attachments FOR INSERT
    WITH CHECK (rm.rls_can_contribute(workspace_id, audience, author_user_id));

CREATE POLICY group_work_items_select ON rm.group_work_items FOR SELECT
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
CREATE POLICY group_work_items_insert ON rm.group_work_items FOR INSERT
    WITH CHECK (rm.rls_can_contribute(workspace_id, audience, author_user_id));

CREATE POLICY group_reviews_select ON rm.group_reviews FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, audience, reviewer_user_id)
    );
CREATE POLICY group_reviews_insert ON rm.group_reviews FOR INSERT
    WITH CHECK (rm.rls_can_review(workspace_id, reviewer_user_id));

CREATE POLICY group_workspace_events_select ON rm.group_workspace_events FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, audience, actor_user_id)
    );
CREATE POLICY group_workspace_events_insert ON rm.group_workspace_events FOR INSERT
    WITH CHECK (rm.rls_can_contribute(workspace_id, audience, actor_user_id));

CREATE POLICY group_workspace_imports_select ON rm.group_workspace_imports FOR SELECT
    USING (
        workspace_id = (
            CASE
                WHEN current_setting('rm.ctx_workspace_id', true) ~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                THEN current_setting('rm.ctx_workspace_id', true)::uuid
                ELSE NULL::uuid
            END
        )
        AND rm.rls_can_view(workspace_id, 'reviewers', imported_by)
    );
CREATE POLICY group_workspace_imports_insert ON rm.group_workspace_imports FOR INSERT
    WITH CHECK (rm.rls_can_review(workspace_id, imported_by));

-- Grant direct application-role table privileges so direct SQL, joins, graph queries,
-- and history reads execute under rm_human with PostgreSQL FORCE RLS enforcing every row!
REVOKE ALL ON
    rm.group_claims, rm.group_proof_dependencies, rm.group_attachments, rm.group_work_items,
    rm.group_reviews, rm.group_workspace_event_heads, rm.group_workspace_events, rm.group_workspace_imports
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT SELECT, INSERT ON
    rm.group_claims, rm.group_proof_dependencies, rm.group_attachments, rm.group_work_items,
    rm.group_reviews, rm.group_workspace_imports
TO rm_human;
GRANT SELECT ON rm.group_workspace_events TO rm_human;

-- Workspace event triggers covering every new table for test_workspace_event_coverage.py.
CREATE CONSTRAINT TRIGGER publish_group_claims AFTER INSERT ON rm.group_claims
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_proof_dependencies AFTER INSERT ON rm.group_proof_dependencies
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_attachments AFTER INSERT ON rm.group_attachments
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_work_items AFTER INSERT ON rm.group_work_items
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_reviews AFTER INSERT ON rm.group_reviews
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_workspace_event_heads AFTER INSERT OR UPDATE ON rm.group_workspace_event_heads
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_workspace_events AFTER INSERT ON rm.group_workspace_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();
CREATE CONSTRAINT TRIGGER publish_group_workspace_imports AFTER INSERT ON rm.group_workspace_imports
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_group_auth_event();

REVOKE ALL ON FUNCTION
    rm.rls_active_context(uuid),
    rm.rls_can_view(uuid,text,uuid),
    rm.rls_can_contribute(uuid,text,uuid),
    rm.rls_can_review(uuid,uuid),
    rm.group_enter_workspace_context(text,uuid),
    rm.group_append_resource_event(uuid,text,text,uuid,text,uuid,jsonb)
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.rls_active_context(uuid),
    rm.rls_can_view(uuid,text,uuid),
    rm.rls_can_contribute(uuid,text,uuid),
    rm.rls_can_review(uuid,uuid),
    rm.group_enter_workspace_context(text,uuid),
    rm.group_append_resource_event(uuid,text,text,uuid,text,uuid,jsonb)
TO rm_human;
