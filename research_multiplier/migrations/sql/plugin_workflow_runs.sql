-- Append-only staged workflow plugin runs and unified researcher review decisions (#463, B2/B7/D4).

CREATE TABLE rm.plugin_workflow_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL,
    claim_id uuid REFERENCES rm.claims(id),
    plugin_name text NOT NULL CHECK (plugin_name ~ '^[a-z0-9]+(?:[.-][a-z0-9]+)+$'),
    plugin_version text NOT NULL CHECK (length(btrim(plugin_version)) BETWEEN 1 AND 80),
    plugin_source_sha256 rm.sha256_hex NOT NULL,
    stage text NOT NULL CHECK (stage ~ '^[a-z][a-z0-9_.-]{0,63}$'),
    status text NOT NULL CHECK (status IN ('completed', 'rejected', 'failed')),
    sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'restricted')),
    input_bundle_sha256 rm.sha256_hex NOT NULL,
    customization_sha256 rm.sha256_hex,
    response_sha256 rm.sha256_hex NOT NULL,
    deliverables jsonb NOT NULL CHECK (jsonb_typeof(deliverables) = 'array'),
    reverse_proposals jsonb NOT NULL CHECK (jsonb_typeof(reverse_proposals) = 'array'),
    plugin_record jsonb NOT NULL CHECK (jsonb_typeof(plugin_record) = 'object'),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX plugin_workflow_runs_by_workspace
    ON rm.plugin_workflow_runs (workspace_id, recorded_at DESC, id DESC);
CREATE INDEX plugin_workflow_runs_by_claim
    ON rm.plugin_workflow_runs (claim_id) WHERE claim_id IS NOT NULL;
REVOKE ALL ON rm.plugin_workflow_runs FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER plugin_workflow_runs_append_only
    BEFORE UPDATE OR DELETE ON rm.plugin_workflow_runs
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE TABLE rm.plugin_workflow_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL REFERENCES rm.plugin_workflow_runs(id),
    decision text NOT NULL CHECK (decision IN ('approve', 'return')),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 4000),
    offered_issue_ids jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(offered_issue_ids) = 'array'),
    authenticated_role name NOT NULL DEFAULT session_user,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX plugin_workflow_reviews_by_run
    ON rm.plugin_workflow_reviews (run_id, recorded_at DESC, id DESC);
REVOKE ALL ON rm.plugin_workflow_reviews FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER plugin_workflow_reviews_append_only
    BEFORE UPDATE OR DELETE ON rm.plugin_workflow_reviews
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE VIEW rm.plugin_workflow_run_status WITH (security_barrier = true) AS
    SELECT
        r.id,
        r.workspace_id,
        r.claim_id,
        r.plugin_name,
        r.plugin_version,
        r.plugin_source_sha256,
        r.stage,
        r.status,
        r.sensitivity,
        r.input_bundle_sha256,
        r.customization_sha256,
        r.response_sha256,
        r.deliverables,
        r.reverse_proposals,
        r.plugin_record,
        r.actor_ref,
        r.recorded_at,
        CASE
            WHEN r.status <> 'completed' THEN r.status
            WHEN rev.decision = 'approve' THEN 'approved'
            WHEN rev.decision = 'return' THEN 'returned'
            ELSE 'pending_review'
        END AS review_status,
        rev.actor_ref AS reviewed_by,
        rev.reason AS review_reason,
        rev.offered_issue_ids,
        rev.recorded_at AS reviewed_at
    FROM rm.plugin_workflow_runs r
    LEFT JOIN LATERAL (
        SELECT rv.decision, rv.actor_ref, rv.reason, rv.offered_issue_ids, rv.recorded_at
        FROM rm.plugin_workflow_reviews rv
        WHERE rv.run_id = r.id
        ORDER BY rv.recorded_at DESC, rv.id DESC
        LIMIT 1
    ) rev ON true;
REVOKE ALL ON rm.plugin_workflow_run_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.plugin_workflow_run_status TO rm_human, rm_verifier;

CREATE FUNCTION rm.record_plugin_workflow_run(
    p_workspace_id uuid,
    p_claim_id uuid,
    p_plugin_name text,
    p_plugin_version text,
    p_plugin_source_sha256 text,
    p_stage text,
    p_status text,
    p_sensitivity text,
    p_input_bundle_sha256 text,
    p_customization_sha256 text,
    p_response_sha256 text,
    p_deliverables jsonb,
    p_reverse_proposals jsonb,
    p_plugin_record jsonb,
    p_actor text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE bound_ws uuid;
DECLARE saved plugin_workflow_runs;
BEGIN
    SELECT b.workspace_id INTO bound_ws FROM current_workspace_binding() b;
    IF bound_ws IS NULL OR bound_ws IS DISTINCT FROM p_workspace_id THEN
        RAISE EXCEPTION 'Plugin workflow run must match the bound workspace' USING ERRCODE = '23514';
    END IF;
    IF p_claim_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.id = p_claim_id) THEN
        RAISE EXCEPTION 'Referenced claim does not exist in this workspace' USING ERRCODE = '23514';
    END IF;
    INSERT INTO plugin_workflow_runs (
        workspace_id, claim_id, plugin_name, plugin_version, plugin_source_sha256,
        stage, status, sensitivity, input_bundle_sha256, customization_sha256,
        response_sha256, deliverables, reverse_proposals, plugin_record, actor_ref
    ) VALUES (
        p_workspace_id, p_claim_id, p_plugin_name, p_plugin_version, p_plugin_source_sha256,
        p_stage, p_status, p_sensitivity, p_input_bundle_sha256, p_customization_sha256,
        p_response_sha256, p_deliverables, p_reverse_proposals, p_plugin_record, p_actor
    )
    RETURNING * INTO saved;
    RETURN (SELECT to_jsonb(s) FROM plugin_workflow_run_status s WHERE s.id = saved.id);
END $$;

CREATE FUNCTION rm.review_plugin_workflow_run(
    p_run_id uuid,
    p_decision text,
    p_actor text,
    p_reason text,
    p_offered_issue_ids jsonb DEFAULT '[]'::jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE bound_ws uuid;
DECLARE run_row plugin_workflow_runs;
BEGIN
    SELECT b.workspace_id INTO bound_ws FROM current_workspace_binding() b;
    SELECT * INTO run_row FROM plugin_workflow_runs WHERE id = p_run_id FOR UPDATE;
    IF NOT FOUND OR bound_ws IS DISTINCT FROM run_row.workspace_id THEN
        RAISE EXCEPTION 'Plugin workflow run was not found in this workspace' USING ERRCODE = '23514';
    END IF;
    IF run_row.status <> 'completed' THEN
        RAISE EXCEPTION 'Only completed plugin runs can be approved or returned' USING ERRCODE = '23514';
    END IF;
    INSERT INTO plugin_workflow_reviews (run_id, decision, actor_ref, reason, offered_issue_ids)
    VALUES (p_run_id, p_decision, p_actor, p_reason, coalesce(p_offered_issue_ids, '[]'::jsonb));
    RETURN (SELECT to_jsonb(s) FROM plugin_workflow_run_status s WHERE s.id = p_run_id);
END $$;

CREATE FUNCTION rm.list_plugin_workflow_runs(
    p_workspace_id uuid,
    p_review_status text DEFAULT NULL
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at DESC, s.id DESC), '[]'::jsonb)
    FROM plugin_workflow_run_status s
    JOIN current_workspace_binding() b ON b.workspace_id = s.workspace_id
    WHERE s.workspace_id = p_workspace_id
      AND (p_review_status IS NULL OR s.review_status = p_review_status)
$$;

CREATE FUNCTION rm.capture_plugin_run_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'plugin_run.recorded',
        NEW.recorded_at,
        NULL,
        CASE WHEN NEW.claim_id IS NOT NULL THEN 'claim' ELSE 'workspace' END,
        NEW.claim_id,
        jsonb_build_object(
            'run_id', NEW.id,
            'plugin_name', NEW.plugin_name,
            'plugin_version', NEW.plugin_version,
            'stage', NEW.stage,
            'status', NEW.status,
            'input_bundle_sha256', NEW.input_bundle_sha256
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_plugin_run_recorded AFTER INSERT ON rm.plugin_workflow_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_plugin_run_recorded();

CREATE FUNCTION rm.capture_plugin_review_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target_claim uuid;
BEGIN
    SELECT claim_id INTO target_claim FROM plugin_workflow_runs WHERE id = NEW.run_id;
    PERFORM append_workspace_event(
        'plugin_review.recorded',
        NEW.recorded_at,
        NULL,
        CASE WHEN target_claim IS NOT NULL THEN 'claim' ELSE 'workspace' END,
        target_claim,
        jsonb_build_object(
            'review_id', NEW.id,
            'run_id', NEW.run_id,
            'decision', NEW.decision,
            'offered_issue_ids', NEW.offered_issue_ids
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_plugin_review_recorded AFTER INSERT ON rm.plugin_workflow_reviews
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_plugin_review_recorded();

REVOKE ALL ON FUNCTION
    rm.record_plugin_workflow_run(uuid,uuid,text,text,text,text,text,text,text,text,text,jsonb,jsonb,jsonb,text),
    rm.review_plugin_workflow_run(uuid,text,text,text,jsonb),
    rm.list_plugin_workflow_runs(uuid,text),
    rm.capture_plugin_run_recorded(),
    rm.capture_plugin_review_recorded()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.record_plugin_workflow_run(uuid,uuid,text,text,text,text,text,text,text,text,text,jsonb,jsonb,jsonb,text),
    rm.list_plugin_workflow_runs(uuid,text)
TO rm_human, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.review_plugin_workflow_run(uuid,text,text,text,jsonb)
TO rm_human;
