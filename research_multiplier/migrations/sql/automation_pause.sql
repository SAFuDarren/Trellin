-- Preserve the signed policy and every human decision. Only the private
-- dispatch row changes. Workers lock it before starting work, so a transaction
-- with a repeatable-read snapshot from before a pause cannot issue a lease.
CREATE TABLE rm.research_progress_pauses (
    policy_id uuid NOT NULL REFERENCES rm.research_progress_approvals(policy_id),
    revision integer NOT NULL CHECK (revision > 0),
    paused boolean NOT NULL,
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 2000 AND reason ~ '[^[:space:]]'),
    user_id uuid NOT NULL REFERENCES rm.local_users(id),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (policy_id, revision)
);
CREATE TRIGGER research_progress_pauses_append_only BEFORE UPDATE OR DELETE ON rm.research_progress_pauses
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE TABLE rm.research_progress_dispatch (
    policy_id uuid PRIMARY KEY REFERENCES rm.research_progress_policies(id),
    revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
    paused boolean NOT NULL DEFAULT false,
    stopped boolean NOT NULL DEFAULT false
);
REVOKE ALL ON rm.research_progress_pauses, rm.research_progress_dispatch
    FROM PUBLIC, rm_human, rm_agent, rm_verifier, rm_scheduler;
GRANT SELECT ON rm.research_progress_pauses TO rm_human;

LOCK TABLE rm.research_progress_policies, rm.research_progress_stops IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO rm.research_progress_dispatch (policy_id, stopped)
SELECT p.id, s.policy_id IS NOT NULL FROM rm.research_progress_policies p
LEFT JOIN rm.research_progress_stops s ON s.policy_id = p.id;

CREATE FUNCTION rm.track_progress_dispatch() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME = 'research_progress_policies' THEN
        INSERT INTO research_progress_dispatch (policy_id) VALUES (NEW.id);
    ELSE
        UPDATE research_progress_dispatch SET stopped = true, paused = false WHERE policy_id = NEW.policy_id;
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION rm.track_progress_dispatch() FROM PUBLIC;
CREATE TRIGGER initialize_progress_dispatch AFTER INSERT ON rm.research_progress_policies
    FOR EACH ROW EXECUTE FUNCTION rm.track_progress_dispatch();
CREATE TRIGGER end_progress_dispatch AFTER INSERT ON rm.research_progress_stops
    FOR EACH ROW EXECUTE FUNCTION rm.track_progress_dispatch();

-- Existing proof-task events carry only a claim reference. Keep the reason
-- in the human-only ledger and preserve the actor at the time of the decision.
CREATE FUNCTION rm.capture_progress_pause_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE claim uuid;
BEGIN
    SELECT p.claim_id INTO STRICT claim FROM research_progress_policies p WHERE p.id = NEW.policy_id;
    PERFORM append_workspace_event('proof_task.updated', NEW.recorded_at, NEW.user_id,
        'proof_task', NEW.policy_id, jsonb_build_object('claim_id', claim));
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION rm.capture_progress_pause_event() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER publish_progress_pause AFTER INSERT ON rm.research_progress_pauses
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_progress_pause_event();
CREATE CONSTRAINT TRIGGER publish_progress_dispatch AFTER INSERT OR UPDATE ON rm.research_progress_dispatch
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NOT NEW.stopped)
    EXECUTE FUNCTION rm.capture_workspace_change_event('proof', 'policy');

-- A new Lean statement can supersede a signed one without changing the
-- packet. Both entry points already hold the policy and review locks.
-- Recheck the statement at authorization time, never when pausing work.
CREATE FUNCTION rm.guard_lean_progress_approval() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target research_progress_policies;
BEGIN
    SELECT p.* INTO STRICT target FROM research_progress_policies p WHERE p.id = NEW.policy_id;
    IF target.policy ? 'lean' THEN
        PERFORM require_lean_review((target.policy #>> '{lean,statement_id}')::uuid, true);
        IF target.policy #> '{lean,public_model}' IS NOT NULL THEN
            IF NOT public_lean_policy_in_workspace(target.policy) THEN
                RAISE EXCEPTION 'The signed model belongs to another workspace' USING ERRCODE = '23514';
            END IF;
            PERFORM require_public_model_packet(target.packet_id);
        ELSIF target.policy #> '{lean,private_model}' IS NOT NULL THEN
            PERFORM require_private_model_packet(target.packet_id);
        END IF;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION rm.guard_lean_progress_approval() FROM PUBLIC;
CREATE TRIGGER check_lean_progress_approval BEFORE INSERT ON rm.research_progress_approvals
    FOR EACH ROW EXECUTE FUNCTION rm.guard_lean_progress_approval();
CREATE TRIGGER check_lean_progress_resume BEFORE INSERT ON rm.research_progress_pauses
    FOR EACH ROW WHEN (NOT NEW.paused) EXECUTE FUNCTION rm.guard_lean_progress_approval();

CREATE FUNCTION rm.set_research_progress_paused(
    policy_id uuid, expected_sha text, expected_revision integer, paused boolean, reason text
) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE actor uuid;
DECLARE target research_progress_policies;
DECLARE dispatch research_progress_dispatch;
BEGIN
    IF is_local_human_session() THEN
        SELECT u.id INTO actor FROM current_local_user() u;
    END IF;
    IF actor IS NULL THEN
        RAISE EXCEPTION 'An authenticated local researcher is required' USING ERRCODE = '42501';
    END IF;
    IF $1 IS NULL OR $3 IS NULL OR $3 < 0 OR $4 IS NULL OR $5 IS NULL
        OR length($5) > 2000 OR $5 !~ '[^[:space:]]' THEN
        RAISE EXCEPTION 'A policy, revision, pause decision and bounded reason are required' USING ERRCODE = '22023';
    END IF;
    SELECT p.* INTO STRICT target FROM research_progress_policies p WHERE p.id = $1 FOR UPDATE;
    SELECT d.* INTO STRICT dispatch FROM research_progress_dispatch d WHERE d.policy_id = $1 FOR UPDATE;
    IF target.policy_sha256 IS DISTINCT FROM $2 OR dispatch.revision <> $3 OR dispatch.paused = $4
        OR dispatch.stopped OR NOT EXISTS (SELECT FROM research_progress_approvals a WHERE a.policy_id = $1)
    THEN
        RAISE EXCEPTION 'Review the current approval, policy hash and pause revision' USING ERRCODE = '23514';
    END IF;

    IF NOT $4 THEN
        PERFORM require_formalization_ready(target.claim_id, jsonb_build_object(
            'formalization_id', target.packet_id, 'formalization_sha256', target.packet_sha256));
        PERFORM lock_live_foundation();
        PERFORM require_current_basis(target.packet_id, '[]'::jsonb);
    END IF;
    INSERT INTO research_progress_pauses (policy_id, revision, paused, reason, user_id)
        VALUES ($1, $3 + 1, $4, $5, actor);
    UPDATE research_progress_dispatch d SET revision = $3 + 1, paused = $4 WHERE d.policy_id = $1;
    RETURN $3 + 1;
END $$;
REVOKE ALL ON FUNCTION rm.set_research_progress_paused(uuid, text, integer, boolean, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.set_research_progress_paused(uuid, text, integer, boolean, text) TO rm_human;

-- Keep the original computation of evidence, budgets and available steps.
-- The unmasked projection is private and also validates in-flight receipts.
ALTER VIEW rm.research_progress_status RENAME TO research_progress_status_before_pause;
REVOKE ALL ON rm.research_progress_status_before_pause FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;
CREATE VIEW rm.research_progress_status WITH (security_barrier = true) AS
SELECT p.id, p.packet_id, p.packet_sha256, p.claim_id, p.contract_sha256, p.policy,
    p.initial_interval_upper, p.policy_sha256, p.proposed_by, p.proposed_at,
    p.approved_by, p.approved_at, p.stopped_at, p.stop_reason, p.latest_round, p.plan_id,
    p.step_states, p.current_evidence_id, p.best_evidence_id, p.disposition, p.progress,
    CASE WHEN p.stopped_at IS NULL AND d.paused THEN 'paused' ELSE p.state END AS state,
    d.revision AS pause_revision, p.stopped_at IS NULL AND d.paused AS paused
FROM rm.research_progress_status_before_pause p JOIN rm.research_progress_dispatch d ON d.policy_id = p.id;
GRANT SELECT ON rm.research_progress_status TO rm_human, rm_scheduler;

-- Acquire locks in the same order as the human transitions. Recheck at
-- admission even when a scheduler selected the work before the pause.
CREATE FUNCTION rm.lock_progress_dispatch(target uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE allowed boolean;
BEGIN
    PERFORM FROM research_progress_policies p WHERE p.id = $1 FOR UPDATE;
    SELECT NOT d.paused AND NOT d.stopped INTO STRICT allowed
    FROM research_progress_dispatch d WHERE d.policy_id = $1 FOR SHARE;
    RETURN allowed;
END $$;
REVOKE ALL ON FUNCTION rm.lock_progress_dispatch(uuid) FROM PUBLIC;

-- Single-lane jobs can reuse a prior deterministic operation key across
-- passes. Keep that job identity intact and fence the reservation itself.
CREATE FUNCTION rm.claim_policy_lean_search(
    worker text, lease_seconds integer, job_id uuid, retry boolean, policy_id uuid
) RETURNS TABLE (lease_generation integer, budget_exhausted boolean, inactive boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF NOT lock_progress_dispatch($5) OR NOT EXISTS (
        SELECT FROM research_progress_status p JOIN jobs j
          ON (p.claim_id, p.contract_sha256) = (j.claim_id, j.contract_sha256)
        WHERE p.id = $5 AND j.id = $3 AND p.approved_at IS NOT NULL AND p.state = 'awaiting_evidence'
          AND p.policy #>> '{lean,statement_id}' = j.payload ->> 'author_statement_id'
          AND p.policy #>> '{lean,statement_sha256}' = j.payload ->> 'author_statement_sha256'
          AND (p.policy #>> '{lean,model_rounds}')::integer > 0
          AND p.policy #> '{lean,private_model}' IS NOT DISTINCT FROM j.payload -> 'private_model'
          AND p.policy #> '{lean,public_model}' IS NULL
    ) THEN
        RETURN QUERY SELECT NULL::integer, false, true;
        RETURN;
    END IF;
    RETURN QUERY SELECT c.lease_generation, c.budget_exhausted, false
        FROM claim_budgeted_lean_search($1, $2, $3, $4) c;
END $$;
REVOKE ALL ON FUNCTION rm.claim_policy_lean_search(text, integer, uuid, boolean, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.claim_policy_lean_search(text, integer, uuid, boolean, uuid) TO rm_scheduler;

ALTER FUNCTION rm.claim_lean_progress_pass(uuid, text) RENAME TO claim_lean_progress_pass_before_pause;
ALTER FUNCTION rm.lease_research_plan_group(uuid[], uuid) RENAME TO lease_research_plan_group_before_pause;
REVOKE ALL ON FUNCTION rm.claim_lean_progress_pass_before_pause(uuid, text),
    rm.lease_research_plan_group_before_pause(uuid[], uuid)
    FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE OR REPLACE FUNCTION rm.record_research_progress(policy_id uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target research_progress_policies;
DECLARE recorded integer;
BEGIN
    IF NOT lock_progress_dispatch($1) THEN RETURN 0; END IF;
    SELECT p.* INTO STRICT target FROM research_progress_policies p WHERE p.id = $1;
    IF NOT EXISTS (
        SELECT 1 FROM research_progress_approvals a WHERE a.policy_id = target.id
    ) OR EXISTS (
        SELECT 1 FROM research_progress_stops s WHERE s.policy_id = target.id
    ) THEN
        RETURN 0;
    END IF;
    PERFORM require_formalization_ready(target.claim_id, jsonb_build_object(
        'formalization_id', target.packet_id, 'formalization_sha256', target.packet_sha256));
    PERFORM lock_live_foundation();
    PERFORM require_current_basis(target.packet_id, '[]'::jsonb);
    INSERT INTO research_progress_observations (policy_id, evidence_id, disposition, measurement)
    SELECT target.id, r.evidence_id, CASE WHEN r.kind = 'counterexample' THEN 'refuted' ELSE 'proved' END,
        CASE WHEN target.policy ->> 'metric' = 'flow-interval-width' THEN jsonb_build_object(
            'lower', r.exact_value, 'upper', r.exact_value, 'width', 0, 'initial_width', target.initial_interval_upper)
        ELSE jsonb_build_object('resolved', true) END
    FROM progress_eligible_receipts r WHERE r.policy_id = target.id AND r.review_status = 'approved'
      AND (SELECT count(DISTINCT (other.kind = 'counterexample')) = 1
                AND count(DISTINCT other.exact_value) <= 1
           FROM progress_eligible_receipts other
           WHERE other.policy_id = target.id AND other.review_status <> 'returned')
    ON CONFLICT ON CONSTRAINT research_progress_observations_pkey DO NOTHING;
    GET DIAGNOSTICS recorded = ROW_COUNT;
    RETURN recorded;
END $$;

CREATE OR REPLACE FUNCTION rm.prepare_research_progress_plan(policy_id uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target research_progress_policies;
DECLARE status research_progress_status;
DECLARE next_round integer;
DECLARE attempts integer;
DECLARE duration integer;
DECLARE priority integer;
DECLARE plan research_plans;
DECLARE steps jsonb;
BEGIN
    IF NOT lock_progress_dispatch($1) THEN RETURN NULL; END IF;
    SELECT p.* INTO STRICT target FROM research_progress_policies p WHERE p.id = $1;
    SELECT * INTO STRICT status FROM research_progress_status s WHERE s.id = target.id;
    IF status.state = 'ready' THEN
        RETURN status.plan_id;
    ELSIF status.state <> 'needs_plan' THEN
        RETURN NULL;
    END IF;
    PERFORM require_formalization_ready(target.claim_id, jsonb_build_object(
        'formalization_id', target.packet_id, 'formalization_sha256', target.packet_sha256));
    PERFORM lock_live_foundation();
    PERFORM require_current_basis(target.packet_id, '[]'::jsonb);
    next_round := coalesce(status.latest_round, 0) + 1;
    attempts := (target.policy ->> 'proof_max_attempts')::integer;
    duration := (target.policy ->> 'proof_timeout_seconds')::integer;
    priority := (target.policy ->> 'priority')::integer;
    steps := jsonb_build_array(
        jsonb_build_object('key', 'prove', 'action', 'prove', 'packet_id', target.packet_id,
            'depends_on', '[]'::jsonb, 'priority', priority, 'timeout_seconds', duration, 'max_attempts', attempts),
        jsonb_build_object('key', 'review', 'action', 'await-review', 'packet_id', target.packet_id,
            'depends_on', '["prove"]'::jsonb, 'priority', priority, 'timeout_seconds', 1, 'max_attempts', 1),
        jsonb_build_object('key', 'snapshot', 'action', 'snapshot', 'packet_id', target.packet_id,
            'depends_on', '["review"]'::jsonb, 'priority', priority, 'timeout_seconds', 1, 'max_attempts', 1)
    );
    plan := create_research_plan(jsonb_build_object('title', format('Progress %s round %s', target.id, next_round),
        'max_parallel', 1, 'budget_seconds', duration * attempts + 2, 'steps', steps));
    INSERT INTO research_progress_plans (policy_id, round, plan_id)
    VALUES (target.id, next_round, plan.id);
    RETURN plan.id;
END $$;

-- The local and connected model locks both call this private entry point.
CREATE FUNCTION rm.claim_lean_progress_pass(policy_id uuid, inputs_sha256 text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF NOT lock_progress_dispatch($1) THEN RETURN false; END IF;
    RETURN claim_lean_progress_pass_before_pause($1, $2);
END $$;

-- Both plan lease APIs use this group function. Filter linked plans while
-- retaining unrelated plans, their original ranking and the capacity fence.
CREATE FUNCTION rm.lease_research_plan_group(plan_ids uuid[], owner uuid) RETURNS SETOF rm.research_plan_steps
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE eligible uuid[];
BEGIN
    IF NOT coalesce(cardinality($1) BETWEEN 1 AND 64, false)
        OR array_position($1, NULL::uuid) IS NOT NULL OR $2 IS NULL THEN
        RAISE EXCEPTION 'a worker needs a lease owner and an explicit scope of 1 to 64 plans' USING ERRCODE = '22023';
    END IF;
    SELECT array_agg(candidate.id) INTO eligible FROM unnest($1) AS candidate(id)
    LEFT JOIN research_progress_plans link ON link.plan_id = candidate.id
    WHERE link.policy_id IS NULL OR EXISTS (
        SELECT FROM research_progress_dispatch d WHERE d.policy_id = link.policy_id
            AND NOT d.paused AND NOT d.stopped FOR SHARE SKIP LOCKED
    );
    IF eligible IS NOT NULL THEN
        RETURN QUERY SELECT * FROM lease_research_plan_group_before_pause(eligible, $2);
    END IF;
END $$;
REVOKE ALL ON FUNCTION rm.claim_lean_progress_pass(uuid, text), rm.lease_research_plan_group(uuid[], uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.lease_research_plan_group(uuid[], uuid) TO rm_scheduler;

-- A queued model proposal may outlive the pass that created it. Validate
-- again before any new or replacement lease consumes a signed call slot.
CREATE FUNCTION rm.guard_progress_model_lease() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF NOT lock_progress_dispatch((NEW.payload ->> 'lean_progress_policy_id')::uuid) THEN
        RAISE EXCEPTION 'The signed Lean route is paused or stopped' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION rm.guard_progress_model_lease() FROM PUBLIC;
-- PostgreSQL fires these triggers alphabetically. Take the signed policy
-- lock before check_formalization_lease acquires its review and basis locks.
CREATE TRIGGER check_bound_progress_model_lease BEFORE UPDATE OF lease_generation ON rm.jobs
    FOR EACH ROW WHEN (NEW.kind = 'prove' AND NEW.payload -> 'lean_search' = 'true'::jsonb
        AND NEW.payload ? 'lean_progress_policy_id' AND NEW.lease_generation > OLD.lease_generation)
    EXECUTE FUNCTION rm.guard_progress_model_lease();

-- A single private lane can be authorized by a matching policy without a
-- policy ID in the job payload. Serialize that authorization with pause, but
-- validate a leased receipt against the original scope, identity and review.
-- A separate, explicit one-off local model approval remains independent.
CREATE OR REPLACE FUNCTION rm.guard_restricted_lean_model() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE scoped boolean;
DECLARE job_payload jsonb;
DECLARE model_calls integer;
DECLARE anchor lean_statements;
DECLARE route_identity jsonb;
BEGIN
    SELECT domain = 'lean-core' AND sensitivity = 'restricted' INTO scoped FROM claims WHERE id = NEW.claim_id;
    IF TG_TABLE_NAME = 'jobs' THEN
        IF TG_OP = 'UPDATE' AND NEW.status <> 'running' THEN RETURN NEW; END IF;
        job_payload := NEW.payload;
        model_calls := (NEW.budget ->> 'max_model_calls')::integer;
        IF NOT coalesce(job_payload ? 'private_model', false)
            AND (NOT coalesce(scoped, false) OR coalesce(model_calls, 0) = 0) THEN RETURN NEW; END IF;
    ELSE
        IF NOT coalesce(scoped, false) AND NOT coalesce(NEW.model_parameters ? 'private_model', false)
        THEN RETURN NEW; END IF;
        SELECT job.payload, (job.budget ->> 'max_model_calls')::integer INTO job_payload, model_calls
        FROM jobs job WHERE job.id = NEW.job_id;
        IF NEW.model_provider IS NULL AND NOT coalesce(job_payload ? 'private_model', false)
        THEN RETURN NEW; END IF;
    END IF;

    route_identity := job_payload -> 'private_model';
    IF NOT coalesce(scoped, false) OR model_calls IS DISTINCT FROM 1
        OR job_payload -> 'lean_author' IS DISTINCT FROM 'true'::jsonb
        OR job_payload -> 'lean_search' IS DISTINCT FROM 'true'::jsonb
        OR NOT private_model_identity_valid(route_identity) THEN
        RAISE EXCEPTION 'restricted Lean work requires explicitly authorized private-local model dispatch'
            USING ERRCODE = '23514';
    END IF;
    SELECT * INTO anchor FROM lean_statements statement
    WHERE statement.id::text = job_payload ->> 'author_statement_id' AND statement.claim_id = NEW.claim_id
      AND statement.statement_sha256 = job_payload ->> 'author_statement_sha256'
      AND statement.packet_id::text = job_payload ->> 'formalization_id';
    IF NOT FOUND OR (NOT EXISTS (
        SELECT FROM private_lean_model_approvals approval WHERE approval.statement_id = anchor.id
            AND approval.identity_sha256 = encode(sha256(convert_to(route_identity::text, 'UTF8')), 'hex')
            AND approval.identity = route_identity
    ) AND NOT EXISTS (
        SELECT FROM research_progress_status_before_pause policy WHERE policy.claim_id = NEW.claim_id
          AND policy.packet_id = anchor.packet_id AND policy.state = 'awaiting_evidence'
          AND policy.policy #>> '{lean,statement_id}' = anchor.id::text
          AND policy.policy #>> '{lean,statement_sha256}' = anchor.statement_sha256
          AND policy.policy #> '{lean,private_model}' = route_identity
          -- The job trigger already holds the review lock. As for plan
          -- leases, skip a changing dispatch row instead of waiting here.
          AND CASE WHEN TG_TABLE_NAME = 'attempts' THEN true ELSE EXISTS (
              SELECT FROM research_progress_dispatch d WHERE d.policy_id = policy.id
                  AND NOT d.paused AND NOT d.stopped FOR SHARE SKIP LOCKED
          ) END
    )) THEN
        RAISE EXCEPTION 'the researcher must explicitly authorize this local model for the exact Lean statement'
            USING ERRCODE = '23514';
    END IF;
    PERFORM require_lean_review(anchor.id, true);
    PERFORM require_private_model_packet(anchor.packet_id);
    IF TG_TABLE_NAME = 'attempts' THEN
        IF NEW.finding NOT IN ('numeric_observation','no_result') OR NEW.transcript_sha256 IS NULL
            OR NOT private_model_receipt_valid(
                jsonb_build_object('provider', NEW.model_provider, 'id', NEW.model_id, 'parameters', NEW.model_parameters),
                route_identity
            ) THEN
            RAISE EXCEPTION 'private model attempt does not match the authorized local route' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
