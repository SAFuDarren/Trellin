-- A run is the researcher's approval. Each of its four possible stage keys
-- names one logical call and one existing Agent Work delivery, for its lifetime.
CREATE TABLE rm.squad_runs (
    id uuid PRIMARY KEY,
    database_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES rm.local_users(id),
    offer_id uuid NOT NULL REFERENCES rm.research_issue_offers(id),
    plan jsonb NOT NULL,
    scopes jsonb NOT NULL,
    state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready','running','completed','blocked')),
    stage text NOT NULL DEFAULT 'execute' CHECK (stage IN ('execute','review','rework','review-rework','report')),
    outcome text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((stage = 'report') = (state IN ('completed','blocked'))),
    CHECK ((stage = 'report') = (outcome IS NOT NULL))
);
CREATE INDEX squad_runs_by_offer ON rm.squad_runs (workspace_id,user_id,offer_id,created_at DESC,id);
CREATE UNIQUE INDEX one_active_squad_per_work ON rm.squad_runs (workspace_id,user_id,offer_id)
    WHERE state IN ('ready','running');
CREATE INDEX due_squad_runs ON rm.squad_runs (workspace_id,updated_at,id) WHERE state IN ('ready','running');

CREATE TABLE rm.squad_run_steps (
    run_id uuid NOT NULL REFERENCES rm.squad_runs(id),
    stage text NOT NULL CHECK (stage IN ('execute','review','rework','review-rework')),
    task_id uuid NOT NULL UNIQUE REFERENCES rm.agent_work_items(id),
    generation integer NOT NULL DEFAULT 1 CHECK (generation = 1),
    predecessor_id uuid,
    predecessor_sha256 rm.sha256_hex,
    predecessor_generation integer GENERATED ALWAYS AS (1) STORED,
    worker_id uuid NOT NULL,
    claimed_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    submitted_at timestamptz,
    reservation_id uuid UNIQUE REFERENCES rm.project_model_dispatches(id),
    result_sha256 rm.sha256_hex,
    verdict text CHECK (verdict IN ('accept','return')),
    error text,
    usage jsonb,
    PRIMARY KEY (run_id,stage),
    CHECK ((stage = 'execute') = (predecessor_id IS NULL)),
    CHECK ((predecessor_id IS NULL) = (predecessor_sha256 IS NULL)),
    CHECK (result_sha256 IS NULL OR (submitted_at IS NOT NULL AND error IS NULL)),
    FOREIGN KEY (predecessor_id,predecessor_generation,predecessor_sha256)
        REFERENCES rm.agent_work_attempts(task_id,generation,result_sha256),
    FOREIGN KEY (task_id,generation,result_sha256)
        REFERENCES rm.agent_work_attempts(task_id,generation,result_sha256)
);
REVOKE ALL ON rm.squad_runs, rm.squad_run_steps FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TABLE rm.squad_call_reconciliations (
    run_id uuid PRIMARY KEY REFERENCES rm.squad_runs(id),
    call_id uuid NOT NULL UNIQUE REFERENCES rm.agent_work_items(id),
    user_id uuid NOT NULL REFERENCES rm.local_users(id),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 2000),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON rm.squad_call_reconciliations FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
CREATE TRIGGER squad_call_reconciliations_append_only BEFORE UPDATE OR DELETE ON rm.squad_call_reconciliations
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE FUNCTION rm.squad_run_projection(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT to_jsonb(r) || jsonb_build_object('reconciliation',
        (SELECT to_jsonb(c) FROM squad_call_reconciliations c WHERE c.run_id = r.id),
        'steps', coalesce((
        SELECT jsonb_agg((to_jsonb(s) - 'predecessor_generation' - 'run_id') ||
                         jsonb_build_object('call_id', s.task_id, 'context_sha256', i.spec->'context_sha256')
                         ORDER BY CASE s.stage WHEN 'execute' THEN 1 WHEN 'review' THEN 2 WHEN 'rework' THEN 3 ELSE 4 END)
        FROM squad_run_steps s JOIN agent_work_items i ON i.id = s.task_id WHERE s.run_id = r.id
    ),'[]'::jsonb))
    FROM squad_runs r WHERE r.id = target
$$;

CREATE FUNCTION rm.read_squad_run(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT squad_run_projection(r.id) FROM squad_runs r
    WHERE r.id = $1 AND r.workspace_id = agent_work_workspace() AND r.user_id = agent_work_user()
$$;

CREATE FUNCTION rm.list_squad_runs(offer_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(squad_run_projection(recent.id) ORDER BY recent.created_at DESC,recent.id),'[]'::jsonb)
    FROM (SELECT r.id,r.created_at FROM squad_runs r WHERE r.workspace_id = agent_work_workspace()
          AND r.user_id = agent_work_user() AND ($1 IS NULL OR r.offer_id = $1)
          ORDER BY r.created_at DESC,r.id LIMIT 100) recent
$$;

-- A subsequent approval owns the next decision for its Work. Keep earlier
-- reports available through the history query without waking the researcher.
CREATE FUNCTION rm.squad_run_decisions(offer_limit integer) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE workspace uuid := agent_work_workspace();
DECLARE actor uuid := agent_work_user();
BEGIN
    IF offer_limit IS NULL OR offer_limit NOT BETWEEN 1 AND 200 THEN
        RAISE EXCEPTION 'Invalid decision page size' USING ERRCODE = '22023';
    END IF;
    RETURN (SELECT coalesce(jsonb_agg(to_jsonb(decision) ORDER BY decision.updated_at DESC,decision.id),'[]'::jsonb)
        FROM (SELECT latest.id,latest.offer_id,latest.updated_at,latest.outcome,
                  o.direction->>'title' AS title,o.direction->>'claim_id' AS claim_id
              FROM (SELECT DISTINCT ON (r.offer_id) r.id,r.offer_id,r.updated_at,r.outcome,r.state
                    FROM squad_runs r WHERE r.workspace_id = workspace AND r.user_id = actor
                    ORDER BY r.offer_id,r.created_at DESC,r.id) latest
              JOIN research_issue_offers o ON o.id = latest.offer_id
              WHERE latest.state = 'blocked'
                AND NOT EXISTS (SELECT FROM squad_call_reconciliations c WHERE c.run_id = latest.id)
              ORDER BY latest.updated_at DESC,latest.id LIMIT offer_limit) decision);
END $$;

-- Lock the binding before the run in every write transaction. Restoration can
-- replace neither identity between the authorization check and the commit.
CREATE FUNCTION rm.lock_squad_run(target uuid) RETURNS rm.squad_runs
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE bound database_identity;
DECLARE run squad_runs;
BEGIN
    SELECT * INTO STRICT bound FROM database_identity WHERE singleton FOR SHARE;
    SELECT r.* INTO run FROM squad_runs r WHERE r.id = target AND r.database_id = bound.id
        AND r.workspace_id = bound.workspace_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Squad run unavailable' USING ERRCODE = 'P0002';
    END IF;
    RETURN run;
END $$;

CREATE FUNCTION rm.approve_squad_run(target uuid, plan jsonb, scopes jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE actor uuid := agent_work_user();
DECLARE bound database_identity;
DECLARE prior squad_runs;
DECLARE offer research_issue_offers;
DECLARE role_name text;
DECLARE profile jsonb;
DECLARE scope jsonb;
BEGIN
    SELECT * INTO STRICT bound FROM database_identity WHERE singleton FOR SHARE;
    IF target IS NULL OR bound.workspace_id IS NULL OR plan->>'workspace_id' IS DISTINCT FROM bound.workspace_id::text
        OR coalesce(plan->>'id','') !~ '^[0-9a-f]{64}$' OR pg_column_size(plan) > 131072
        OR pg_column_size(scopes) > 131072 OR jsonb_typeof(scopes) IS DISTINCT FROM 'object'
        OR plan#>>'{template,id}' IS DISTINCT FROM 'execute-and-review'
        OR plan#>'{template,version}' IS DISTINCT FROM '1'::jsonb
        OR plan#>'{template,max_rework}' IS DISTINCT FROM '1'::jsonb
        OR plan#>>'{roles,executor,agent_id}' IS NOT DISTINCT FROM plan#>>'{roles,reviewer,agent_id}'
        OR NOT (scopes ?& ARRAY['executor','reviewer']) OR (scopes - 'executor' - 'reviewer') <> '{}'::jsonb THEN
        RAISE EXCEPTION 'Invalid Squad approval' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(target::text, 9086));
    SELECT r.* INTO prior FROM squad_runs r WHERE r.id = target;
    IF FOUND THEN
        IF ROW(prior.workspace_id,prior.database_id,prior.user_id) IS DISTINCT FROM ROW(bound.workspace_id,bound.id,actor) THEN
            RAISE EXCEPTION 'Squad run unavailable' USING ERRCODE = 'P0002';
        END IF;
        IF prior.plan <> $2 OR prior.scopes <> $3 THEN
            RAISE EXCEPTION 'Squad approval conflicts' USING ERRCODE = '23505';
        END IF;
        RETURN squad_run_projection(target);
    END IF;
    SELECT o.* INTO offer FROM research_issue_offers o WHERE o.id = (plan#>>'{offer,id}')::uuid AND o.user_id = actor FOR UPDATE;
    IF NOT FOUND OR offer.inputs IS DISTINCT FROM plan#>'{offer,inputs}'
        OR EXISTS (SELECT FROM jsonb_array_elements(offer.inputs) pin WHERE pin->>'source_id' IS DISTINCT FROM bound.workspace_id::text) THEN
        RAISE EXCEPTION 'Work offer or its inputs unavailable' USING ERRCODE = '23514';
    END IF;
    -- Serialize approvals for this Work and also lock its latest transition.
    -- A competing finish can otherwise turn a live call into an unresolved
    -- submission after the check and before the active-run index is consulted.
    SELECT r.* INTO prior FROM squad_runs r WHERE r.workspace_id = bound.workspace_id
        AND r.user_id = actor AND r.offer_id = offer.id ORDER BY r.created_at DESC,r.id LIMIT 1 FOR UPDATE;
    IF FOUND AND prior.outcome = 'submission_unknown'
        AND NOT EXISTS (SELECT FROM squad_call_reconciliations c WHERE c.run_id = prior.id) THEN
        RAISE EXCEPTION 'Reconcile the uncertain Squad submission before approving a replacement' USING ERRCODE = '23514';
    END IF;
    FOREACH role_name IN ARRAY ARRAY['executor','reviewer'] LOOP
        profile := plan->'roles'->role_name;
        scope := scopes->role_name;
        IF jsonb_typeof(profile) IS DISTINCT FROM 'object' OR jsonb_typeof(scope) IS DISTINCT FROM 'object'
            OR NOT (scope ?& ARRAY['execution_version','receipt_version','tools','request_sha256','billing_route_sha256','instructions','criteria',
                                  'connection','title','mode','agent_name','agent_id','agent_revision','external','limits'])
            OR scope ?| ARRAY['predecessor_id','predecessor_sha256','context_sha256']
            OR scope->>'mode' IS DISTINCT FROM (CASE role_name WHEN 'executor' THEN 'draft' ELSE 'review' END)
            OR coalesce(scope->>'agent_id','') !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
            OR scope->>'agent_id' IS DISTINCT FROM profile->>'agent_id'
            OR scope->>'agent_id' IS DISTINCT FROM plan->'squad'->>(role_name || '_id')
            OR scope->'agent_revision' IS DISTINCT FROM profile->'revision'
            OR scope->>'agent_name' IS DISTINCT FROM profile->>'name'
            OR scope#>>'{connection,id}' IS DISTINCT FROM profile->>'connection_id'
            OR coalesce(scope#>>'{connection,fingerprint}','') !~ '^[0-9a-f]{64}$'
            OR scope#>>'{connection,fingerprint}' IS DISTINCT FROM profile->>'connection_fingerprint'
            OR coalesce(scope->>'request_sha256','') !~ '^[0-9a-f]{64}$'
            OR jsonb_typeof(scope->'billing_route_sha256') IS DISTINCT FROM 'string'
            OR coalesce(scope->>'billing_route_sha256','') !~ '^[0-9a-f]{64}$'
            OR scope->>'title' IS DISTINCT FROM offer.direction->>'title'
            OR scope->>'instructions' IS DISTINCT FROM offer.direction->>'deliverable'
            OR scope->>'criteria' IS DISTINCT FROM offer.direction->>'acceptance_criteria'
            OR scope->'execution_version' IS DISTINCT FROM '1'::jsonb OR scope->'receipt_version' IS DISTINCT FROM '1'::jsonb
            OR jsonb_typeof(scope->'external') IS DISTINCT FROM 'boolean'
            OR scope->'tools' IS DISTINCT FROM '["read_work","read_input_pins","read_delivery"]'::jsonb
            OR coalesce(scope#>>'{limits,wall_seconds}','') !~ '^[1-9][0-9]?$'
            OR (scope#>>'{limits,wall_seconds}')::integer > 85
            OR coalesce(scope#>>'{limits,max_output_tokens}','') !~ '^[1-9][0-9]{0,3}$'
            OR (scope#>>'{limits,max_output_tokens}')::integer > 4200
            OR scope#>'{limits,output_token_limit_enforced}' IS DISTINCT FROM 'true'::jsonb THEN
            RAISE EXCEPTION 'Invalid Squad role scope' USING ERRCODE = '22023';
        END IF;
    END LOOP;
    INSERT INTO squad_runs(id,database_id,workspace_id,user_id,offer_id,plan,scopes)
    VALUES(target,bound.id,bound.workspace_id,actor,offer.id,plan,scopes);
    RETURN squad_run_projection(target);
END $$;

CREATE FUNCTION rm.due_squad_runs(page_limit integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF page_limit IS NULL OR page_limit NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'Invalid Squad page size' USING ERRCODE = '22023';
    END IF;
    RETURN (SELECT coalesce(jsonb_agg(squad_run_projection(q.id) ORDER BY q.updated_at,q.id),'[]'::jsonb)
            FROM (SELECT r.id,r.updated_at FROM squad_runs r CROSS JOIN current_workspace_binding() b
                  LEFT JOIN squad_run_steps s ON s.run_id = r.id AND s.stage = r.stage
                  WHERE r.workspace_id = b.workspace_id AND r.database_id = b.database_id
                    AND (r.state = 'ready' OR (r.state = 'running' AND s.expires_at <= clock_timestamp()))
                  ORDER BY r.updated_at,r.id LIMIT page_limit) q);
END $$;

CREATE FUNCTION rm.next_squad_wakeup() RETURNS double precision
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT min(CASE WHEN r.state = 'ready' THEN 0::double precision
               ELSE greatest(0, extract(epoch FROM (s.expires_at - clock_timestamp())))::double precision END)
    FROM squad_runs r CROSS JOIN current_workspace_binding() b
    LEFT JOIN squad_run_steps s ON s.run_id = r.id AND s.stage = r.stage
    WHERE r.workspace_id = b.workspace_id AND r.database_id = b.database_id AND r.state IN ('ready','running')
$$;

-- Reuse the Agent Work receipt fence for every delivered input in this run
-- (at most four). A human can return an earlier delivery during rework.
CREATE FUNCTION rm.squad_inputs_current(run rm.squad_runs) RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE pin record;
BEGIN
    -- Human review locks its task before its predecessor. Take the same
    -- newest-to-oldest order when rechecking more than one receipt.
    FOR pin IN SELECT s.task_id,s.result_sha256 FROM squad_run_steps s
               WHERE s.run_id = run.id AND s.result_sha256 IS NOT NULL
               ORDER BY CASE s.stage WHEN 'review-rework' THEN 1 WHEN 'rework' THEN 2 WHEN 'review' THEN 3 ELSE 4 END LOOP
        IF NOT agent_work_predecessor_current(run.workspace_id,run.user_id,
                jsonb_build_object('predecessor_id',pin.task_id,'predecessor_sha256',pin.result_sha256)) THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END $$;

CREATE FUNCTION rm.begin_squad_step(target uuid, stage_key text, worker uuid, lease_seconds integer,
                                    context_sha256 text, predecessor_sha256 text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE step squad_run_steps;
DECLARE parent squad_run_steps;
DECLARE task agent_work_items;
DECLARE scoped jsonb;
DECLARE now_at timestamptz := clock_timestamp();
DECLARE expires timestamptz;
BEGIN
    IF worker IS NULL OR lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 3600
        OR coalesce(context_sha256,'') !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid Squad lease' USING ERRCODE = '22023';
    END IF;
    IF run.stage IS DISTINCT FROM stage_key OR run.state NOT IN ('ready','running') THEN
        RETURN NULL;
    END IF;
    SELECT s.* INTO parent FROM squad_run_steps s WHERE s.run_id = target AND s.stage =
        CASE stage_key WHEN 'review' THEN 'execute' WHEN 'rework' THEN 'review' WHEN 'review-rework' THEN 'rework' END;
    IF parent.result_sha256 IS DISTINCT FROM predecessor_sha256 OR (stage_key <> 'execute' AND parent.task_id IS NULL) THEN
        RETURN NULL;
    END IF;
    scoped := run.scopes->(CASE WHEN stage_key IN ('execute','rework') THEN 'executor' ELSE 'reviewer' END) ||
        jsonb_build_object('context_sha256',context_sha256);
    IF parent.task_id IS NOT NULL THEN
        scoped := scoped || jsonb_build_object('predecessor_id',parent.task_id,'predecessor_sha256',parent.result_sha256);
        IF NOT squad_inputs_current(run) THEN
            PERFORM block_squad_run(target,stage_key,'stale_predecessor',worker);
            RETURN NULL;
        END IF;
    END IF;
    expires := now_at + make_interval(secs => lease_seconds);
    IF run.state = 'running' THEN
        SELECT s.* INTO STRICT step FROM squad_run_steps s WHERE s.run_id = target AND s.stage = stage_key;
        IF step.submitted_at IS NOT NULL OR step.expires_at > now_at THEN
            RETURN NULL;
        END IF;
        SELECT i.* INTO STRICT task FROM agent_work_items i WHERE i.id = step.task_id;
        IF task.spec IS DISTINCT FROM scoped THEN
            RAISE EXCEPTION 'Squad stage context changed' USING ERRCODE = '23514';
        END IF;
        UPDATE squad_run_steps SET worker_id = worker, claimed_at = now_at, expires_at = expires
        WHERE run_id = target AND stage = stage_key;
    ELSE
        INSERT INTO agent_work_items(id,workspace_id,user_id,spec) VALUES(gen_random_uuid(),run.workspace_id,run.user_id,scoped)
        RETURNING * INTO task;
        INSERT INTO squad_run_steps(run_id,stage,task_id,predecessor_id,predecessor_sha256,worker_id,claimed_at,expires_at)
        VALUES(target,stage_key,task.id,parent.task_id,parent.result_sha256,worker,now_at,expires);
    END IF;
    UPDATE squad_runs SET state = 'running',updated_at = now_at WHERE id = target;
    RETURN to_jsonb(task) || jsonb_build_object('state','running','attempt',jsonb_build_object(
        'generation',1,'started_at',now_at,'expires_at',expires,'result_sha256',NULL,'error',NULL),'review',NULL);
END $$;

-- No ordinary queued Agent Work row can bypass the pre-submission guard.
-- An expired reservation without submission is reclaimable. A sent or
-- ambiguous operation can never return to this branch.
CREATE FUNCTION rm.submit_squad_step(target uuid, stage_key text, worker uuid, reservation uuid DEFAULT NULL)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE step squad_run_steps;
DECLARE now_at timestamptz := clock_timestamp();
BEGIN
    IF run.state <> 'running' OR run.stage IS DISTINCT FROM stage_key THEN
        RETURN false;
    END IF;
    SELECT s.* INTO STRICT step FROM squad_run_steps s WHERE s.run_id = target AND s.stage = stage_key;
    IF step.worker_id IS DISTINCT FROM worker OR step.expires_at <= now_at OR step.submitted_at IS NOT NULL THEN
        RETURN false;
    END IF;
    IF reservation IS NULL AND project_model_epoch() IS NOT NULL THEN
        RAISE EXCEPTION 'Squad call requires a project reservation' USING ERRCODE = '23514';
    END IF;
    IF reservation IS NOT NULL AND NOT EXISTS (
        SELECT FROM project_model_dispatches d JOIN project_model_tariffs t ON t.sequence_no = d.tariff_id
        JOIN agent_work_items i ON i.id = step.task_id
        WHERE d.id = reservation AND d.service = 'agent_work' AND d.authenticated_role = session_user
          AND d.xmin = pg_current_xact_id()::xid
          AND d.output_token_cap = (i.spec#>>'{limits,max_output_tokens}')::integer
          AND t.route_sha256 = i.spec->>'billing_route_sha256'
          AND t.route->>'provider' = i.spec#>>'{connection,provider}' AND t.route->>'model' = i.spec#>>'{connection,model}'
    ) THEN
        RAISE EXCEPTION 'Squad reservation scope differs' USING ERRCODE = '23514';
    END IF;
    IF NOT squad_inputs_current(run) THEN
        RAISE EXCEPTION 'Squad predecessor superseded' USING ERRCODE = '23514';
    END IF;
    INSERT INTO agent_work_attempts(task_id,generation,state,worker_id,started_at,expires_at)
        VALUES(step.task_id,1,'running',worker,now_at,step.expires_at);
    UPDATE squad_run_steps SET submitted_at = now_at, reservation_id = reservation WHERE run_id = target AND stage = stage_key;
    RETURN true;
END $$;

-- The legacy function remains the implementation for leases and exact
-- receipts. Managed tasks commit their verdict and successor in that same
-- transaction; callers cannot finish those attempts through the generic API.
ALTER FUNCTION rm.finish_agent_work(uuid,integer,uuid,text,text) RENAME TO finish_agent_work_attempt;
REVOKE ALL ON FUNCTION rm.finish_agent_work_attempt(uuid,integer,uuid,text,text) FROM rm_scheduler;
CREATE FUNCTION rm.finish_agent_work(target uuid, generation integer, worker uuid, result_sha256 text, error text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF EXISTS (SELECT FROM squad_run_steps s WHERE s.task_id = target) THEN
        RAISE EXCEPTION 'Managed attempt requires its Squad run' USING ERRCODE = '23514';
    END IF;
    RETURN finish_agent_work_attempt($1,$2,$3,$4,$5);
END $$;

CREATE FUNCTION rm.guard_squad_retry() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF EXISTS (SELECT FROM squad_run_steps s WHERE s.task_id = NEW.task_id) THEN
        RAISE EXCEPTION 'Managed attempt requires a new Squad authorization' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER prevent_squad_retry BEFORE INSERT ON rm.agent_work_attempts FOR EACH ROW
    WHEN (NEW.generation > 1) EXECUTE FUNCTION rm.guard_squad_retry();

-- The generic Agent Work scheduler may notice the deadline first. Preserve
-- its original completion time and record what is known about this call.
CREATE FUNCTION rm.classify_squad_timeout() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF EXISTS (SELECT FROM squad_run_steps s WHERE s.task_id = NEW.task_id
               AND s.generation = NEW.generation AND s.submitted_at IS NOT NULL) THEN
        NEW.error := 'submission_unknown';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER classify_squad_timeout BEFORE UPDATE OF state ON rm.agent_work_attempts FOR EACH ROW
    WHEN (OLD.state = 'running' AND NEW.state = 'interrupted' AND NEW.error = 'lease_expired')
    EXECUTE FUNCTION rm.classify_squad_timeout();

CREATE FUNCTION rm.finish_squad_step(target uuid, stage_key text, worker uuid, result_sha256 text,
                                     error text, verdict text, usage jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE step squad_run_steps;
DECLARE successor text;
DECLARE terminal text;
BEGIN
    SELECT s.* INTO step FROM squad_run_steps s WHERE s.run_id = target AND s.stage = stage_key;
    IF NOT FOUND OR step.worker_id IS DISTINCT FROM worker OR step.submitted_at IS NULL THEN
        RAISE EXCEPTION 'Squad call unavailable' USING ERRCODE = '23514';
    END IF;
    IF num_nonnulls(result_sha256,error) <> 1
        OR (result_sha256 IS NOT NULL AND result_sha256 !~ '^[0-9a-f]{64}$')
        OR (error IS NOT NULL AND (length(error) > 100 OR error !~ '^[A-Za-z][A-Za-z0-9_.-]*$'))
        OR ((result_sha256 IS NOT NULL AND stage_key IN ('review','review-rework')) <> (verdict IS NOT NULL))
        OR (verdict IS NOT NULL AND verdict NOT IN ('accept','return')) THEN
        RAISE EXCEPTION 'Invalid Squad outcome' USING ERRCODE = '22023';
    END IF;
    IF usage IS NOT NULL AND (jsonb_typeof(usage) IS DISTINCT FROM 'object'
        OR (usage - ARRAY['input_tokens','output_tokens','request_id','reservation_id']) <> '{}'::jsonb
        OR ((usage->>'input_tokens') IS NOT NULL AND (jsonb_typeof(usage->'input_tokens') <> 'number'
                                                     OR usage->>'input_tokens' !~ '^[0-9]{1,18}$'))
        OR ((usage->>'output_tokens') IS NOT NULL AND (jsonb_typeof(usage->'output_tokens') <> 'number'
                                                      OR usage->>'output_tokens' !~ '^[0-9]{1,18}$'))
        OR length(usage->>'request_id') > 256 OR ((usage->>'request_id') IS NOT NULL AND jsonb_typeof(usage->'request_id') <> 'string')
        OR ((usage->>'reservation_id') IS NOT NULL AND (usage->>'reservation_id')::uuid IS DISTINCT FROM step.reservation_id)) THEN
        RAISE EXCEPTION 'Invalid provider usage' USING ERRCODE = '22023';
    END IF;
    IF step.result_sha256 IS NOT NULL OR step.error IS NOT NULL THEN
        IF ROW(step.result_sha256,step.error,step.verdict,step.usage) IS DISTINCT FROM ROW($4,$5,$6,$7) THEN
            RAISE EXCEPTION 'Squad receipt conflicts' USING ERRCODE = '23505';
        END IF;
        RETURN squad_run_projection(target);
    END IF;
    IF run.state <> 'running' OR run.stage IS DISTINCT FROM stage_key THEN
        RAISE EXCEPTION 'Squad stage already resolved' USING ERRCODE = '23514';
    END IF;
    PERFORM finish_agent_work_attempt(step.task_id,1,worker,result_sha256,error);
    UPDATE squad_run_steps SET result_sha256 = $4,error = $5,verdict = $6,usage = $7 WHERE run_id = target AND stage = stage_key;
    IF error IS NOT NULL THEN
        terminal := error;
    ELSIF NOT squad_inputs_current(run) THEN
        terminal := 'stale_predecessor';
    ELSIF stage_key = 'execute' THEN
        successor := 'review';
    ELSIF stage_key = 'rework' THEN
        successor := 'review-rework';
    ELSIF verdict = 'accept' THEN
        terminal := 'passed';
    ELSIF stage_key = 'review' THEN
        successor := 'rework';
    ELSE
        terminal := 'rework_exhausted';
    END IF;
    UPDATE squad_runs SET stage = coalesce(successor,'report'), outcome = terminal, updated_at = clock_timestamp(),
        state = CASE WHEN successor IS NOT NULL THEN 'ready'
                     WHEN terminal = 'passed' AND error IS NULL THEN 'completed' ELSE 'blocked' END
    WHERE id = target;
    RETURN squad_run_projection(target);
END $$;

CREATE FUNCTION rm.block_squad_run(target uuid, stage_key text, reason text, worker uuid DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE step squad_run_steps;
DECLARE now_at timestamptz := clock_timestamp();
BEGIN
    IF length(reason) > 100 OR coalesce(reason,'') !~ '^[A-Za-z][A-Za-z0-9_.-]*$' THEN
        RAISE EXCEPTION 'Invalid Squad blocker' USING ERRCODE = '22023';
    END IF;
    IF run.stage IS DISTINCT FROM stage_key OR run.state NOT IN ('ready','running') THEN
        RETURN squad_run_projection(target);
    END IF;
    IF reason = 'submission_unknown' AND NOT EXISTS (SELECT FROM squad_run_steps s
        WHERE s.run_id = target AND s.stage = stage_key AND s.submitted_at IS NOT NULL) THEN
        RAISE EXCEPTION 'Squad stage has no submitted call to reconcile' USING ERRCODE = '23514';
    END IF;
    IF run.state = 'running' THEN
        SELECT s.* INTO STRICT step FROM squad_run_steps s WHERE s.run_id = target AND s.stage = stage_key;
        IF step.submitted_at IS NOT NULL THEN
            IF reason <> 'submission_unknown' OR step.expires_at > now_at THEN
                RETURN NULL;
            END IF;
            UPDATE agent_work_attempts SET state = 'interrupted', finished_at = now_at, error = reason
                WHERE task_id = step.task_id AND generation = 1 AND state = 'running';
        ELSIF step.worker_id IS DISTINCT FROM worker AND step.expires_at > now_at THEN
            RETURN NULL;
        ELSE
            INSERT INTO agent_work_attempts(task_id,generation,state,finished_at,error)
                VALUES(step.task_id,1,'blocked',now_at,reason);
        END IF;
        UPDATE squad_run_steps SET error = reason WHERE run_id = target AND stage = stage_key;
    END IF;
    UPDATE squad_runs SET stage = 'report',state = 'blocked',outcome = reason,updated_at = now_at WHERE id = target;
    RETURN squad_run_projection(target);
END $$;

-- A stage change and its Work-scoped replayable receipt are one transaction.
CREATE FUNCTION rm.capture_squad_run_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event('squad.changed',NEW.updated_at,
        CASE WHEN TG_OP = 'INSERT' THEN NEW.user_id END,'research_issue',NEW.offer_id,
        jsonb_build_object('run_id',NEW.id,'stage',NEW.stage,'state',NEW.state,'outcome',NEW.outcome));
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_squad_run_change AFTER INSERT OR UPDATE ON rm.squad_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_squad_run_change();

CREATE FUNCTION rm.acknowledge_squad_uncertainty(target uuid, exact_call uuid, reason text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE actor uuid := agent_work_user();
DECLARE run squad_runs := lock_squad_run(target);
DECLARE prior squad_call_reconciliations;
BEGIN
    IF run.user_id <> actor THEN
        RAISE EXCEPTION 'Squad run unavailable' USING ERRCODE = 'P0002';
    END IF;
    IF coalesce(length(btrim(reason)),0) NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'Record the basis for replacing this call' USING ERRCODE = '22023';
    END IF;
    IF run.outcome IS DISTINCT FROM 'submission_unknown' OR NOT EXISTS (
        SELECT FROM squad_run_steps s WHERE s.run_id = target AND s.task_id = exact_call
            AND s.submitted_at IS NOT NULL AND s.error = 'submission_unknown'
    ) THEN
        RAISE EXCEPTION 'Uncertain Squad call unavailable' USING ERRCODE = '23514';
    END IF;
    SELECT c.* INTO prior FROM squad_call_reconciliations c WHERE c.run_id = target;
    IF FOUND THEN
        IF prior.reason IS DISTINCT FROM $3 OR prior.call_id IS DISTINCT FROM exact_call THEN
            RAISE EXCEPTION 'Squad reconciliation conflicts' USING ERRCODE = '23505';
        END IF;
    ELSE
        INSERT INTO squad_call_reconciliations(run_id,call_id,user_id,reason) VALUES(target,exact_call,actor,reason);
    END IF;
    RETURN squad_run_projection(target);
END $$;

CREATE FUNCTION rm.capture_squad_reconciliation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event('squad.reconciled',NEW.recorded_at,NEW.user_id,'research_issue',
        (SELECT r.offer_id FROM squad_runs r WHERE r.id = NEW.run_id),
        jsonb_build_object('run_id',NEW.run_id,'call_id',NEW.call_id));
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_squad_reconciliation AFTER INSERT ON rm.squad_call_reconciliations
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_squad_reconciliation();

REVOKE ALL ON FUNCTION rm.squad_run_projection(uuid), rm.lock_squad_run(uuid), rm.approve_squad_run(uuid,jsonb,jsonb),
    rm.acknowledge_squad_uncertainty(uuid,uuid,text), rm.capture_squad_reconciliation(), rm.squad_inputs_current(rm.squad_runs),
    rm.read_squad_run(uuid), rm.list_squad_runs(uuid), rm.squad_run_decisions(integer), rm.due_squad_runs(integer), rm.next_squad_wakeup(),
    rm.begin_squad_step(uuid,text,uuid,integer,text,text), rm.submit_squad_step(uuid,text,uuid,uuid),
    rm.finish_squad_step(uuid,text,uuid,text,text,text,jsonb), rm.block_squad_run(uuid,text,text,uuid),
    rm.finish_agent_work(uuid,integer,uuid,text,text), rm.capture_squad_run_change(), rm.guard_squad_retry(),
    rm.classify_squad_timeout() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.approve_squad_run(uuid,jsonb,jsonb), rm.read_squad_run(uuid), rm.list_squad_runs(uuid),
    rm.squad_run_decisions(integer), rm.acknowledge_squad_uncertainty(uuid,uuid,text) TO rm_human;
GRANT EXECUTE ON FUNCTION rm.due_squad_runs(integer), rm.next_squad_wakeup(), rm.begin_squad_step(uuid,text,uuid,integer,text,text),
    rm.submit_squad_step(uuid,text,uuid,uuid), rm.finish_squad_step(uuid,text,uuid,text,text,text,jsonb),
    rm.block_squad_run(uuid,text,text,uuid), rm.finish_agent_work(uuid,integer,uuid,text,text) TO rm_scheduler;
