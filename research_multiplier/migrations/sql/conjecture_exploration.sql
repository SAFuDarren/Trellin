-- Append-only conjecture candidate review dispositions (reject/refine) and
-- linked side-result drafts preserving motivating questions (#79).

CREATE TABLE rm.research_conjecture_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conjecture_id uuid NOT NULL REFERENCES rm.research_conjectures(id),
    goal_id uuid NOT NULL REFERENCES rm.research_goals(id),
    action text NOT NULL CHECK (action IN ('reject', 'refine')),
    refined_conjecture_id uuid REFERENCES rm.research_conjectures(id),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 4000),
    authenticated_role name NOT NULL DEFAULT session_user,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((action = 'refine') = (refined_conjecture_id IS NOT NULL)),
    CHECK (refined_conjecture_id IS NULL OR refined_conjecture_id <> conjecture_id)
);
CREATE INDEX research_conjecture_reviews_by_conjecture
    ON rm.research_conjecture_reviews (conjecture_id, recorded_at DESC, id DESC);
CREATE INDEX research_conjecture_reviews_by_goal
    ON rm.research_conjecture_reviews (goal_id, recorded_at DESC, id DESC);
REVOKE ALL ON rm.research_conjecture_reviews FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER research_conjecture_reviews_append_only
    BEFORE UPDATE OR DELETE ON rm.research_conjecture_reviews
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE TABLE rm.research_side_result_drafts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    motivating_goal_id uuid NOT NULL REFERENCES rm.research_goals(id),
    source_conjecture_id uuid REFERENCES rm.research_conjectures(id),
    side_goal_id uuid NOT NULL UNIQUE REFERENCES rm.research_goals(id),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 4000),
    authenticated_role name NOT NULL DEFAULT session_user,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (motivating_goal_id <> side_goal_id)
);
CREATE INDEX research_side_result_drafts_by_motivating
    ON rm.research_side_result_drafts (motivating_goal_id, recorded_at DESC, id DESC);
REVOKE ALL ON rm.research_side_result_drafts FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER research_side_result_drafts_append_only
    BEFORE UPDATE OR DELETE ON rm.research_side_result_drafts
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

-- Prevent selecting a candidate whose latest disposition is rejected.
CREATE FUNCTION rm.guard_rejected_conjecture_selection() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE latest_action text;
BEGIN
    SELECT r.action INTO latest_action
    FROM research_conjecture_reviews r
    WHERE r.conjecture_id = NEW.conjecture_id
    ORDER BY r.recorded_at DESC, r.id DESC
    LIMIT 1;
    IF latest_action = 'reject' THEN
        RAISE EXCEPTION 'Cannot select a rejected conjecture candidate' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_rejected_conjecture_selection
    BEFORE INSERT ON rm.research_goal_selections
    FOR EACH ROW EXECUTE FUNCTION rm.guard_rejected_conjecture_selection();

CREATE VIEW rm.research_conjecture_status WITH (security_barrier = true) AS
    SELECT
        c.id,
        c.goal_id,
        c.body,
        c.conjecture_sha256,
        c.proposed_by,
        c.proposed_at,
        CASE
            WHEN sel.conjecture_id IS NOT NULL THEN 'selected'
            WHEN rev.action = 'reject' THEN 'rejected'
            WHEN rev.action = 'refine' THEN 'refined'
            ELSE 'active'
        END AS disposition,
        rev.refined_conjecture_id,
        rev.actor_ref AS reviewed_by,
        rev.reason AS review_reason,
        rev.recorded_at AS reviewed_at,
        sel.claim_id,
        sel.packet_id
    FROM rm.research_conjectures c
    LEFT JOIN rm.research_goal_selections sel ON sel.conjecture_id = c.id
    LEFT JOIN LATERAL (
        SELECT r.action, r.refined_conjecture_id, r.actor_ref, r.reason, r.recorded_at
        FROM rm.research_conjecture_reviews r
        WHERE r.conjecture_id = c.id
        ORDER BY r.recorded_at DESC, r.id DESC
        LIMIT 1
    ) rev ON true;
REVOKE ALL ON rm.research_conjecture_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.research_conjecture_status TO rm_human, rm_verifier;

CREATE VIEW rm.research_side_result_status WITH (security_barrier = true) AS
    SELECT
        d.id,
        d.motivating_goal_id,
        d.source_conjecture_id,
        d.side_goal_id,
        d.actor_ref,
        d.reason,
        d.recorded_at,
        side.body ->> 'title' AS title,
        side.body ->> 'domain' AS domain,
        side.body ->> 'objective' AS objective,
        side.body ->> 'sensitivity' AS sensitivity,
        side.frame_sha256,
        side.approved_at,
        side.conjecture_id AS selected_conjecture_id,
        side.claim_id,
        side.basis_current,
        side.interpretation_hold,
        coalesce((
            SELECT jsonb_agg(b.version_id::text ORDER BY b.position)
            FROM rm.research_goal_basis b
            WHERE b.goal_id = side.id AND b.needs_recheck
        ), '[]'::jsonb) AS stale_basis_version_ids,
        (side.basis_current AND NOT side.interpretation_hold) AS can_advance,
        motivating.body ->> 'title' AS motivating_title,
        motivating.claim_id AS motivating_claim_id,
        motivating.conjecture_id AS motivating_conjecture_id,
        motivating.basis_current AS motivating_basis_current
    FROM rm.research_side_result_drafts d
    JOIN rm.research_goal_status side ON side.id = d.side_goal_id
    JOIN rm.research_goal_status motivating ON motivating.id = d.motivating_goal_id;
REVOKE ALL ON rm.research_side_result_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.research_side_result_status TO rm_human, rm_verifier;

CREATE FUNCTION rm.reject_research_conjecture(
    p_conjecture_id uuid,
    p_expected_sha text,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE candidate research_conjectures;
DECLARE target research_goals;
BEGIN
    IF nullif(btrim(p_actor), '') IS NULL OR nullif(btrim(p_reason), '') IS NULL THEN
        RAISE EXCEPTION 'Rejecting a conjecture requires a researcher and a reason' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO STRICT candidate FROM research_conjectures c WHERE c.id = p_conjecture_id;
    SELECT * INTO STRICT target FROM research_goals g WHERE g.id = candidate.goal_id FOR UPDATE;
    IF candidate.conjecture_sha256 IS DISTINCT FROM p_expected_sha THEN
        RAISE EXCEPTION 'Review the exact conjecture hash before rejecting' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM research_goal_selections s WHERE s.conjecture_id = candidate.id) THEN
        RAISE EXCEPTION 'Cannot reject a conjecture that has already been selected and frozen' USING ERRCODE = '23514';
    END IF;
    INSERT INTO research_conjecture_reviews (conjecture_id, goal_id, action, actor_ref, reason)
    VALUES (candidate.id, target.id, 'reject', p_actor, p_reason);
    RETURN (SELECT to_jsonb(s) FROM research_conjecture_status s WHERE s.id = candidate.id);
END $$;

CREATE FUNCTION rm.refine_research_conjecture(
    p_conjecture_id uuid,
    p_expected_sha text,
    p_refined_body jsonb,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE candidate research_conjectures;
DECLARE target research_goals;
DECLARE created research_conjectures;
BEGIN
    IF nullif(btrim(p_actor), '') IS NULL OR nullif(btrim(p_reason), '') IS NULL THEN
        RAISE EXCEPTION 'Refining a conjecture requires a researcher and a reason' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO STRICT candidate FROM research_conjectures c WHERE c.id = p_conjecture_id;
    SELECT * INTO STRICT target FROM research_goals g WHERE g.id = candidate.goal_id FOR UPDATE;
    IF candidate.conjecture_sha256 IS DISTINCT FROM p_expected_sha THEN
        RAISE EXCEPTION 'Review the exact conjecture hash before refining' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM research_goal_selections s WHERE s.goal_id = target.id) THEN
        RAISE EXCEPTION 'Cannot refine candidates after a conjecture has been selected on this frame'
            USING ERRCODE = '23514';
    END IF;
    created := propose_research_conjecture(target.id, p_refined_body);
    IF created.id = candidate.id THEN
        RAISE EXCEPTION 'Refined conjecture must differ from the original candidate' USING ERRCODE = '23514';
    END IF;
    INSERT INTO research_conjecture_reviews (
        conjecture_id, goal_id, action, refined_conjecture_id, actor_ref, reason
    ) VALUES (
        candidate.id, target.id, 'refine', created.id, p_actor, p_reason
    );
    RETURN jsonb_build_object(
        'original', (SELECT to_jsonb(s) FROM research_conjecture_status s WHERE s.id = candidate.id),
        'refined', (SELECT to_jsonb(s) FROM research_conjecture_status s WHERE s.id = created.id)
    );
END $$;

CREATE FUNCTION rm.create_side_result_draft(
    p_motivating_goal_id uuid,
    p_source_conjecture_id uuid,
    p_title text,
    p_objective text,
    p_basis_version_ids jsonb,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE motivating research_goals;
DECLARE created research_goals;
DECLARE linked research_side_result_drafts;
DECLARE basis_ids jsonb;
DECLARE side_body jsonb;
BEGIN
    IF nullif(btrim(p_actor), '') IS NULL OR nullif(btrim(p_reason), '') IS NULL THEN
        RAISE EXCEPTION 'Creating a side-result draft requires a researcher and a reason' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO STRICT motivating FROM research_goals g WHERE g.id = p_motivating_goal_id;
    IF NOT EXISTS (SELECT 1 FROM research_goal_approvals a WHERE a.goal_id = motivating.id) THEN
        RAISE EXCEPTION 'A side-result draft must link to a confirmed motivating research goal' USING ERRCODE = '23514';
    END IF;
    IF p_source_conjecture_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM research_conjectures c
        WHERE c.id = p_source_conjecture_id AND c.goal_id = motivating.id
    ) THEN
        RAISE EXCEPTION 'The source conjecture does not belong to the motivating research goal' USING ERRCODE = '23514';
    END IF;
    basis_ids := coalesce(p_basis_version_ids, motivating.body -> 'basis_version_ids');
    side_body := jsonb_build_object(
        'title', p_title,
        'domain', motivating.body -> 'domain',
        'sensitivity', motivating.body -> 'sensitivity',
        'objective', p_objective,
        'basis_version_ids', basis_ids,
        'progress', jsonb_build_object(
            'kind', 'side_result',
            'motivating_goal_id', motivating.id::text
        )
    );
    created := create_research_goal(side_body, NULL);
    INSERT INTO research_side_result_drafts (
        motivating_goal_id, source_conjecture_id, side_goal_id, actor_ref, reason
    ) VALUES (
        motivating.id, p_source_conjecture_id, created.id, p_actor, p_reason
    )
    RETURNING * INTO linked;
    RETURN (SELECT to_jsonb(s) FROM research_side_result_status s WHERE s.id = linked.id);
END $$;

CREATE FUNCTION rm.list_goal_side_results(p_motivating_goal_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at ASC, s.id ASC), '[]'::jsonb)
    FROM research_side_result_status s
    WHERE s.motivating_goal_id = p_motivating_goal_id
$$;

CREATE FUNCTION rm.capture_conjecture_review_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'conjecture_review.recorded',
        NEW.recorded_at,
        NULL,
        'goal',
        NEW.goal_id,
        jsonb_build_object(
            'review_id', NEW.id,
            'conjecture_id', NEW.conjecture_id,
            'action', NEW.action,
            'refined_conjecture_id', NEW.refined_conjecture_id
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_conjecture_review_recorded AFTER INSERT ON rm.research_conjecture_reviews
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_conjecture_review_recorded();

CREATE FUNCTION rm.capture_side_result_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'side_result.recorded',
        NEW.recorded_at,
        NULL,
        'goal',
        NEW.motivating_goal_id,
        jsonb_build_object(
            'side_result_id', NEW.id,
            'side_goal_id', NEW.side_goal_id,
            'source_conjecture_id', NEW.source_conjecture_id
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_side_result_recorded AFTER INSERT ON rm.research_side_result_drafts
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_side_result_recorded();

REVOKE ALL ON FUNCTION
    rm.guard_rejected_conjecture_selection(),
    rm.reject_research_conjecture(uuid,text,text,text),
    rm.refine_research_conjecture(uuid,text,jsonb,text,text),
    rm.create_side_result_draft(uuid,uuid,text,text,jsonb,text,text),
    rm.list_goal_side_results(uuid),
    rm.capture_conjecture_review_recorded(),
    rm.capture_side_result_recorded()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.reject_research_conjecture(uuid,text,text,text),
    rm.refine_research_conjecture(uuid,text,jsonb,text,text),
    rm.create_side_result_draft(uuid,uuid,text,text,jsonb,text,text)
TO rm_human;

GRANT EXECUTE ON FUNCTION
    rm.list_goal_side_results(uuid)
TO rm_human, rm_verifier;
