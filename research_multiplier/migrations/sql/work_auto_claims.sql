-- Authorization is bound to the original database, workspace and local researcher.
-- A restore retains old rows as history without granting scheduling authority.
CREATE TABLE rm.work_auto_claims (
    id uuid PRIMARY KEY,
    database_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES rm.local_users (id),
    offer_id uuid NOT NULL REFERENCES rm.research_issue_offers (id),
    terms jsonb NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'claimed', 'revoked')),
    run_id uuid UNIQUE REFERENCES rm.squad_runs (id),
    executor_id uuid,
    reason text CHECK (reason IN ('manual_run_present')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((state = 'claimed') = (run_id IS NOT NULL)),
    CHECK ((state = 'claimed') = (executor_id IS NOT NULL)),
    CHECK (run_id IS NULL OR run_id = id),
    CHECK (reason IS NULL OR state = 'revoked')
);

CREATE UNIQUE INDEX one_pending_work_auto_claim ON rm.work_auto_claims (database_id, workspace_id, user_id, offer_id)
    WHERE state = 'pending';
CREATE INDEX pending_work_auto_claim_page ON rm.work_auto_claims (database_id, workspace_id, user_id, id)
    WHERE state = 'pending';
CREATE INDEX work_auto_claim_offer_history ON rm.work_auto_claims
    (database_id, workspace_id, user_id, offer_id, created_at DESC, id DESC);

REVOKE ALL ON rm.work_auto_claims FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

CREATE CONSTRAINT TRIGGER publish_work_auto_claim
    AFTER INSERT OR UPDATE ON rm.work_auto_claims DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION rm.capture_workspace_change_event('activity', '');

CREATE FUNCTION rm.authorize_work_auto_claim(target uuid, offer uuid, terms jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    actor uuid := agent_work_user();
    binding database_identity;
    existing work_auto_claims;
    source research_issue_offers;
    candidate jsonb;
    executor text;
    seen_executors text[] := ARRAY[]::text[];
BEGIN
    SELECT * INTO STRICT binding FROM database_identity WHERE singleton FOR SHARE;
    IF target IS NULL OR offer IS NULL OR binding.workspace_id IS NULL
        OR jsonb_typeof(terms) IS DISTINCT FROM 'object' OR pg_column_size(terms) > 393216
        OR NOT terms ?& ARRAY['candidates','offer_fingerprint','required_tools','request_sha256']
        OR (terms - 'candidates' - 'offer_fingerprint' - 'required_tools' - 'request_sha256') <> '{}'::jsonb
        OR jsonb_typeof(terms->'candidates') IS DISTINCT FROM 'array'
        OR jsonb_typeof(terms->'required_tools') IS DISTINCT FROM 'array'
        OR jsonb_typeof(terms->'offer_fingerprint') IS DISTINCT FROM 'string'
        OR (terms->>'offer_fingerprint') !~ '^[0-9a-f]{64}$'
        OR jsonb_typeof(terms->'request_sha256') IS DISTINCT FROM 'string'
        OR (terms->>'request_sha256') !~ '^[0-9a-f]{64}$'
    THEN
        RAISE EXCEPTION 'Invalid Work auto-claim authorization' USING ERRCODE = '22023';
    END IF;
    IF jsonb_array_length(terms->'candidates') NOT BETWEEN 1 AND 12
        OR jsonb_array_length(terms->'required_tools') > 16
        OR EXISTS (
            SELECT FROM jsonb_array_elements(terms->'required_tools') t(tool)
            WHERE jsonb_typeof(t.tool) <> 'string' OR length(t.tool #>> '{}') NOT BETWEEN 1 AND 64
        )
    THEN
        RAISE EXCEPTION 'Invalid Work auto-claim terms' USING ERRCODE = '22023';
    END IF;

    -- The authorization ID is also the eventual Squad run ID. Acquire the same
    -- lock as ordinary approvals before touching the offer.
    PERFORM pg_advisory_xact_lock(hashtextextended(target::text, 9086));
    SELECT a.* INTO existing FROM work_auto_claims a WHERE a.id = target;
    IF FOUND THEN
        IF ROW(existing.database_id,existing.workspace_id,existing.user_id)
            IS DISTINCT FROM ROW(binding.id,binding.workspace_id,actor)
        THEN
            RAISE EXCEPTION 'Work auto-claim unavailable' USING ERRCODE = 'P0002';
        END IF;
        IF existing.offer_id <> offer OR existing.terms <> $3 THEN
            RAISE EXCEPTION 'Work auto-claim authorization conflicts' USING ERRCODE = '23505';
        END IF;
        RETURN to_jsonb(existing);
    END IF;

    -- Serialize the pending limit across different offers belonging to this researcher.
    PERFORM pg_advisory_xact_lock(hashtextextended(binding.workspace_id::text || ':' || actor::text, 9092));
    SELECT o.* INTO source FROM research_issue_offers o WHERE o.id = offer AND o.user_id = actor FOR UPDATE;
    IF NOT FOUND OR EXISTS (
        SELECT FROM jsonb_array_elements(source.inputs) p(pin)
        WHERE p.pin->>'source_id' IS DISTINCT FROM binding.workspace_id::text
    ) THEN
        RAISE EXCEPTION 'Work offer unavailable' USING ERRCODE = 'P0002';
    END IF;
    IF EXISTS (SELECT FROM squad_runs r WHERE r.id = target) OR EXISTS (
        SELECT FROM squad_runs r WHERE r.database_id = binding.id AND r.workspace_id = binding.workspace_id
            AND r.user_id = actor AND r.offer_id = offer AND r.state IN ('ready','running')
    ) THEN
        RAISE EXCEPTION 'Work already has an active Squad run' USING ERRCODE = '23505';
    END IF;
    IF (SELECT count(*) FROM work_auto_claims a WHERE a.database_id = binding.id
        AND a.workspace_id = binding.workspace_id AND a.user_id = actor AND a.state = 'pending') >= 100
    THEN
        RAISE EXCEPTION 'Pending Work auto-claim limit reached' USING ERRCODE = '23514';
    END IF;

    FOR candidate IN SELECT value FROM jsonb_array_elements(terms->'candidates') LOOP
        executor := candidate#>>'{plan,roles,executor,agent_id}';
        IF jsonb_typeof(candidate) IS DISTINCT FROM 'object'
            OR (candidate - 'plan' - 'scopes' - 'match_reasons') <> '{}'::jsonb
            OR jsonb_typeof(candidate->'plan') IS DISTINCT FROM 'object'
            OR jsonb_typeof(candidate->'scopes') IS DISTINCT FROM 'object'
            OR jsonb_typeof(candidate->'match_reasons') IS DISTINCT FROM 'array'
            OR candidate#>>'{plan,workspace_id}' IS DISTINCT FROM binding.workspace_id::text
            OR candidate#>>'{plan,offer,id}' IS DISTINCT FROM offer::text
            OR candidate#>'{plan,offer,inputs}' IS DISTINCT FROM source.inputs
            OR coalesce(executor, '') !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
            OR executor = ANY(seen_executors)
            OR candidate#>>'{scopes,executor,agent_id}' IS DISTINCT FROM executor
            OR candidate#>'{scopes,executor,external}' IS DISTINCT FROM 'false'::jsonb
            OR candidate#>'{scopes,reviewer,external}' IS DISTINCT FROM 'false'::jsonb
        THEN
            RAISE EXCEPTION 'Invalid Work auto-claim candidate' USING ERRCODE = '22023';
        END IF;
        IF jsonb_array_length(candidate->'match_reasons') > 16 OR EXISTS (
            SELECT FROM jsonb_array_elements(candidate->'match_reasons') r(reason)
            WHERE jsonb_typeof(r.reason) <> 'string' OR length(r.reason #>> '{}') NOT BETWEEN 1 AND 64
        ) THEN
            RAISE EXCEPTION 'Invalid Work auto-claim match reasons' USING ERRCODE = '22023';
        END IF;
        seen_executors := array_append(seen_executors, executor);
    END LOOP;

    INSERT INTO work_auto_claims (id, database_id, workspace_id, user_id, offer_id, terms)
    VALUES (target, binding.id, binding.workspace_id, actor, offer, $3) RETURNING * INTO existing;
    RETURN to_jsonb(existing);
END $$;

CREATE FUNCTION rm.read_work_auto_claim(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT to_jsonb(a) FROM work_auto_claims a CROSS JOIN current_workspace_binding() b
    WHERE a.id = target AND a.database_id = b.database_id AND a.workspace_id = b.workspace_id
        AND a.user_id = agent_work_user()
$$;

CREATE FUNCTION rm.list_work_auto_claims(target_offer uuid DEFAULT NULL, after_id uuid DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    actor uuid := agent_work_user();
    binding record;
BEGIN
    SELECT b.database_id, b.workspace_id INTO STRICT binding FROM current_workspace_binding() b;
    IF target_offer IS NULL THEN
        RETURN (SELECT coalesce(jsonb_agg(to_jsonb(page) ORDER BY page.id), '[]'::jsonb)
            FROM (SELECT a.* FROM work_auto_claims a
                WHERE a.database_id = binding.database_id AND a.workspace_id = binding.workspace_id
                    AND a.user_id = actor AND a.state = 'pending' AND (after_id IS NULL OR a.id > after_id)
                ORDER BY a.id LIMIT 20) page);
    END IF;
    RETURN (SELECT coalesce(jsonb_agg(to_jsonb(recent) ORDER BY recent.created_at DESC, recent.id DESC), '[]'::jsonb)
        FROM (SELECT a.* FROM work_auto_claims a
            WHERE a.database_id = binding.database_id AND a.workspace_id = binding.workspace_id
                AND a.user_id = actor AND a.offer_id = target_offer
            ORDER BY a.created_at DESC, a.id DESC LIMIT 20) recent);
END $$;

CREATE FUNCTION rm.claim_work_auto_claim(target uuid, executor uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    actor uuid := agent_work_user();
    binding database_identity;
    policy work_auto_claims;
    candidate jsonb;
    prior squad_runs;
BEGIN
    SELECT * INTO STRICT binding FROM database_identity WHERE singleton FOR SHARE;
    PERFORM pg_advisory_xact_lock(hashtextextended(target::text, 9086));
    SELECT a.* INTO policy FROM work_auto_claims a
    WHERE a.id = target AND a.database_id = binding.id AND a.workspace_id = binding.workspace_id
        AND a.user_id = actor FOR UPDATE;
    IF NOT FOUND OR policy.state = 'revoked' OR executor IS NULL THEN
        RETURN NULL;
    END IF;
    IF policy.state = 'claimed' THEN
        IF policy.executor_id = executor THEN
            RETURN to_jsonb(policy);
        END IF;
        RETURN NULL;
    END IF;
    SELECT c.value INTO candidate FROM jsonb_array_elements(policy.terms->'candidates') c
    WHERE c.value#>>'{plan,roles,executor,agent_id}' = executor::text;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    PERFORM FROM research_issue_offers o WHERE o.id = policy.offer_id AND o.user_id = actor FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- Manual and automatic approvals lock the same offer. A later manual run
    -- supersedes this pending authorization even when it finished before this poll.
    SELECT r.* INTO prior FROM squad_runs r
    WHERE r.database_id = binding.id AND r.workspace_id = binding.workspace_id
        AND r.user_id = actor AND r.offer_id = policy.offer_id
    ORDER BY r.created_at DESC, r.id DESC LIMIT 1 FOR UPDATE;
    IF (FOUND AND (prior.created_at >= policy.created_at OR prior.state IN ('ready','running')))
        OR EXISTS (SELECT FROM squad_runs r WHERE r.id = target)
    THEN
        UPDATE work_auto_claims a SET state = 'revoked', reason = 'manual_run_present', updated_at = clock_timestamp()
        WHERE a.id = target;
        RETURN NULL;
    END IF;
    IF prior.outcome = 'submission_unknown'
        AND NOT EXISTS (SELECT FROM squad_call_reconciliations c WHERE c.run_id = prior.id)
    THEN
        RETURN NULL;
    END IF;
    -- This runs the old approval validation and inserts the run under the normal
    -- single-active-run constraint before the claim can be made visible.
    PERFORM approve_squad_run(target, candidate->'plan', candidate->'scopes');
    UPDATE work_auto_claims a SET state = 'claimed', run_id = target, executor_id = executor,
        updated_at = clock_timestamp() WHERE a.id = target RETURNING * INTO policy;
    RETURN to_jsonb(policy);
END $$;

CREATE FUNCTION rm.revoke_work_auto_claim(target uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE
    actor uuid := agent_work_user();
    binding database_identity;
    policy work_auto_claims;
BEGIN
    SELECT * INTO STRICT binding FROM database_identity WHERE singleton FOR SHARE;
    PERFORM pg_advisory_xact_lock(hashtextextended(target::text, 9086));
    SELECT a.* INTO policy FROM work_auto_claims a
    WHERE a.id = target AND a.database_id = binding.id AND a.workspace_id = binding.workspace_id
        AND a.user_id = actor FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF policy.state = 'pending' THEN
        UPDATE work_auto_claims a SET state = 'revoked', updated_at = clock_timestamp()
        WHERE a.id = target RETURNING * INTO policy;
    END IF;
    RETURN to_jsonb(policy);
END $$;

REVOKE ALL ON FUNCTION rm.authorize_work_auto_claim(uuid,uuid,jsonb), rm.read_work_auto_claim(uuid),
    rm.list_work_auto_claims(uuid,uuid),
    rm.claim_work_auto_claim(uuid,uuid), rm.revoke_work_auto_claim(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.authorize_work_auto_claim(uuid,uuid,jsonb), rm.read_work_auto_claim(uuid),
    rm.list_work_auto_claims(uuid,uuid),
    rm.claim_work_auto_claim(uuid,uuid), rm.revoke_work_auto_claim(uuid) TO rm_human;
