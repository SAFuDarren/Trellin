-- SPDX-License-Identifier: Apache-2.0
-- Verification-gated multi-route research task dispatch, leases, admission,
-- scoped knowledge sharing, basis recheck, and coalesced researcher blockers (#365).

CREATE TABLE rm.dispatch_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    contract_sha256 rm.sha256_hex NOT NULL,
    packet_id uuid NOT NULL REFERENCES rm.formalization_packets(id),
    packet_sha256 rm.sha256_hex NOT NULL,
    statement_id uuid REFERENCES rm.lean_statements(id),
    statement_sha256 rm.sha256_hex,
    policy_id uuid REFERENCES rm.research_progress_policies(id),
    offer_id uuid REFERENCES rm.research_issue_offers(id),
    verifier_kind text NOT NULL DEFAULT 'lean-core' CHECK (length(btrim(verifier_kind)) BETWEEN 1 AND 64),
    plan_sha256 rm.sha256_hex NOT NULL,
    plan_body jsonb NOT NULL CHECK (jsonb_typeof(plan_body) = 'object'),
    basis_version_ids uuid[] NOT NULL DEFAULT '{}',
    permitted_providers text[] NOT NULL DEFAULT '{}',
    permitted_tools text[] NOT NULL DEFAULT '{}',
    max_model_calls integer NOT NULL CHECK (max_model_calls BETWEEN 0 AND 1000),
    max_parallel integer NOT NULL DEFAULT 2 CHECK (max_parallel BETWEEN 1 AND 8),
    max_attempts_per_task integer NOT NULL DEFAULT 3 CHECK (max_attempts_per_task BETWEEN 1 AND 8),
    status text NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'completed', 'stopped', 'blocked')),
    status_reason text,
    approved_by text NOT NULL CHECK (length(btrim(approved_by)) BETWEEN 1 AND 160),
    approval_reason text NOT NULL CHECK (length(btrim(approval_reason)) BETWEEN 1 AND 2000),
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (claim_id, contract_sha256) REFERENCES rm.claims(id, contract_sha256)
);
CREATE INDEX dispatch_runs_by_workspace ON rm.dispatch_runs (workspace_id, status, updated_at DESC, id);
CREATE INDEX dispatch_runs_by_claim ON rm.dispatch_runs (claim_id, approved_at DESC, id);

CREATE TABLE rm.dispatch_routes (
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    route_key text NOT NULL CHECK (route_key ~ '^[a-z][a-z0-9_-]{0,63}$'),
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    strategy text NOT NULL CHECK (length(btrim(strategy)) BETWEEN 1 AND 120),
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'refuted', 'paused', 'completed', 'retired', 'needs_recheck')),
    status_reason text,
    refutation_receipt_id uuid,
    refutation_target text,
    implication_id uuid,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, route_key)
);

CREATE TABLE rm.dispatch_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    route_key text NOT NULL,
    task_key text NOT NULL CHECK (task_key ~ '^[a-z][a-z0-9_-]{0,63}$'),
    role text NOT NULL CHECK (length(btrim(role)) BETWEEN 1 AND 64),
    required_capability text NOT NULL CHECK (length(btrim(required_capability)) BETWEEN 1 AND 64),
    target_kind text NOT NULL
        CHECK (target_kind IN ('lemma', 'reduction', 'counterexample', 'goal', 'obligation', 'custom')),
    target_proposition text NOT NULL CHECK (length(btrim(target_proposition)) BETWEEN 1 AND 4000),
    expected_artifact text NOT NULL CHECK (length(btrim(expected_artifact)) BETWEEN 1 AND 120),
    verification_rule text NOT NULL CHECK (length(btrim(verification_rule)) BETWEEN 1 AND 120),
    permitted_tools text[] NOT NULL DEFAULT '{}',
    permitted_providers text[] NOT NULL DEFAULT '{}',
    depends_on_task_keys text[] NOT NULL DEFAULT '{}',
    prerequisite_propositions text[] NOT NULL DEFAULT '{}',
    requires_non_vacuity boolean NOT NULL DEFAULT false,
    applicability_witness text,
    priority integer NOT NULL DEFAULT 0 CHECK (priority BETWEEN -100 AND 100),
    max_attempts integer NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 8),
    budget_calls integer NOT NULL DEFAULT 1 CHECK (budget_calls BETWEEN 0 AND 16),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN (
            'queued', 'leased', 'awaiting_verification', 'blocked_prerequisite',
            'verified', 'refuted', 'failed', 'needs_recheck', 'cancelled', 'unknown_outcome'
        )),
    lease_generation integer NOT NULL DEFAULT 0 CHECK (lease_generation >= 0),
    lease_owner text,
    lease_until timestamptz,
    verified_receipt_id uuid,
    verified_receipt_sha256 rm.sha256_hex,
    verified_lemma_id uuid,
    verified_basis_ids uuid[] NOT NULL DEFAULT '{}',
    contract_snapshot jsonb NOT NULL CHECK (jsonb_typeof(contract_snapshot) = 'object'),
    contract_sha256 rm.sha256_hex NOT NULL,
    status_reason text,
    unlocked_once boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, task_key),
    FOREIGN KEY (run_id, route_key) REFERENCES rm.dispatch_routes(run_id, route_key)
);
CREATE INDEX dispatch_tasks_ready ON rm.dispatch_tasks (run_id, status, priority DESC, created_at, id);

CREATE TABLE rm.dispatch_attempts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    task_id uuid NOT NULL REFERENCES rm.dispatch_tasks(id),
    generation integer NOT NULL CHECK (generation > 0),
    worker_owner text NOT NULL CHECK (length(btrim(worker_owner)) BETWEEN 1 AND 128),
    provider text,
    model_id text,
    tools_used text[] NOT NULL DEFAULT '{}',
    work_item_snapshot jsonb NOT NULL CHECK (jsonb_typeof(work_item_snapshot) = 'object'),
    work_item_sha256 rm.sha256_hex NOT NULL,
    budget_reserved boolean NOT NULL DEFAULT false,
    budget_reservation_key text UNIQUE,
    provider_dispatched_at timestamptz,
    state text NOT NULL DEFAULT 'reserved'
        CHECK (state IN ('reserved', 'completed', 'released', 'expired', 'unknown_outcome')),
    outcome text CHECK (outcome IN (
        'delivery_ready_for_verification', 'missing_prerequisite', 'candidate_refutation',
        'budget_exhausted', 'recoverable_runtime_failure', 'out_of_scope_rejected',
        'unknown_provider_outcome'
    )),
    delivery_sha256 rm.sha256_hex,
    delivery_artifact_uri text,
    delivery_payload jsonb,
    handoff jsonb,
    missing_prerequisite text,
    verification_status text
        CHECK (verification_status IN ('pending', 'admitted', 'rejected', 'refuted', 'needs_recheck')),
    verification_receipt_id uuid,
    verification_receipt_sha256 rm.sha256_hex,
    verification_reason text,
    usage jsonb,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (task_id, generation)
);
CREATE INDEX dispatch_attempts_by_run ON rm.dispatch_attempts (run_id, started_at, id);

CREATE TABLE rm.dispatch_shared_results (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    source_route_key text NOT NULL,
    source_task_id uuid NOT NULL REFERENCES rm.dispatch_tasks(id),
    proposition text NOT NULL CHECK (length(btrim(proposition)) BETWEEN 1 AND 4000),
    summary text NOT NULL CHECK (length(btrim(summary)) BETWEEN 1 AND 2000),
    receipt_id uuid NOT NULL,
    receipt_sha256 rm.sha256_hex NOT NULL,
    lemma_id uuid,
    basis_version_ids uuid[] NOT NULL DEFAULT '{}',
    sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'restricted')),
    retracted boolean NOT NULL DEFAULT false,
    retracted_reason text,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (run_id, receipt_id)
);

CREATE TABLE rm.dispatch_blockers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    blocker_key text NOT NULL CHECK (length(btrim(blocker_key)) BETWEEN 1 AND 200),
    kind text NOT NULL CHECK (kind IN (
        'scope_change', 'budget_exhausted', 'unknown_outcome_recovery',
        'basis_recheck', 'authority_required', 'final_adoption'
    )),
    goal_summary text NOT NULL CHECK (length(btrim(goal_summary)) BETWEEN 1 AND 500),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 2000),
    affected_task_ids uuid[] NOT NULL DEFAULT '{}',
    available_actions text[] NOT NULL CHECK (cardinality(available_actions) >= 1),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    repeat_count integer NOT NULL DEFAULT 1 CHECK (repeat_count >= 1),
    resolution_action text,
    resolution_actor text,
    resolution_reason text,
    resolved_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX dispatch_open_blocker_coalesce
    ON rm.dispatch_blockers (run_id, blocker_key) WHERE status = 'open';

CREATE TABLE rm.dispatch_events (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.dispatch_runs(id),
    event_type text NOT NULL CHECK (length(btrim(event_type)) BETWEEN 1 AND 80),
    route_key text,
    task_id uuid,
    attempt_id uuid,
    blocker_id uuid,
    receipt_id uuid,
    reason text,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX dispatch_events_by_run ON rm.dispatch_events (run_id, seq);
CREATE TRIGGER dispatch_events_append_only BEFORE UPDATE OR DELETE ON rm.dispatch_events
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

REVOKE ALL ON
    rm.dispatch_runs, rm.dispatch_routes, rm.dispatch_tasks, rm.dispatch_attempts,
    rm.dispatch_shared_results, rm.dispatch_blockers, rm.dispatch_events
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE FUNCTION rm.append_dispatch_event(
    p_run_id uuid,
    p_event_type text,
    p_route_key text DEFAULT NULL,
    p_task_id uuid DEFAULT NULL,
    p_attempt_id uuid DEFAULT NULL,
    p_blocker_id uuid DEFAULT NULL,
    p_receipt_id uuid DEFAULT NULL,
    p_reason text DEFAULT NULL,
    p_payload jsonb DEFAULT '{}'::jsonb
) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE new_event_id uuid;
BEGIN
    INSERT INTO dispatch_events (
        run_id, event_type, route_key, task_id, attempt_id, blocker_id, receipt_id, reason, payload
    ) VALUES (
        p_run_id, p_event_type, p_route_key, p_task_id, p_attempt_id, p_blocker_id, p_receipt_id,
        left(p_reason, 2000), coalesce(p_payload, '{}'::jsonb)
    ) RETURNING event_id INTO new_event_id;
    RETURN new_event_id;
END $$;

CREATE FUNCTION rm.upsert_dispatch_blocker(
    p_run_id uuid,
    p_blocker_key text,
    p_kind text,
    p_goal_summary text,
    p_reason text,
    p_affected_task_ids uuid[],
    p_available_actions text[]
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE existing dispatch_blockers;
DECLARE saved dispatch_blockers;
DECLARE merged_tasks uuid[];
BEGIN
    PERFORM 1 FROM dispatch_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch run not found' USING ERRCODE = 'P0002';
    END IF;
    SELECT * INTO existing FROM dispatch_blockers
    WHERE run_id = p_run_id AND blocker_key = p_blocker_key AND status = 'open'
    FOR UPDATE;
    IF FOUND THEN
        SELECT coalesce(array_agg(DISTINCT t ORDER BY t), '{}') INTO merged_tasks
        FROM unnest(coalesce(existing.affected_task_ids, '{}') || coalesce(p_affected_task_ids, '{}')) AS t;
        UPDATE dispatch_blockers
        SET repeat_count = repeat_count + 1,
            affected_task_ids = merged_tasks,
            updated_at = clock_timestamp()
        WHERE id = existing.id
        RETURNING * INTO saved;
        PERFORM append_dispatch_event(
            p_run_id, 'blocker.coalesced', NULL, NULL, NULL, saved.id, NULL, saved.reason,
            jsonb_build_object(
                'blocker_key', saved.blocker_key,
                'kind', saved.kind,
                'repeat_count', saved.repeat_count,
                'affected_task_ids', to_jsonb(saved.affected_task_ids)
            )
        );
        RETURN to_jsonb(saved);
    END IF;
    INSERT INTO dispatch_blockers (
        run_id, blocker_key, kind, goal_summary, reason, affected_task_ids, available_actions
    ) VALUES (
        p_run_id, p_blocker_key, p_kind, left(p_goal_summary, 500), left(p_reason, 2000),
        coalesce(p_affected_task_ids, '{}'), p_available_actions
    ) RETURNING * INTO saved;
    PERFORM append_dispatch_event(
        p_run_id, 'blocker.opened', NULL, NULL, NULL, saved.id, NULL, saved.reason,
        jsonb_build_object(
            'blocker_key', saved.blocker_key,
            'kind', saved.kind,
            'goal_summary', saved.goal_summary,
            'affected_task_ids', to_jsonb(saved.affected_task_ids),
            'available_actions', to_jsonb(saved.available_actions)
        )
    );
    RETURN to_jsonb(saved);
END $$;

CREATE FUNCTION rm.resolve_dispatch_blocker(
    p_blocker_id uuid,
    p_action text,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE blk dispatch_blockers;
DECLARE saved dispatch_blockers;
DECLARE target_task_id uuid;
BEGIN
    SELECT * INTO blk FROM dispatch_blockers WHERE id = p_blocker_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch blocker not found' USING ERRCODE = 'P0002';
    END IF;
    IF blk.status <> 'open' THEN
        RETURN to_jsonb(blk);
    END IF;
    IF NOT (p_action = ANY(blk.available_actions)) THEN
        RAISE EXCEPTION 'Action % is not available for this blocker', p_action USING ERRCODE = '22023';
    END IF;
    UPDATE dispatch_blockers
    SET status = 'resolved',
        resolution_action = p_action,
        resolution_actor = p_actor,
        resolution_reason = left(p_reason, 2000),
        resolved_at = clock_timestamp(),
        updated_at = clock_timestamp()
    WHERE id = blk.id
    RETURNING * INTO saved;

    -- Policy-based recovery for unknown provider outcomes:
    IF blk.kind = 'unknown_outcome_recovery' THEN
        FOREACH target_task_id IN ARRAY blk.affected_task_ids LOOP
            IF p_action = 'reconcile_retry' THEN
                UPDATE dispatch_tasks
                SET status = 'queued', status_reason = 'Reconciled by researcher for retry: ' || left(p_reason, 500),
                    updated_at = clock_timestamp()
                WHERE id = target_task_id AND status = 'unknown_outcome';
            ELSIF p_action = 'reconcile_cancel' THEN
                UPDATE dispatch_tasks
                SET status = 'cancelled', status_reason = 'Cancelled after unknown outcome: ' || left(p_reason, 500),
                    updated_at = clock_timestamp()
                WHERE id = target_task_id AND status = 'unknown_outcome';
            END IF;
        END LOOP;
    END IF;

    PERFORM append_dispatch_event(
        blk.run_id, 'blocker.resolved', NULL, NULL, NULL, saved.id, NULL, p_reason,
        jsonb_build_object('blocker_key', saved.blocker_key, 'kind', saved.kind, 'action', p_action, 'actor', p_actor)
    );
    RETURN to_jsonb(saved);
END $$;

CREATE FUNCTION rm.create_dispatch_run(
    p_workspace_id uuid,
    p_packet_id uuid,
    p_statement_id uuid,
    p_policy_id uuid,
    p_offer_id uuid,
    p_verifier_kind text,
    p_plan_sha256 text,
    p_plan_body jsonb,
    p_basis_version_ids uuid[],
    p_permitted_providers text[],
    p_permitted_tools text[],
    p_max_model_calls integer,
    p_max_parallel integer,
    p_max_attempts_per_task integer,
    p_routes jsonb,
    p_tasks jsonb,
    p_approved_by text,
    p_approval_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE bound_ws uuid;
DECLARE packet formalization_status;
DECLARE claim_row claims;
DECLARE stmt_sha text := NULL;
DECLARE run_row dispatch_runs;
DECLARE route_item jsonb;
DECLARE task_item jsonb;
DECLARE task_row dispatch_tasks;
DECLARE basis_item uuid;
BEGIN
    SELECT b.workspace_id INTO bound_ws FROM current_workspace_binding() b;
    IF bound_ws IS NULL OR bound_ws IS DISTINCT FROM p_workspace_id THEN
        RAISE EXCEPTION 'Dispatch run requires the bound workspace' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO packet FROM formalization_status p WHERE p.id = p_packet_id;
    IF NOT FOUND OR NOT packet.approved OR packet.superseded THEN
        RAISE EXCEPTION 'Dispatch run requires a current approved formalization packet' USING ERRCODE = '23514';
    END IF;
    SELECT * INTO claim_row FROM claims c WHERE c.id = packet.claim_id;
    IF NOT FOUND OR claim_row.contract_sha256 IS NULL THEN
        RAISE EXCEPTION 'Dispatch run requires a frozen claim' USING ERRCODE = '23514';
    END IF;
    PERFORM lock_live_foundation();
    PERFORM require_current_basis(packet.id, '[]'::jsonb);
    FOREACH basis_item IN ARRAY coalesce(p_basis_version_ids, '{}') LOOP
        IF EXISTS (SELECT 1 FROM formal_item_retirements r WHERE r.version_id = basis_item) THEN
            RAISE EXCEPTION 'Cannot approve dispatch run with retired basis version %', basis_item USING ERRCODE = '23514';
        END IF;
    END LOOP;
    IF p_statement_id IS NOT NULL THEN
        SELECT s.statement_sha256 INTO stmt_sha
        FROM lean_statement_status s
        WHERE s.id = p_statement_id AND s.packet_id = packet.id AND s.check_ready;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Dispatch run requires a confirmed Lean statement for this packet' USING ERRCODE = '23514';
        END IF;
    END IF;

    INSERT INTO dispatch_runs (
        workspace_id, claim_id, contract_sha256, packet_id, packet_sha256,
        statement_id, statement_sha256, policy_id, offer_id, verifier_kind,
        plan_sha256, plan_body, basis_version_ids, permitted_providers, permitted_tools,
        max_model_calls, max_parallel, max_attempts_per_task, approved_by, approval_reason
    ) VALUES (
        p_workspace_id, claim_row.id, claim_row.contract_sha256, packet.id, packet.packet_sha256,
        p_statement_id, stmt_sha, p_policy_id, p_offer_id, p_verifier_kind,
        p_plan_sha256, p_plan_body, coalesce(p_basis_version_ids, '{}'),
        coalesce(p_permitted_providers, '{}'), coalesce(p_permitted_tools, '{}'),
        p_max_model_calls, p_max_parallel, p_max_attempts_per_task, p_approved_by, p_approval_reason
    ) RETURNING * INTO run_row;

    FOR route_item IN SELECT value FROM jsonb_array_elements(p_routes) LOOP
        INSERT INTO dispatch_routes (run_id, route_key, title, strategy)
        VALUES (
            run_row.id,
            route_item ->> 'route_key',
            route_item ->> 'title',
            route_item ->> 'strategy'
        );
    END LOOP;

    FOR task_item IN SELECT value FROM jsonb_array_elements(p_tasks) LOOP
        INSERT INTO dispatch_tasks (
            run_id, route_key, task_key, role, required_capability, target_kind,
            target_proposition, expected_artifact, verification_rule,
            permitted_tools, permitted_providers, depends_on_task_keys,
            requires_non_vacuity, applicability_witness, priority, max_attempts,
            budget_calls, contract_snapshot, contract_sha256
        ) VALUES (
            run_row.id,
            task_item ->> 'route_key',
            task_item ->> 'task_key',
            task_item ->> 'role',
            task_item ->> 'required_capability',
            task_item ->> 'target_kind',
            task_item ->> 'target_proposition',
            task_item ->> 'expected_artifact',
            task_item ->> 'verification_rule',
            ARRAY(SELECT jsonb_array_elements_text(coalesce(task_item -> 'permitted_tools', '[]'::jsonb))),
            ARRAY(SELECT jsonb_array_elements_text(coalesce(task_item -> 'permitted_providers', '[]'::jsonb))),
            ARRAY(SELECT jsonb_array_elements_text(coalesce(task_item -> 'depends_on', '[]'::jsonb))),
            coalesce((task_item ->> 'requires_non_vacuity')::boolean, false),
            task_item ->> 'applicability_witness',
            coalesce((task_item ->> 'priority')::integer, 0),
            coalesce((task_item ->> 'max_attempts')::integer, p_max_attempts_per_task),
            coalesce((task_item ->> 'budget_calls')::integer, 1),
            task_item -> 'contract_snapshot',
            task_item ->> 'contract_sha256'
        ) RETURNING * INTO task_row;
    END LOOP;

    -- Verify task dependency graph references valid task_keys and is acyclic.
    IF EXISTS (
        SELECT 1
        FROM dispatch_tasks t, unnest(t.depends_on_task_keys) AS dep
        WHERE t.run_id = run_row.id
          AND NOT EXISTS (
              SELECT 1 FROM dispatch_tasks target
              WHERE target.run_id = run_row.id AND target.task_key = dep
          )
    ) THEN
        RAISE EXCEPTION 'Dispatch task depends on an unknown task_key' USING ERRCODE = '22023';
    END IF;
    IF EXISTS (
        WITH RECURSIVE walk(origin, current_key) AS (
            SELECT t.task_key, dep
            FROM dispatch_tasks t, unnest(t.depends_on_task_keys) AS dep
            WHERE t.run_id = run_row.id
            UNION
            SELECT w.origin, dep
            FROM walk w
            JOIN dispatch_tasks t ON t.run_id = run_row.id AND t.task_key = w.current_key
            CROSS JOIN LATERAL unnest(t.depends_on_task_keys) AS dep
        )
        SELECT 1 FROM walk WHERE origin = current_key
    ) THEN
        RAISE EXCEPTION 'Dispatch task dependencies must be acyclic' USING ERRCODE = '23514';
    END IF;

    PERFORM append_dispatch_event(
        run_row.id, 'run.created', NULL, NULL, NULL, NULL, NULL, p_approval_reason,
        jsonb_build_object(
            'plan_sha256', run_row.plan_sha256,
            'claim_id', run_row.claim_id,
            'packet_id', run_row.packet_id,
            'statement_id', run_row.statement_id,
            'max_model_calls', run_row.max_model_calls
        )
    );
    RETURN (SELECT rm.snapshot_dispatch_run(run_row.id));
END $$;

CREATE FUNCTION rm.recheck_dispatch_run_basis(p_run_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run_row dispatch_runs;
DECLARE claim_title text;
DECLARE retired_run_basis uuid[];
DECLARE affected_tasks uuid[] := '{}';
DECLARE affected_routes text[] := '{}';
DECLARE t_row dispatch_tasks;
BEGIN
    SELECT * INTO run_row FROM dispatch_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch run not found' USING ERRCODE = 'P0002';
    END IF;
    SELECT title INTO claim_title FROM claims WHERE id = run_row.claim_id;

    SELECT coalesce(array_agg(DISTINCT r.version_id), '{}') INTO retired_run_basis
    FROM formal_item_retirements r
    WHERE r.version_id = ANY(run_row.basis_version_ids);

    -- Retract any shared results whose basis contains a retired version (leaving history intact).
    UPDATE dispatch_shared_results s
    SET retracted = true,
        retracted_reason = 'Referenced basis version was withdrawn/retired.'
    WHERE s.run_id = p_run_id
      AND NOT s.retracted
      AND EXISTS (
          SELECT 1 FROM formal_item_retirements r
          WHERE r.version_id = ANY(s.basis_version_ids)
             OR r.version_id = ANY(run_row.basis_version_ids)
      );

    -- Mark verified/active tasks affected by retired premises (or retracted shared results) as needs_recheck.
    FOR t_row IN
        SELECT * FROM dispatch_tasks
        WHERE run_id = p_run_id
          AND status IN ('verified', 'queued', 'blocked_prerequisite', 'awaiting_verification')
          AND (
              cardinality(retired_run_basis) > 0
              OR EXISTS (
                  SELECT 1 FROM formal_item_retirements r
                  WHERE r.version_id = ANY(verified_basis_ids)
              )
              OR EXISTS (
                  SELECT 1 FROM dispatch_shared_results s
                  WHERE s.source_task_id = dispatch_tasks.id AND s.retracted
              )
          )
        FOR UPDATE
    LOOP
        UPDATE dispatch_tasks
        SET status = 'needs_recheck',
            status_reason = 'Withdrawn premise or retracted dependency requires recheck before reuse or continuation.',
            updated_at = clock_timestamp()
        WHERE id = t_row.id;

        UPDATE dispatch_attempts
        SET verification_status = 'needs_recheck',
            verification_reason = 'Withdrawn premise or retracted dependency requires recheck.'
        WHERE task_id = t_row.id AND verification_status = 'admitted';

        affected_tasks := array_append(affected_tasks, t_row.id);
        affected_routes := array_append(affected_routes, t_row.route_key);

        PERFORM append_dispatch_event(
            p_run_id, 'task.needs_recheck', t_row.route_key, t_row.id, NULL, NULL,
            t_row.verified_receipt_id,
            'Withdrawn premise or retracted dependency marked task for recheck.',
            jsonb_build_object('retired_basis', to_jsonb(retired_run_basis))
        );
    END LOOP;

    -- Transitive invalidation: any downstream task depending on a needs_recheck task is also marked needs_recheck.
    LOOP
        EXIT WHEN NOT EXISTS (
            SELECT 1 FROM dispatch_tasks dt
            WHERE dt.run_id = p_run_id
              AND dt.status IN ('verified', 'queued', 'blocked_prerequisite', 'awaiting_verification')
              AND EXISTS (
                  SELECT 1 FROM unnest(dt.depends_on_task_keys) AS dep_key
                  JOIN dispatch_tasks dep ON dep.run_id = dt.run_id AND dep.task_key = dep_key
                  WHERE dep.status = 'needs_recheck'
              )
        );
        FOR t_row IN
            SELECT dt.* FROM dispatch_tasks dt
            WHERE dt.run_id = p_run_id
              AND dt.status IN ('verified', 'queued', 'blocked_prerequisite', 'awaiting_verification')
              AND EXISTS (
                  SELECT 1 FROM unnest(dt.depends_on_task_keys) AS dep_key
                  JOIN dispatch_tasks dep ON dep.run_id = dt.run_id AND dep.task_key = dep_key
                  WHERE dep.status = 'needs_recheck'
              )
            FOR UPDATE OF dt
        LOOP
            UPDATE dispatch_tasks
            SET status = 'needs_recheck',
                status_reason = 'Upstream dependency requires recheck; stale reuse prevented.',
                updated_at = clock_timestamp()
            WHERE id = t_row.id;
            UPDATE dispatch_attempts
            SET verification_status = 'needs_recheck',
                verification_reason = 'Upstream dependency requires recheck.'
            WHERE task_id = t_row.id AND verification_status = 'admitted';
            UPDATE dispatch_shared_results
            SET retracted = true,
                retracted_reason = 'Upstream dependency requires recheck.'
            WHERE source_task_id = t_row.id AND NOT retracted;
            affected_tasks := array_append(affected_tasks, t_row.id);
            affected_routes := array_append(affected_routes, t_row.route_key);
            PERFORM append_dispatch_event(
                p_run_id, 'task.needs_recheck', t_row.route_key, t_row.id, NULL, NULL,
                t_row.verified_receipt_id,
                'Upstream dependency requires recheck.',
                jsonb_build_object('transitive', true)
            );
        END LOOP;
    END LOOP;

    IF cardinality(affected_tasks) > 0 THEN
        UPDATE dispatch_routes
        SET status = 'needs_recheck',
            status_reason = 'Route depends on withdrawn premise.',
            updated_at = clock_timestamp()
        WHERE run_id = p_run_id AND route_key = ANY(affected_routes) AND status = 'open';

        PERFORM upsert_dispatch_blocker(
            p_run_id,
            'basis_recheck:' || p_run_id::text,
            'basis_recheck',
            coalesce(claim_title, 'Research goal'),
            'A used premise was withdrawn; affected tasks and verified results require recheck before reuse.',
            affected_tasks,
            ARRAY['reapprove_scope', 'stop_run']
        );
    END IF;

    RETURN jsonb_build_object(
        'run_id', p_run_id,
        'retired_basis_ids', to_jsonb(retired_run_basis),
        'affected_task_ids', to_jsonb(affected_tasks)
    );
END $$;

CREATE FUNCTION rm.retract_dispatch_shared_result(
    p_shared_id uuid,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE shared_row dispatch_shared_results;
BEGIN
    SELECT * INTO shared_row FROM dispatch_shared_results WHERE id = p_shared_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Shared dispatch result not found' USING ERRCODE = 'P0002';
    END IF;
    UPDATE dispatch_shared_results
    SET retracted = true,
        retracted_reason = left(p_reason, 2000)
    WHERE id = p_shared_id;
    PERFORM append_dispatch_event(
        shared_row.run_id, 'shared_result.retracted', shared_row.source_route_key,
        shared_row.source_task_id, NULL, NULL, shared_row.receipt_id, p_reason,
        jsonb_build_object('shared_id', p_shared_id, 'proposition', shared_row.proposition)
    );
    RETURN recheck_dispatch_run_basis(shared_row.run_id);
END $$;

CREATE FUNCTION rm.set_dispatch_run_status(
    p_run_id uuid,
    p_status text,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run_row dispatch_runs;
BEGIN
    IF p_status NOT IN ('active', 'paused', 'stopped') THEN
        RAISE EXCEPTION 'Run status transition must be active, paused, or stopped' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO run_row FROM dispatch_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch run not found' USING ERRCODE = 'P0002';
    END IF;
    IF p_status = 'active' THEN
        PERFORM require_current_basis(run_row.packet_id, '[]'::jsonb);
        IF EXISTS (
            SELECT 1 FROM formal_item_retirements r WHERE r.version_id = ANY(run_row.basis_version_ids)
        ) THEN
            PERFORM recheck_dispatch_run_basis(p_run_id);
            RAISE EXCEPTION 'Cannot resume run while approved basis has withdrawn premises' USING ERRCODE = '23514';
        END IF;
    END IF;
    UPDATE dispatch_runs
    SET status = p_status, status_reason = left(p_reason, 2000), updated_at = clock_timestamp()
    WHERE id = p_run_id;
    PERFORM append_dispatch_event(
        p_run_id, 'run.status_changed', NULL, NULL, NULL, NULL, NULL, p_reason,
        jsonb_build_object('from', run_row.status, 'to', p_status, 'actor', p_actor)
    );
    RETURN (SELECT rm.snapshot_dispatch_run(p_run_id));
END $$;

CREATE FUNCTION rm.expire_dispatch_leases(p_run_id uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run_row dispatch_runs;
DECLARE claim_title text;
DECLARE t_row dispatch_tasks;
DECLARE a_row dispatch_attempts;
DECLARE expired_count integer := 0;
BEGIN
    SELECT * INTO run_row FROM dispatch_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 0;
    END IF;
    SELECT title INTO claim_title FROM claims WHERE id = run_row.claim_id;

    FOR t_row IN
        SELECT * FROM dispatch_tasks
        WHERE run_id = p_run_id AND status = 'leased' AND lease_until <= clock_timestamp()
        FOR UPDATE SKIP LOCKED
    LOOP
        expired_count := expired_count + 1;
        SELECT * INTO a_row FROM dispatch_attempts
        WHERE task_id = t_row.id AND generation = t_row.lease_generation
        FOR UPDATE;

        IF FOUND AND a_row.state = 'reserved' AND a_row.provider_dispatched_at IS NOT NULL THEN
            -- Provider call started with unknown outcome: retain budget reservation and surface blocker!
            UPDATE dispatch_attempts
            SET state = 'unknown_outcome',
                outcome = 'unknown_provider_outcome',
                finished_at = clock_timestamp()
            WHERE id = a_row.id;

            UPDATE dispatch_tasks
            SET status = 'unknown_outcome',
                lease_owner = NULL,
                lease_until = NULL,
                status_reason = 'Provider call outcome unknown after lease expiry; reservation retained for policy recovery.',
                updated_at = clock_timestamp()
            WHERE id = t_row.id;

            PERFORM append_dispatch_event(
                p_run_id, 'attempt.unknown_outcome', t_row.route_key, t_row.id, a_row.id, NULL, NULL,
                'Provider call outcome unknown after lease expiry.',
                jsonb_build_object('generation', a_row.generation, 'budget_reserved', a_row.budget_reserved)
            );
            PERFORM upsert_dispatch_blocker(
                p_run_id,
                'unknown_outcome:' || t_row.id::text,
                'unknown_outcome_recovery',
                coalesce(claim_title, 'Research goal'),
                'Provider call on task ' || t_row.task_key || ' timed out with unknown outcome; budget reservation retained.',
                ARRAY[t_row.id],
                ARRAY['reconcile_retry', 'reconcile_cancel']
            );
        ELSE
            IF FOUND AND a_row.state = 'reserved' THEN
                UPDATE dispatch_attempts
                SET state = 'expired',
                    outcome = 'recoverable_runtime_failure',
                    budget_reserved = false,
                    finished_at = clock_timestamp()
                WHERE id = a_row.id;
            END IF;

            IF t_row.lease_generation < t_row.max_attempts THEN
                UPDATE dispatch_tasks
                SET status = 'queued',
                    lease_owner = NULL,
                    lease_until = NULL,
                    status_reason = 'Lease expired before provider dispatch; requeued under retry policy.',
                    updated_at = clock_timestamp()
                WHERE id = t_row.id;
                PERFORM append_dispatch_event(
                    p_run_id, 'lease.expired_requeued', t_row.route_key, t_row.id, a_row.id, NULL, NULL,
                    'Lease expired before provider dispatch; requeued.',
                    jsonb_build_object('generation', t_row.lease_generation, 'max_attempts', t_row.max_attempts)
                );
            ELSE
                UPDATE dispatch_tasks
                SET status = 'failed',
                    lease_owner = NULL,
                    lease_until = NULL,
                    status_reason = 'Exhausted max_attempts after lease expiry.',
                    updated_at = clock_timestamp()
                WHERE id = t_row.id;
                PERFORM append_dispatch_event(
                    p_run_id, 'task.failed', t_row.route_key, t_row.id, a_row.id, NULL, NULL,
                    'Exhausted retry attempts after lease expiry.',
                    jsonb_build_object('generation', t_row.lease_generation)
                );
            END IF;
        END IF;
    END LOOP;
    RETURN expired_count;
END $$;

CREATE FUNCTION rm.claim_dispatch_task(
    p_run_id uuid,
    p_worker_owner text,
    p_lease_seconds integer DEFAULT 120,
    p_capabilities text[] DEFAULT NULL,
    p_route_key text DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE run_row dispatch_runs;
DECLARE claim_title text;
DECLARE t_row dispatch_tasks;
DECLARE route_row dispatch_routes;
DECLARE attempt_row dispatch_attempts;
DECLARE used_calls integer;
DECLARE next_gen integer;
BEGIN
    SELECT * INTO run_row FROM dispatch_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND OR run_row.status <> 'active' THEN
        RETURN NULL;
    END IF;

    -- Recheck retired basis items before dispatching any task.
    IF EXISTS (
        SELECT 1 FROM formal_item_retirements r WHERE r.version_id = ANY(run_row.basis_version_ids)
    ) THEN
        PERFORM recheck_dispatch_run_basis(p_run_id);
        RETURN NULL;
    END IF;

    -- Sweep any expired leases first.
    PERFORM expire_dispatch_leases(p_run_id);

    SELECT title INTO claim_title FROM claims WHERE id = run_row.claim_id;

    SELECT t.* INTO t_row
    FROM dispatch_tasks t
    JOIN dispatch_routes rt ON rt.run_id = t.run_id AND rt.route_key = t.route_key
    WHERE t.run_id = p_run_id
      AND t.status = 'queued'
      AND rt.status = 'open'
      AND t.lease_generation < t.max_attempts
      AND (p_route_key IS NULL OR t.route_key = p_route_key)
      AND (p_capabilities IS NULL OR cardinality(p_capabilities) = 0 OR t.required_capability = ANY(p_capabilities))
      AND NOT EXISTS (
          SELECT 1
          FROM unnest(t.depends_on_task_keys) AS dep_key
          LEFT JOIN dispatch_tasks dep ON dep.run_id = t.run_id AND dep.task_key = dep_key
          WHERE dep.id IS NULL
             OR dep.status <> 'verified'
             OR EXISTS (
                 SELECT 1 FROM formal_item_retirements r
                 WHERE r.version_id = ANY(dep.verified_basis_ids)
             )
      )
      AND NOT EXISTS (
          SELECT 1
          FROM unnest(t.prerequisite_propositions) AS req_prop
          WHERE NOT EXISTS (
              SELECT 1 FROM dispatch_shared_results s
              WHERE s.run_id = t.run_id
                AND s.proposition = req_prop
                AND NOT s.retracted
                AND NOT EXISTS (
                    SELECT 1 FROM formal_item_retirements r
                    WHERE r.version_id = ANY(s.basis_version_ids)
                )
          )
      )
    ORDER BY t.priority DESC, t.created_at ASC, t.id ASC
    FOR UPDATE OF t SKIP LOCKED
    LIMIT 1;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    SELECT coalesce(sum(
        CASE WHEN a.budget_reserved THEN greatest(dt.budget_calls, 1) ELSE 0 END
    ), 0) INTO used_calls
    FROM dispatch_attempts a
    JOIN dispatch_tasks dt ON dt.id = a.task_id
    WHERE a.run_id = p_run_id;

    IF t_row.budget_calls > 0 AND used_calls + t_row.budget_calls > run_row.max_model_calls THEN
        PERFORM upsert_dispatch_blocker(
            p_run_id,
            'budget_exhausted:' || p_run_id::text,
            'budget_exhausted',
            coalesce(claim_title, 'Research goal'),
            'Remaining model budget is exhausted for queued task ' || t_row.task_key || '.',
            ARRAY[t_row.id],
            ARRAY['increase_budget', 'stop_run']
        );
        RETURN NULL;
    END IF;

    next_gen := t_row.lease_generation + 1;
    UPDATE dispatch_tasks
    SET status = 'leased',
        lease_generation = next_gen,
        lease_owner = p_worker_owner,
        lease_until = clock_timestamp() + make_interval(secs => greatest(p_lease_seconds, 1)),
        updated_at = clock_timestamp()
    WHERE id = t_row.id
    RETURNING * INTO t_row;

    INSERT INTO dispatch_attempts (
        run_id, task_id, generation, worker_owner,
        work_item_snapshot, work_item_sha256,
        budget_reserved, budget_reservation_key, state
    ) VALUES (
        p_run_id, t_row.id, next_gen, p_worker_owner,
        t_row.contract_snapshot, t_row.contract_sha256,
        (t_row.budget_calls > 0),
        p_run_id::text || ':' || t_row.id::text || ':' || next_gen::text,
        'reserved'
    ) RETURNING * INTO attempt_row;

    SELECT * INTO route_row FROM dispatch_routes WHERE run_id = p_run_id AND route_key = t_row.route_key;

    PERFORM append_dispatch_event(
        p_run_id, 'task.leased', t_row.route_key, t_row.id, attempt_row.id, NULL, NULL,
        'Task leased and budget reserved before execution.',
        jsonb_build_object(
            'task_key', t_row.task_key,
            'generation', next_gen,
            'worker_owner', p_worker_owner,
            'budget_reserved', attempt_row.budget_reserved,
            'work_item_sha256', attempt_row.work_item_sha256
        )
    );

    RETURN jsonb_build_object(
        'run', to_jsonb(run_row),
        'route', to_jsonb(route_row),
        'task', to_jsonb(t_row),
        'attempt', to_jsonb(attempt_row)
    );
END $$;

CREATE FUNCTION rm.mark_dispatch_attempt_dispatched(
    p_attempt_id uuid,
    p_worker_owner text,
    p_provider text,
    p_model_id text,
    p_tools_used text[]
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE a_row dispatch_attempts;
BEGIN
    SELECT * INTO a_row FROM dispatch_attempts WHERE id = p_attempt_id FOR UPDATE;
    IF NOT FOUND OR a_row.state <> 'reserved' OR a_row.worker_owner <> p_worker_owner THEN
        RAISE EXCEPTION 'Active reserved dispatch attempt is required' USING ERRCODE = '23514';
    END IF;
    UPDATE dispatch_attempts
    SET provider = p_provider,
        model_id = p_model_id,
        tools_used = coalesce(p_tools_used, '{}'),
        provider_dispatched_at = coalesce(provider_dispatched_at, clock_timestamp())
    WHERE id = a_row.id
    RETURNING * INTO a_row;
    RETURN to_jsonb(a_row);
END $$;

CREATE FUNCTION rm.record_dispatch_attempt_outcome(
    p_attempt_id uuid,
    p_worker_owner text,
    p_outcome text,
    p_reason text DEFAULT NULL,
    p_delivery_sha256 text DEFAULT NULL,
    p_delivery_artifact_uri text DEFAULT NULL,
    p_delivery_payload jsonb DEFAULT NULL,
    p_handoff jsonb DEFAULT NULL,
    p_missing_prerequisite text DEFAULT NULL,
    p_usage jsonb DEFAULT NULL,
    p_recover_owner boolean DEFAULT false
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE a_row dispatch_attempts;
DECLARE t_row dispatch_tasks;
DECLARE run_row dispatch_runs;
DECLARE claim_title text;
DECLARE prereqs text[];
BEGIN
    SELECT * INTO a_row FROM dispatch_attempts WHERE id = p_attempt_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch attempt not found' USING ERRCODE = 'P0002';
    END IF;
    SELECT * INTO t_row FROM dispatch_tasks WHERE id = a_row.task_id FOR UPDATE;
    SELECT * INTO run_row FROM dispatch_runs WHERE id = a_row.run_id FOR UPDATE;

    -- Idempotent completion replay (e.g. restart immediately after completion):
    IF a_row.state = 'completed'
        AND a_row.outcome = p_outcome
        AND a_row.delivery_sha256 IS NOT DISTINCT FROM p_delivery_sha256 THEN
        RETURN jsonb_build_object('attempt', to_jsonb(a_row), 'task', to_jsonb(t_row), 'replayed', true);
    END IF;

    IF a_row.state <> 'reserved' THEN
        RAISE EXCEPTION 'Dispatch attempt % is no longer active (state=%)', a_row.id, a_row.state USING ERRCODE = '23514';
    END IF;
    IF NOT p_recover_owner AND a_row.worker_owner <> p_worker_owner THEN
        RAISE EXCEPTION 'Worker lease owner mismatch' USING ERRCODE = '42501';
    END IF;

    IF p_outcome IN ('delivery_ready_for_verification', 'candidate_refutation') THEN
        UPDATE dispatch_attempts
        SET state = 'completed',
            outcome = p_outcome,
            delivery_sha256 = p_delivery_sha256,
            delivery_artifact_uri = p_delivery_artifact_uri,
            delivery_payload = p_delivery_payload,
            handoff = p_handoff,
            verification_status = 'pending',
            usage = p_usage,
            finished_at = clock_timestamp()
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        UPDATE dispatch_tasks
        SET status = 'awaiting_verification',
            lease_owner = NULL,
            lease_until = NULL,
            status_reason = coalesce(left(p_reason, 1000), 'Delivery ready for independent verification.'),
            updated_at = clock_timestamp()
        WHERE id = t_row.id
        RETURNING * INTO t_row;

        PERFORM append_dispatch_event(
            run_row.id, 'attempt.delivered', t_row.route_key, t_row.id, a_row.id, NULL, NULL, p_reason,
            jsonb_build_object(
                'outcome', p_outcome,
                'delivery_sha256', p_delivery_sha256,
                'handoff', coalesce(p_handoff, '{}'::jsonb)
            )
        );
    ELSIF p_outcome = 'missing_prerequisite' THEN
        IF p_missing_prerequisite IS NULL OR length(btrim(p_missing_prerequisite)) = 0 THEN
            RAISE EXCEPTION 'missing_prerequisite outcome requires a prerequisite proposition' USING ERRCODE = '22023';
        END IF;
        UPDATE dispatch_attempts
        SET state = 'released',
            outcome = 'missing_prerequisite',
            missing_prerequisite = btrim(p_missing_prerequisite),
            handoff = p_handoff,
            usage = p_usage,
            finished_at = clock_timestamp()
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        SELECT coalesce(array_agg(DISTINCT p ORDER BY p), '{}') INTO prereqs
        FROM unnest(coalesce(t_row.prerequisite_propositions, '{}') || ARRAY[btrim(p_missing_prerequisite)]) AS p;

        -- If prerequisite is ALREADY verified and non-retracted, immediately requeue; else block!
        IF EXISTS (
            SELECT 1 FROM dispatch_shared_results s
            WHERE s.run_id = run_row.id AND s.proposition = btrim(p_missing_prerequisite) AND NOT s.retracted
        ) THEN
            UPDATE dispatch_tasks
            SET status = 'queued',
                prerequisite_propositions = prereqs,
                lease_owner = NULL,
                lease_until = NULL,
                status_reason = 'Prerequisite already verified; ready for retry.',
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        ELSE
            UPDATE dispatch_tasks
            SET status = 'blocked_prerequisite',
                prerequisite_propositions = prereqs,
                lease_owner = NULL,
                lease_until = NULL,
                status_reason = coalesce(left(p_reason, 1000), 'Waiting for missing prerequisite verification.'),
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        END IF;

        PERFORM append_dispatch_event(
            run_row.id, 'task.missing_prerequisite', t_row.route_key, t_row.id, a_row.id, NULL, NULL, p_reason,
            jsonb_build_object('missing_prerequisite', btrim(p_missing_prerequisite))
        );
    ELSIF p_outcome = 'out_of_scope_rejected' THEN
        UPDATE dispatch_attempts
        SET state = 'released',
            outcome = 'out_of_scope_rejected',
            budget_reserved = false,
            finished_at = clock_timestamp()
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        UPDATE dispatch_tasks
        SET status = 'failed',
            lease_owner = NULL,
            lease_until = NULL,
            status_reason = coalesce(left(p_reason, 1000), 'Rejected out-of-scope provider or tool before dispatch.'),
            updated_at = clock_timestamp()
        WHERE id = t_row.id
        RETURNING * INTO t_row;

        PERFORM append_dispatch_event(
            run_row.id, 'attempt.out_of_scope_rejected', t_row.route_key, t_row.id, a_row.id, NULL, NULL, p_reason,
            '{}'::jsonb
        );
    ELSIF p_outcome = 'budget_exhausted' THEN
        SELECT title INTO claim_title FROM claims WHERE id = run_row.claim_id;
        UPDATE dispatch_attempts
        SET state = 'released',
            outcome = 'budget_exhausted',
            budget_reserved = (provider_dispatched_at IS NOT NULL),
            finished_at = clock_timestamp()
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        UPDATE dispatch_tasks
        SET status = 'queued',
            lease_owner = NULL,
            lease_until = NULL,
            status_reason = coalesce(left(p_reason, 1000), 'Paused pending additional budget.'),
            updated_at = clock_timestamp()
        WHERE id = t_row.id
        RETURNING * INTO t_row;

        PERFORM upsert_dispatch_blocker(
            run_row.id,
            'budget_exhausted:' || run_row.id::text,
            'budget_exhausted',
            coalesce(claim_title, 'Research goal'),
            coalesce(p_reason, 'Run budget exhausted.'),
            ARRAY[t_row.id],
            ARRAY['increase_budget', 'stop_run']
        );
    ELSE
        -- recoverable_runtime_failure
        UPDATE dispatch_attempts
        SET state = 'released',
            outcome = 'recoverable_runtime_failure',
            budget_reserved = (provider_dispatched_at IS NOT NULL),
            usage = p_usage,
            finished_at = clock_timestamp()
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        IF t_row.lease_generation < t_row.max_attempts THEN
            UPDATE dispatch_tasks
            SET status = 'queued',
                lease_owner = NULL,
                lease_until = NULL,
                status_reason = coalesce(left(p_reason, 1000), 'Recoverable runtime failure; requeued under retry policy.'),
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        ELSE
            UPDATE dispatch_tasks
            SET status = 'failed',
                lease_owner = NULL,
                lease_until = NULL,
                status_reason = coalesce(left(p_reason, 1000), 'Exhausted retries after runtime failure.'),
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        END IF;

        PERFORM append_dispatch_event(
            run_row.id, 'attempt.released', t_row.route_key, t_row.id, a_row.id, NULL, NULL, p_reason,
            jsonb_build_object('generation', a_row.generation, 'task_status', t_row.status)
        );
    END IF;

    RETURN jsonb_build_object('attempt', to_jsonb(a_row), 'task', to_jsonb(t_row), 'replayed', false);
END $$;

CREATE FUNCTION rm.record_dispatch_verification(
    p_attempt_id uuid,
    p_verdict text,
    p_reason text,
    p_receipt_id uuid DEFAULT NULL,
    p_receipt_sha256 text DEFAULT NULL,
    p_lemma_id uuid DEFAULT NULL,
    p_used_basis_ids uuid[] DEFAULT '{}',
    p_summary text DEFAULT NULL,
    p_retryable boolean DEFAULT false
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE a_row dispatch_attempts;
DECLARE t_row dispatch_tasks;
DECLARE run_row dispatch_runs;
DECLARE claim_row claims;
DECLARE unlocked_ids uuid[] := '{}';
DECLARE unblocked_ids uuid[] := '{}';
DECLARE candidate dispatch_tasks;
BEGIN
    IF p_verdict NOT IN ('admitted', 'rejected', 'refuted') THEN
        RAISE EXCEPTION 'Verification verdict must be admitted, rejected, or refuted' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO a_row FROM dispatch_attempts WHERE id = p_attempt_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Dispatch attempt not found' USING ERRCODE = 'P0002';
    END IF;
    SELECT * INTO t_row FROM dispatch_tasks WHERE id = a_row.task_id FOR UPDATE;
    SELECT * INTO run_row FROM dispatch_runs WHERE id = a_row.run_id FOR UPDATE;
    SELECT * INTO claim_row FROM claims WHERE id = run_row.claim_id;

    -- Idempotent verification replay once a terminal verdict (admitted/refuted) is committed.
    IF a_row.verification_status IN ('admitted', 'refuted')
        OR (a_row.verification_status = p_verdict
            AND a_row.verification_receipt_id IS NOT DISTINCT FROM p_receipt_id) THEN
        RETURN jsonb_build_object(
            'attempt', to_jsonb(a_row),
            'task', to_jsonb(t_row),
            'unlocked_task_ids', '[]'::jsonb,
            'unblocked_task_ids', '[]'::jsonb,
            'replayed', true
        );
    END IF;

    -- Re-check approved basis & retracted dependencies at admission time!
    IF p_verdict = 'admitted' AND EXISTS (
        SELECT 1 FROM formal_item_retirements r
        WHERE r.version_id = ANY(run_row.basis_version_ids || coalesce(p_used_basis_ids, '{}'))
    ) THEN
        PERFORM recheck_dispatch_run_basis(run_row.id);
        SELECT * INTO a_row FROM dispatch_attempts WHERE id = p_attempt_id;
        SELECT * INTO t_row FROM dispatch_tasks WHERE id = a_row.task_id;
        RETURN jsonb_build_object(
            'attempt', to_jsonb(a_row),
            'task', to_jsonb(t_row),
            'unlocked_task_ids', '[]'::jsonb,
            'unblocked_task_ids', '[]'::jsonb,
            'replayed', false,
            'blocked_by_recheck', true
        );
    END IF;

    IF p_verdict = 'admitted' THEN
        IF p_receipt_id IS NULL OR p_receipt_sha256 IS NULL THEN
            RAISE EXCEPTION 'Admitted verification requires receipt_id and receipt_sha256' USING ERRCODE = '22023';
        END IF;
        UPDATE dispatch_attempts
        SET verification_status = 'admitted',
            verification_receipt_id = p_receipt_id,
            verification_receipt_sha256 = p_receipt_sha256,
            verification_reason = left(p_reason, 2000)
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        UPDATE dispatch_tasks
        SET status = 'verified',
            verified_receipt_id = p_receipt_id,
            verified_receipt_sha256 = p_receipt_sha256,
            verified_lemma_id = p_lemma_id,
            verified_basis_ids = coalesce(p_used_basis_ids, '{}'),
            status_reason = left(p_reason, 1000),
            updated_at = clock_timestamp()
        WHERE id = t_row.id
        RETURNING * INTO t_row;

        INSERT INTO dispatch_shared_results (
            run_id, source_route_key, source_task_id, proposition, summary,
            receipt_id, receipt_sha256, lemma_id, basis_version_ids, sensitivity
        ) VALUES (
            run_row.id, t_row.route_key, t_row.id, t_row.target_proposition,
            coalesce(left(p_summary, 2000), 'Verified ' || t_row.target_kind || ': ' || left(t_row.target_proposition, 400)),
            p_receipt_id, p_receipt_sha256, p_lemma_id,
            coalesce(p_used_basis_ids, '{}'),
            claim_row.sensitivity
        ) ON CONFLICT (run_id, receipt_id) DO NOTHING;

        PERFORM append_dispatch_event(
            run_row.id, 'task.verified', t_row.route_key, t_row.id, a_row.id, NULL, p_receipt_id, p_reason,
            jsonb_build_object(
                'task_key', t_row.task_key,
                'target_kind', t_row.target_kind,
                'lemma_id', p_lemma_id,
                'receipt_sha256', p_receipt_sha256
            )
        );

        -- Unblock any blocked_prerequisite tasks whose prerequisites are now all verified!
        FOR candidate IN
            SELECT dt.* FROM dispatch_tasks dt
            JOIN dispatch_routes dr ON dr.run_id = dt.run_id AND dr.route_key = dt.route_key
            WHERE dt.run_id = run_row.id
              AND dt.status = 'blocked_prerequisite'
              AND dr.status = 'open'
              AND NOT EXISTS (
                  SELECT 1 FROM unnest(dt.prerequisite_propositions) AS req_prop
                  WHERE NOT EXISTS (
                      SELECT 1 FROM dispatch_shared_results s
                      WHERE s.run_id = run_row.id AND s.proposition = req_prop AND NOT s.retracted
                  )
              )
            ORDER BY dt.priority DESC, dt.created_at, dt.id
            FOR UPDATE OF dt
        LOOP
            UPDATE dispatch_tasks
            SET status = 'queued',
                status_reason = 'Required prerequisite verified by ' || t_row.task_key || '.',
                updated_at = clock_timestamp()
            WHERE id = candidate.id;
            unblocked_ids := array_append(unblocked_ids, candidate.id);
            PERFORM append_dispatch_event(
                run_row.id, 'task.prerequisite_satisfied', candidate.route_key, candidate.id,
                NULL, NULL, p_receipt_id,
                'Prerequisite satisfied by verified task ' || t_row.task_key || '.',
                jsonb_build_object('satisfied_by_task_id', t_row.id, 'task_key', candidate.task_key)
            );
        END LOOP;

        -- Unlock downstream dependent tasks EXACTLY ONCE!
        FOR candidate IN
            SELECT dt.* FROM dispatch_tasks dt
            JOIN dispatch_routes dr ON dr.run_id = dt.run_id AND dr.route_key = dt.route_key
            WHERE dt.run_id = run_row.id
              AND dt.status = 'queued'
              AND NOT dt.unlocked_once
              AND dr.status = 'open'
              AND t_row.task_key = ANY(dt.depends_on_task_keys)
              AND NOT EXISTS (
                  SELECT 1
                  FROM unnest(dt.depends_on_task_keys) AS dep_key
                  JOIN dispatch_tasks dep ON dep.run_id = dt.run_id AND dep.task_key = dep_key
                  WHERE dep.status <> 'verified'
                     OR EXISTS (
                         SELECT 1 FROM formal_item_retirements r
                         WHERE r.version_id = ANY(dep.verified_basis_ids)
                     )
              )
            ORDER BY dt.priority DESC, dt.created_at, dt.id
            FOR UPDATE OF dt
        LOOP
            UPDATE dispatch_tasks
            SET unlocked_once = true,
                status_reason = 'Unlocked by verified dependency ' || t_row.task_key || '.',
                updated_at = clock_timestamp()
            WHERE id = candidate.id;
            unlocked_ids := array_append(unlocked_ids, candidate.id);
            PERFORM append_dispatch_event(
                run_row.id, 'task.unlocked', candidate.route_key, candidate.id,
                NULL, NULL, p_receipt_id,
                'Downstream task unlocked exactly once by verified dependency ' || t_row.task_key || '.',
                jsonb_build_object('unlocked_by_task_id', t_row.id, 'task_key', candidate.task_key)
            );
        END LOOP;
    ELSIF p_verdict = 'refuted' THEN
        -- Independently checked counterexample refutes ONLY this candidate & its route,
        -- keeping other routes and the main claim open!
        UPDATE dispatch_attempts
        SET verification_status = 'refuted',
            verification_receipt_id = p_receipt_id,
            verification_receipt_sha256 = p_receipt_sha256,
            verification_reason = left(p_reason, 2000)
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        UPDATE dispatch_tasks
        SET status = 'refuted',
            verified_receipt_id = p_receipt_id,
            verified_receipt_sha256 = p_receipt_sha256,
            verified_lemma_id = p_lemma_id,
            status_reason = left(p_reason, 1000),
            updated_at = clock_timestamp()
        WHERE id = t_row.id
        RETURNING * INTO t_row;

        UPDATE dispatch_routes
        SET status = 'refuted',
            status_reason = left(p_reason, 1000),
            refutation_receipt_id = p_receipt_id,
            refutation_target = t_row.target_proposition,
            updated_at = clock_timestamp()
        WHERE run_id = run_row.id AND route_key = t_row.route_key;

        UPDATE dispatch_tasks
        SET status = 'cancelled',
            status_reason = 'Stopped because route ' || t_row.route_key || ' was refuted under the same inputs.',
            updated_at = clock_timestamp()
        WHERE run_id = run_row.id AND route_key = t_row.route_key
          AND id <> t_row.id AND status IN ('queued', 'blocked_prerequisite');

        PERFORM append_dispatch_event(
            run_row.id, 'route.refuted', t_row.route_key, t_row.id, a_row.id, NULL, p_receipt_id, p_reason,
            jsonb_build_object('task_key', t_row.task_key, 'target_proposition', t_row.target_proposition)
        );
    ELSE
        -- rejected (e.g. weaker target, changed definition, added premise, failed compile/witness)
        UPDATE dispatch_attempts
        SET verification_status = 'rejected',
            verification_reason = left(p_reason, 2000)
        WHERE id = a_row.id
        RETURNING * INTO a_row;

        IF p_retryable AND t_row.lease_generation < t_row.max_attempts THEN
            UPDATE dispatch_tasks
            SET status = 'queued',
                status_reason = left(p_reason, 1000),
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        ELSE
            UPDATE dispatch_tasks
            SET status = 'failed',
                status_reason = left(p_reason, 1000),
                updated_at = clock_timestamp()
            WHERE id = t_row.id
            RETURNING * INTO t_row;
        END IF;

        PERFORM append_dispatch_event(
            run_row.id, 'delivery.rejected', t_row.route_key, t_row.id, a_row.id, NULL, NULL, p_reason,
            jsonb_build_object('task_key', t_row.task_key, 'retryable', p_retryable)
        );
    END IF;

    RETURN jsonb_build_object(
        'attempt', to_jsonb(a_row),
        'task', to_jsonb(t_row),
        'unlocked_task_ids', to_jsonb(unlocked_ids),
        'unblocked_task_ids', to_jsonb(unblocked_ids),
        'replayed', false
    );
END $$;

CREATE FUNCTION rm.snapshot_dispatch_run(p_run_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT jsonb_build_object(
        'run', to_jsonb(r),
        'routes', coalesce((
            SELECT jsonb_agg(to_jsonb(rt) ORDER BY rt.route_key)
            FROM dispatch_routes rt WHERE rt.run_id = r.id
        ), '[]'::jsonb),
        'tasks', coalesce((
            SELECT jsonb_agg(to_jsonb(t) ORDER BY t.priority DESC, t.created_at, t.id)
            FROM dispatch_tasks t WHERE t.run_id = r.id
        ), '[]'::jsonb),
        'attempts', coalesce((
            SELECT jsonb_agg(to_jsonb(a) ORDER BY a.started_at, a.id)
            FROM dispatch_attempts a WHERE a.run_id = r.id
        ), '[]'::jsonb),
        'shared_results', coalesce((
            SELECT jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at, s.id)
            FROM dispatch_shared_results s WHERE s.run_id = r.id
        ), '[]'::jsonb),
        'blockers', coalesce((
            SELECT jsonb_agg(to_jsonb(b) ORDER BY b.created_at, b.id)
            FROM dispatch_blockers b WHERE b.run_id = r.id
        ), '[]'::jsonb),
        'events', coalesce((
            SELECT jsonb_agg(to_jsonb(e) ORDER BY e.seq)
            FROM dispatch_events e WHERE e.run_id = r.id
        ), '[]'::jsonb),
        'budget_used', coalesce((
            SELECT sum(CASE WHEN a.budget_reserved THEN greatest(dt.budget_calls, 1) ELSE 0 END)
            FROM dispatch_attempts a JOIN dispatch_tasks dt ON dt.id = a.task_id
            WHERE a.run_id = r.id
        ), 0)
    )
    FROM dispatch_runs r
    WHERE r.id = p_run_id
$$;

CREATE FUNCTION rm.list_dispatch_runs(
    p_workspace_id uuid,
    p_status text DEFAULT NULL
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(rm.snapshot_dispatch_run(r.id) ORDER BY r.approved_at DESC, r.id DESC), '[]'::jsonb)
    FROM dispatch_runs r
    WHERE r.workspace_id = p_workspace_id
      AND (p_status IS NULL OR r.status = p_status)
$$;

CREATE FUNCTION rm.list_open_dispatch_blockers(p_workspace_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(
        to_jsonb(b) || jsonb_build_object('claim_id', r.claim_id, 'plan_sha256', r.plan_sha256)
        ORDER BY b.created_at, b.id
    ), '[]'::jsonb)
    FROM dispatch_blockers b
    JOIN dispatch_runs r ON r.id = b.run_id
    WHERE r.workspace_id = p_workspace_id AND b.status = 'open'
$$;

-- Workspace event triggers covering EVERY table & write operation (test_workspace_event_coverage.py).
CREATE FUNCTION rm.capture_dispatch_run_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'dispatch_run.updated',
        clock_timestamp(),
        NULL,
        'claim',
        NEW.claim_id,
        jsonb_build_object('run_id', NEW.id, 'status', NEW.status, 'plan_sha256', NEW.plan_sha256)
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_dispatch_runs AFTER INSERT OR UPDATE ON rm.dispatch_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_run_event();

CREATE FUNCTION rm.capture_dispatch_child_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target_claim uuid;
BEGIN
    SELECT claim_id INTO target_claim FROM dispatch_runs WHERE id = NEW.run_id;
    PERFORM append_workspace_event(
        'dispatch.' || TG_TABLE_NAME,
        clock_timestamp(),
        NULL,
        CASE WHEN target_claim IS NOT NULL THEN 'claim' ELSE 'workspace' END,
        target_claim,
        jsonb_build_object('run_id', NEW.run_id, 'table', TG_TABLE_NAME, 'op', TG_OP)
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_dispatch_routes AFTER INSERT OR UPDATE ON rm.dispatch_routes
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();
CREATE CONSTRAINT TRIGGER publish_dispatch_tasks AFTER INSERT OR UPDATE ON rm.dispatch_tasks
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();
CREATE CONSTRAINT TRIGGER publish_dispatch_attempts AFTER INSERT OR UPDATE ON rm.dispatch_attempts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();
CREATE CONSTRAINT TRIGGER publish_dispatch_shared_results AFTER INSERT OR UPDATE ON rm.dispatch_shared_results
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();
CREATE CONSTRAINT TRIGGER publish_dispatch_blockers AFTER INSERT OR UPDATE ON rm.dispatch_blockers
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();
CREATE CONSTRAINT TRIGGER publish_dispatch_events AFTER INSERT ON rm.dispatch_events
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_dispatch_child_event();

REVOKE ALL ON FUNCTION
    rm.append_dispatch_event(uuid,text,text,uuid,uuid,uuid,uuid,text,jsonb),
    rm.upsert_dispatch_blocker(uuid,text,text,text,text,uuid[],text[]),
    rm.resolve_dispatch_blocker(uuid,text,text,text),
    rm.create_dispatch_run(uuid,uuid,uuid,uuid,uuid,text,text,jsonb,uuid[],text[],text[],integer,integer,integer,jsonb,jsonb,text,text),
    rm.recheck_dispatch_run_basis(uuid),
    rm.retract_dispatch_shared_result(uuid,text),
    rm.set_dispatch_run_status(uuid,text,text,text),
    rm.expire_dispatch_leases(uuid),
    rm.claim_dispatch_task(uuid,text,integer,text[],text),
    rm.mark_dispatch_attempt_dispatched(uuid,text,text,text,text[]),
    rm.record_dispatch_attempt_outcome(uuid,text,text,text,text,text,jsonb,jsonb,text,jsonb,boolean),
    rm.record_dispatch_verification(uuid,text,text,uuid,text,uuid,uuid[],text,boolean),
    rm.snapshot_dispatch_run(uuid),
    rm.list_dispatch_runs(uuid,text),
    rm.list_open_dispatch_blockers(uuid),
    rm.capture_dispatch_run_event(),
    rm.capture_dispatch_child_event()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.create_dispatch_run(uuid,uuid,uuid,uuid,uuid,text,text,jsonb,uuid[],text[],text[],integer,integer,integer,jsonb,jsonb,text,text),
    rm.set_dispatch_run_status(uuid,text,text,text),
    rm.resolve_dispatch_blocker(uuid,text,text,text),
    rm.recheck_dispatch_run_basis(uuid),
    rm.retract_dispatch_shared_result(uuid,text),
    rm.upsert_dispatch_blocker(uuid,text,text,text,text,uuid[],text[]),
    rm.snapshot_dispatch_run(uuid),
    rm.list_dispatch_runs(uuid,text),
    rm.list_open_dispatch_blockers(uuid)
TO rm_human;

GRANT EXECUTE ON FUNCTION
    rm.claim_dispatch_task(uuid,text,integer,text[],text),
    rm.mark_dispatch_attempt_dispatched(uuid,text,text,text,text[]),
    rm.record_dispatch_attempt_outcome(uuid,text,text,text,text,text,jsonb,jsonb,text,jsonb,boolean),
    rm.expire_dispatch_leases(uuid),
    rm.recheck_dispatch_run_basis(uuid),
    rm.retract_dispatch_shared_result(uuid,text),
    rm.upsert_dispatch_blocker(uuid,text,text,text,text,uuid[],text[]),
    rm.snapshot_dispatch_run(uuid),
    rm.list_dispatch_runs(uuid,text)
TO rm_scheduler;

GRANT EXECUTE ON FUNCTION
    rm.record_dispatch_verification(uuid,text,text,uuid,text,uuid,uuid[],text,boolean),
    rm.recheck_dispatch_run_basis(uuid),
    rm.snapshot_dispatch_run(uuid),
    rm.list_dispatch_runs(uuid,text)
TO rm_verifier;
