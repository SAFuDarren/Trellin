-- Bounded parallel branch execution and join support for the literature-research
-- Squad template (#402). Reuses rm.squad_runs, rm.squad_run_steps, rm.agent_work_items,
-- and rm.agent_work_attempts so completed branch receipts survive restarts and retries,
-- and the joined result enters the existing independent review stage unchanged.

CREATE TABLE rm.squad_run_branches (
    run_id uuid NOT NULL REFERENCES rm.squad_runs(id),
    branch_key text NOT NULL CHECK (branch_key ~ '^[a-z0-9][a-z0-9_-]{0,47}$'),
    agent_id uuid NOT NULL,
    subquestion text NOT NULL CHECK (length(btrim(subquestion)) BETWEEN 1 AND 2000),
    attempt_no integer NOT NULL DEFAULT 1 CHECK (attempt_no >= 1),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'running', 'completed', 'failed')),
    task_id uuid UNIQUE REFERENCES rm.agent_work_items(id),
    result_sha256 rm.sha256_hex,
    payload jsonb,
    error text,
    usage jsonb,
    worker_id uuid,
    claimed_at timestamptz,
    expires_at timestamptz,
    submitted_at timestamptz,
    PRIMARY KEY (run_id, branch_key),
    CHECK (
        state <> 'completed'
        OR (result_sha256 IS NOT NULL AND payload IS NOT NULL AND submitted_at IS NOT NULL AND error IS NULL)
    )
);
REVOKE ALL ON rm.squad_run_branches FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE OR REPLACE FUNCTION rm.squad_run_projection(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT to_jsonb(r) || jsonb_build_object(
        'reconciliation', (SELECT to_jsonb(c) FROM squad_call_reconciliations c WHERE c.run_id = r.id),
        'steps', coalesce((
            SELECT jsonb_agg(
                (to_jsonb(s) - 'predecessor_generation' - 'run_id')
                || jsonb_build_object('call_id', s.task_id, 'context_sha256', i.spec->'context_sha256')
                ORDER BY CASE s.stage WHEN 'execute' THEN 1 WHEN 'review' THEN 2 WHEN 'rework' THEN 3 ELSE 4 END
            )
            FROM squad_run_steps s JOIN agent_work_items i ON i.id = s.task_id WHERE s.run_id = r.id
        ), '[]'::jsonb)
    ) || CASE
        WHEN r.plan#>>'{template,id}' = 'literature-research' THEN jsonb_build_object(
            'branches', coalesce((
                SELECT jsonb_agg(to_jsonb(b) - 'run_id' ORDER BY b.branch_key)
                FROM squad_run_branches b WHERE b.run_id = r.id
            ), '[]'::jsonb)
        )
        ELSE '{}'::jsonb
    END
    FROM squad_runs r WHERE r.id = target
$$;

CREATE OR REPLACE FUNCTION rm.approve_squad_run(target uuid, plan jsonb, scopes jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE actor uuid := agent_work_user();
DECLARE bound database_identity;
DECLARE prior squad_runs;
DECLARE offer research_issue_offers;
DECLARE role_name text;
DECLARE template_id text;
DECLARE profile jsonb;
DECLARE scope jsonb;
DECLARE branch jsonb;
DECLARE branch_count integer := 0;
DECLARE branch_agent uuid;
DECLARE reviewer_agent uuid;
DECLARE max_concurrency integer;
DECLARE partial_policy text;
BEGIN
    SELECT * INTO STRICT bound FROM database_identity WHERE singleton FOR SHARE;
    template_id := plan#>>'{template,id}';
    IF target IS NULL OR bound.workspace_id IS NULL OR plan->>'workspace_id' IS DISTINCT FROM bound.workspace_id::text
        OR coalesce(plan->>'id','') !~ '^[0-9a-f]{64}$' OR pg_column_size(plan) > 131072
        OR pg_column_size(scopes) > 131072 OR jsonb_typeof(scopes) IS DISTINCT FROM 'object'
        OR template_id NOT IN ('execute-and-review', 'literature-research')
        OR plan#>'{template,version}' IS DISTINCT FROM '1'::jsonb
        OR plan#>'{template,max_rework}' IS DISTINCT FROM '1'::jsonb
        OR plan#>>'{roles,executor,agent_id}' IS NOT DISTINCT FROM plan#>>'{roles,reviewer,agent_id}'
        OR NOT (scopes ?& ARRAY['executor','reviewer']) OR (scopes - 'executor' - 'reviewer') <> '{}'::jsonb THEN
        RAISE EXCEPTION 'Invalid Squad approval' USING ERRCODE = '22023';
    END IF;
    reviewer_agent := (plan#>>'{roles,reviewer,agent_id}')::uuid;
    IF template_id = 'literature-research' THEN
        IF jsonb_typeof(plan#>'{template,max_concurrency}') IS DISTINCT FROM 'number'
            OR (plan#>>'{template,max_concurrency}') !~ '^[1-8]$' THEN
            RAISE EXCEPTION 'Invalid literature Squad concurrency limit' USING ERRCODE = '22023';
        END IF;
        max_concurrency := (plan#>>'{template,max_concurrency}')::integer;
        partial_policy := coalesce(plan#>>'{template,partial_policy}', 'require_all');
        IF partial_policy NOT IN ('require_all', 'allow_partial')
            OR jsonb_typeof(plan->'branches') IS DISTINCT FROM 'array' THEN
            RAISE EXCEPTION 'Invalid literature Squad policy or branches' USING ERRCODE = '22023';
        END IF;
        branch_count := jsonb_array_length(plan->'branches');
        IF branch_count < 2 OR branch_count > 8 THEN
            RAISE EXCEPTION 'Literature Squad requires 2 to 8 approved subquestions' USING ERRCODE = '22023';
        END IF;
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
    IF template_id = 'literature-research' THEN
        FOR branch IN SELECT * FROM jsonb_array_elements(plan->'branches') LOOP
            IF jsonb_typeof(branch) IS DISTINCT FROM 'object'
                OR coalesce(branch->>'branch_key','') !~ '^[a-z0-9][a-z0-9_-]{0,47}$'
                OR coalesce(branch->>'agent_id','') !~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                OR length(btrim(coalesce(branch->>'subquestion',''))) NOT BETWEEN 1 AND 2000 THEN
                RAISE EXCEPTION 'Invalid literature Squad branch' USING ERRCODE = '22023';
            END IF;
            branch_agent := (branch->>'agent_id')::uuid;
            IF branch_agent = reviewer_agent THEN
                RAISE EXCEPTION 'Branch researcher must be distinct from reviewer' USING ERRCODE = '22023';
            END IF;
            INSERT INTO squad_run_branches(run_id, branch_key, agent_id, subquestion)
            VALUES(target, branch->>'branch_key', branch_agent, btrim(branch->>'subquestion'));
        END LOOP;
    END IF;
    RETURN squad_run_projection(target);
END $$;

CREATE OR REPLACE FUNCTION rm.due_squad_runs(page_limit integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF page_limit IS NULL OR page_limit NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'Invalid Squad page size' USING ERRCODE = '22023';
    END IF;
    RETURN (
        SELECT coalesce(jsonb_agg(squad_run_projection(q.id) ORDER BY q.updated_at, q.id), '[]'::jsonb)
        FROM (
            SELECT r.id, r.updated_at
            FROM squad_runs r
            CROSS JOIN current_workspace_binding() b
            LEFT JOIN squad_run_steps s ON s.run_id = r.id AND s.stage = r.stage
            WHERE r.workspace_id = b.workspace_id AND r.database_id = b.database_id
              AND (
                  r.state = 'ready'
                  OR (
                      r.state = 'running'
                      AND (
                          (
                              r.plan#>>'{template,id}' = 'literature-research'
                              AND r.stage = 'execute'
                              AND (
                                  EXISTS (
                                      SELECT 1 FROM squad_run_branches br
                                      WHERE br.run_id = r.id
                                        AND (
                                            br.state = 'pending'
                                            OR (br.state = 'running' AND br.expires_at <= clock_timestamp())
                                        )
                                  )
                                  OR NOT EXISTS (
                                      SELECT 1 FROM squad_run_branches br
                                      WHERE br.run_id = r.id AND br.state IN ('pending', 'running')
                                  )
                              )
                          )
                          OR (
                              r.plan#>>'{template,id}' IS DISTINCT FROM 'literature-research'
                              OR r.stage <> 'execute'
                          ) AND s.expires_at <= clock_timestamp()
                      )
                  )
              )
            ORDER BY r.updated_at, r.id
            LIMIT page_limit
        ) q
    );
END $$;

CREATE OR REPLACE FUNCTION rm.next_squad_wakeup() RETURNS double precision
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT min(
        CASE
            WHEN r.state = 'ready' THEN 0::double precision
            WHEN r.plan#>>'{template,id}' = 'literature-research' AND r.stage = 'execute' THEN
                CASE
                    WHEN EXISTS (
                        SELECT 1 FROM squad_run_branches br
                        WHERE br.run_id = r.id AND br.state = 'pending'
                    ) OR NOT EXISTS (
                        SELECT 1 FROM squad_run_branches br
                        WHERE br.run_id = r.id AND br.state IN ('pending', 'running')
                    ) THEN 0::double precision
                    ELSE (
                        SELECT min(greatest(0, extract(epoch FROM (br.expires_at - clock_timestamp())))::double precision)
                        FROM squad_run_branches br
                        WHERE br.run_id = r.id AND br.state = 'running'
                    )
                END
            ELSE greatest(0, extract(epoch FROM (s.expires_at - clock_timestamp())))::double precision
        END
    )
    FROM squad_runs r
    CROSS JOIN current_workspace_binding() b
    LEFT JOIN squad_run_steps s ON s.run_id = r.id AND s.stage = r.stage
    WHERE r.workspace_id = b.workspace_id AND r.database_id = b.database_id
      AND r.state IN ('ready', 'running')
$$;

CREATE FUNCTION rm.begin_squad_branch(target uuid, key text, worker uuid, lease_seconds integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE branch squad_run_branches;
DECLARE running_count integer;
DECLARE max_concurrency integer;
DECLARE task_ref uuid;
DECLARE now_at timestamptz := clock_timestamp();
DECLARE expires timestamptz;
BEGIN
    IF worker IS NULL OR lease_seconds IS NULL OR lease_seconds NOT BETWEEN 1 AND 3600 THEN
        RAISE EXCEPTION 'Invalid Squad branch lease' USING ERRCODE = '22023';
    END IF;
    IF run.plan#>>'{template,id}' IS DISTINCT FROM 'literature-research'
        OR run.stage IS DISTINCT FROM 'execute' OR run.state NOT IN ('ready', 'running') THEN
        RETURN NULL;
    END IF;
    max_concurrency := (run.plan#>>'{template,max_concurrency}')::integer;
    SELECT * INTO branch FROM squad_run_branches b WHERE b.run_id = target AND b.branch_key = key FOR UPDATE;
    IF NOT FOUND OR branch.state = 'completed' OR branch.state = 'failed' THEN
        RETURN NULL;
    END IF;
    IF branch.state = 'running' AND branch.expires_at > now_at THEN
        RETURN NULL;
    END IF;
    SELECT count(*) INTO running_count FROM squad_run_branches b
    WHERE b.run_id = target AND b.state = 'running' AND b.branch_key <> key AND b.expires_at > now_at;
    IF running_count >= max_concurrency THEN
        RETURN NULL;
    END IF;
    expires := now_at + make_interval(secs => lease_seconds);
    IF branch.task_id IS NULL THEN
        INSERT INTO agent_work_items(id, workspace_id, user_id, spec)
        VALUES(gen_random_uuid(), run.workspace_id, run.user_id,
               (run.scopes->'executor') || jsonb_build_object(
                   'agent_id', branch.agent_id::text,
                   'branch_key', branch.branch_key,
                   'subquestion', branch.subquestion,
                   'attempt_no', branch.attempt_no
               ))
        RETURNING id INTO task_ref;
    ELSE
        task_ref := branch.task_id;
    END IF;
    UPDATE squad_run_branches
    SET state = 'running', task_id = task_ref, worker_id = worker,
        claimed_at = now_at, expires_at = expires, error = NULL
    WHERE run_id = target AND branch_key = key
    RETURNING * INTO branch;
    UPDATE squad_runs SET state = 'running', updated_at = now_at WHERE id = target;
    RETURN to_jsonb(branch) - 'run_id';
END $$;

CREATE FUNCTION rm.finish_squad_branch(target uuid, key text, worker uuid, result_sha256 text,
                                       payload jsonb, error text, usage jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE branch squad_run_branches;
DECLARE now_at timestamptz := clock_timestamp();
BEGIN
    IF num_nonnulls(result_sha256, error) <> 1 THEN
        RAISE EXCEPTION 'Supply either a branch receipt or an error' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO branch FROM squad_run_branches b WHERE b.run_id = target AND b.branch_key = key FOR UPDATE;
    IF NOT FOUND OR branch.state = 'completed' THEN
        RAISE EXCEPTION 'Branch is not mutable' USING ERRCODE = '23514';
    END IF;
    IF branch.state <> 'running' OR branch.worker_id IS DISTINCT FROM worker THEN
        RAISE EXCEPTION 'Branch lease mismatch' USING ERRCODE = '23514';
    END IF;
    IF error IS NULL THEN
        IF payload IS NULL OR jsonb_typeof(payload) IS DISTINCT FROM 'object'
            OR coalesce(result_sha256, '') !~ '^[0-9a-f]{64}$' THEN
            RAISE EXCEPTION 'Invalid branch completion payload' USING ERRCODE = '22023';
        END IF;
        UPDATE squad_run_branches
        SET state = 'completed', result_sha256 = finish_squad_branch.result_sha256,
            payload = finish_squad_branch.payload, error = NULL, usage = finish_squad_branch.usage,
            submitted_at = now_at
        WHERE run_id = target AND branch_key = key;
    ELSE
        UPDATE squad_run_branches
        SET state = 'failed', error = finish_squad_branch.error, usage = finish_squad_branch.usage,
            submitted_at = now_at
        WHERE run_id = target AND branch_key = key;
    END IF;
    UPDATE squad_runs SET updated_at = now_at WHERE id = target;
    RETURN squad_run_projection(target);
END $$;

CREATE FUNCTION rm.retry_squad_branch(target uuid, key text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE branch squad_run_branches;
DECLARE now_at timestamptz := clock_timestamp();
BEGIN
    IF run.stage IS DISTINCT FROM 'execute' OR run.state NOT IN ('ready', 'running') THEN
        RAISE EXCEPTION 'Squad run cannot retry a branch now' USING ERRCODE = '23514';
    END IF;
    SELECT * INTO branch FROM squad_run_branches b WHERE b.run_id = target AND b.branch_key = key FOR UPDATE;
    IF NOT FOUND OR branch.state <> 'failed' THEN
        RAISE EXCEPTION 'Only a failed branch can be retried' USING ERRCODE = '23514';
    END IF;
    UPDATE squad_run_branches
    SET state = 'pending', attempt_no = branch.attempt_no + 1,
        error = NULL, worker_id = NULL, claimed_at = NULL, expires_at = NULL, submitted_at = NULL
    WHERE run_id = target AND branch_key = key;
    UPDATE squad_runs SET updated_at = now_at WHERE id = target;
    RETURN squad_run_projection(target);
END $$;

CREATE FUNCTION rm.join_squad_branches(
    target uuid, join_task_id uuid, merged_sha256 text, result_sha256 text, context_sha256 text, worker uuid
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run squad_runs := lock_squad_run(target);
DECLARE partial_policy text;
DECLARE total_count integer;
DECLARE pending_or_running integer;
DECLARE completed_count integer;
DECLARE failed_count integer;
DECLARE scoped jsonb;
DECLARE now_at timestamptz := clock_timestamp();
BEGIN
    IF run.plan#>>'{template,id}' IS DISTINCT FROM 'literature-research'
        OR run.stage IS DISTINCT FROM 'execute' OR run.state NOT IN ('ready', 'running') THEN
        RETURN squad_run_projection(target);
    END IF;
    IF worker IS NULL OR join_task_id IS NULL
        OR coalesce(merged_sha256, '') !~ '^[0-9a-f]{64}$'
        OR coalesce(result_sha256, '') !~ '^[0-9a-f]{64}$'
        OR coalesce(context_sha256, '') !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid literature join receipt' USING ERRCODE = '22023';
    END IF;
    SELECT count(*),
           count(*) FILTER (WHERE state IN ('pending', 'running')),
           count(*) FILTER (WHERE state = 'completed'),
           count(*) FILTER (WHERE state = 'failed')
    INTO total_count, pending_or_running, completed_count, failed_count
    FROM squad_run_branches b WHERE b.run_id = target;
    IF pending_or_running > 0 THEN
        RETURN squad_run_projection(target);
    END IF;
    partial_policy := coalesce(run.plan#>>'{template,partial_policy}', 'require_all');
    IF partial_policy = 'require_all' AND failed_count > 0 THEN
        UPDATE squad_runs SET state = 'blocked', stage = 'report', outcome = 'branch_failed', updated_at = now_at
        WHERE id = target;
        RETURN squad_run_projection(target);
    END IF;
    IF completed_count = 0 THEN
        UPDATE squad_runs SET state = 'blocked', stage = 'report', outcome = 'all_branches_failed', updated_at = now_at
        WHERE id = target;
        RETURN squad_run_projection(target);
    END IF;
    scoped := (run.scopes->'executor') || jsonb_build_object(
        'context_sha256', context_sha256,
        'join_digest', merged_sha256,
        'branch_count', total_count,
        'completed_branches', completed_count
    );
    INSERT INTO agent_work_items(id, workspace_id, user_id, spec)
    VALUES(join_task_id, run.workspace_id, run.user_id, scoped);
    INSERT INTO agent_work_attempts(task_id, generation, state, worker_id, started_at, expires_at,
                                    finished_at, result_sha256, error)
    VALUES(join_task_id, 1, 'delivered', worker, now_at, now_at + interval '60 seconds',
           now_at, result_sha256, NULL);
    INSERT INTO squad_run_steps(run_id, stage, task_id, predecessor_id, predecessor_sha256,
                                worker_id, claimed_at, expires_at, submitted_at, result_sha256)
    VALUES(target, 'execute', join_task_id, NULL, NULL,
           worker, now_at, now_at + interval '60 seconds', now_at, result_sha256);
    UPDATE squad_runs SET state = 'ready', stage = 'review', updated_at = now_at WHERE id = target;
    RETURN squad_run_projection(target);
END $$;

CREATE OR REPLACE FUNCTION rm.block_squad_run(target uuid, stage_key text, reason text, worker uuid DEFAULT NULL) RETURNS jsonb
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
    IF run.state = 'running' AND NOT (
        run.plan#>>'{template,id}' = 'literature-research' AND run.stage = 'execute'
        AND NOT EXISTS (SELECT FROM squad_run_steps s WHERE s.run_id = target AND s.stage = stage_key)
    ) THEN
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

REVOKE ALL ON FUNCTION rm.begin_squad_branch(uuid,text,uuid,integer),
    rm.finish_squad_branch(uuid,text,uuid,text,jsonb,text,jsonb),
    rm.retry_squad_branch(uuid,text),
    rm.join_squad_branches(uuid,uuid,text,text,text,uuid)
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION rm.retry_squad_branch(uuid,text) TO rm_human;
GRANT EXECUTE ON FUNCTION rm.begin_squad_branch(uuid,text,uuid,integer),
    rm.finish_squad_branch(uuid,text,uuid,text,jsonb,text,jsonb),
    rm.join_squad_branches(uuid,uuid,text,text,text,uuid) TO rm_scheduler;
