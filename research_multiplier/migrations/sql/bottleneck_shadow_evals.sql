-- Append-only reviewable bottleneck evaluation cases, split disjointness,
-- sensitivity enforcement, and staleness tracking (#80).

CREATE TABLE rm.bottleneck_eval_cases (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_key text NOT NULL CHECK (case_key ~ '^[a-z][a-z0-9_-]{0,63}$'),
    claim_id uuid REFERENCES rm.claims(id),
    contract_sha256 rm.sha256_hex,
    category text NOT NULL CHECK (category IN (
        'repeated_attempts',
        'invalid_reduction',
        'missed_reuse',
        'costly_dead_end',
        'upstream_decomposition_failure'
    )),
    case_kind text NOT NULL CHECK (case_kind IN (
        'proof',
        'refutation',
        'unresolved',
        'multi_route',
        'computation_assisted'
    )),
    expected_outcome text NOT NULL CHECK (expected_outcome IN ('verified', 'refuted', 'open')),
    split text NOT NULL CHECK (split IN ('development', 'holdout')),
    sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'restricted')),
    scope_sha256 rm.sha256_hex NOT NULL,
    evidence_versions jsonb NOT NULL CHECK (jsonb_typeof(evidence_versions) = 'array'),
    source_record jsonb NOT NULL CHECK (jsonb_typeof(source_record) = 'object'),
    recorded_by text NOT NULL CHECK (length(btrim(recorded_by)) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (case_key),
    CHECK ((claim_id IS NULL) OR (contract_sha256 IS NOT NULL))
);
CREATE INDEX bottleneck_eval_cases_by_split ON rm.bottleneck_eval_cases (split, recorded_at DESC, id);
CREATE INDEX bottleneck_eval_cases_by_scope ON rm.bottleneck_eval_cases (scope_sha256);
CREATE INDEX bottleneck_eval_cases_by_claim ON rm.bottleneck_eval_cases (claim_id) WHERE claim_id IS NOT NULL;
REVOKE ALL ON rm.bottleneck_eval_cases FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER bottleneck_eval_cases_append_only BEFORE UPDATE OR DELETE ON rm.bottleneck_eval_cases
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE TABLE rm.bottleneck_eval_case_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id uuid NOT NULL REFERENCES rm.bottleneck_eval_cases(id),
    decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    approved_sensitivity text NOT NULL CHECK (approved_sensitivity IN ('public', 'restricted')),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 4000),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX bottleneck_eval_case_reviews_by_case
    ON rm.bottleneck_eval_case_reviews (case_id, recorded_at DESC, id DESC);
REVOKE ALL ON rm.bottleneck_eval_case_reviews FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER bottleneck_eval_case_reviews_append_only BEFORE UPDATE OR DELETE ON rm.bottleneck_eval_case_reviews
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE FUNCTION rm.bottleneck_case_stale_reasons(rec rm.bottleneck_eval_cases) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT reason ORDER BY reason), ARRAY[]::text[])
    FROM (
        SELECT 'source_retired' AS reason
        FROM jsonb_array_elements(rec.evidence_versions) dep
        JOIN verification_input_retirements r
          ON r.input_kind = 'source' AND r.sha256 = dep->>'sha256'
        WHERE dep->>'kind' IN ('source', 'contract', 'basis_source')
        UNION ALL
        SELECT 'verifier_retired' AS reason
        FROM jsonb_array_elements(rec.evidence_versions) dep
        JOIN verification_input_retirements r
          ON r.input_kind = 'verifier' AND r.sha256 = dep->>'sha256'
        WHERE dep->>'kind' IN ('verifier', 'checker')
        UNION ALL
        SELECT 'environment_retired' AS reason
        FROM jsonb_array_elements(rec.evidence_versions) dep
        JOIN verification_input_retirements r
          ON r.input_kind = 'environment' AND r.sha256 = dep->>'sha256'
        WHERE dep->>'kind' = 'environment'
        UNION ALL
        SELECT 'evidence_needs_recheck' AS reason
        FROM jsonb_array_elements(rec.evidence_versions) dep
        JOIN evidence_foundation_status e ON e.id::text = dep->>'id'
        WHERE dep->>'kind' = 'evidence' AND (e.needs_recheck OR e.review_status = 'returned')
        UNION ALL
        SELECT 'computation_needs_recheck' AS reason
        FROM jsonb_array_elements(rec.evidence_versions) dep
        JOIN computation_record_status c ON c.id::text = dep->>'id'
        WHERE dep->>'kind' = 'computation' AND c.needs_recheck
        UNION ALL
        SELECT 'claim_contract_changed' AS reason
        FROM claims cl
        WHERE rec.claim_id IS NOT NULL
          AND cl.id = rec.claim_id
          AND cl.contract_sha256 IS DISTINCT FROM rec.contract_sha256
    ) reasons
$$;
REVOKE ALL ON FUNCTION rm.bottleneck_case_stale_reasons(rm.bottleneck_eval_cases)
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT EXECUTE ON FUNCTION rm.bottleneck_case_stale_reasons(rm.bottleneck_eval_cases)
TO rm_human, rm_verifier;

CREATE VIEW rm.bottleneck_eval_case_status WITH (security_barrier = true) AS
    SELECT
        c.id,
        c.case_key,
        c.claim_id,
        c.contract_sha256,
        c.category,
        c.case_kind,
        c.expected_outcome,
        c.split,
        c.sensitivity,
        c.scope_sha256,
        c.evidence_versions,
        c.source_record,
        c.recorded_by,
        c.recorded_at,
        coalesce(rev.decision, 'pending_review') AS review_status,
        rev.approved_sensitivity,
        rev.actor_ref AS reviewed_by,
        rev.reason AS review_reason,
        rev.recorded_at AS reviewed_at,
        rm.bottleneck_case_stale_reasons(c) AS stale_reasons,
        cardinality(rm.bottleneck_case_stale_reasons(c)) > 0 AS needs_recheck
    FROM rm.bottleneck_eval_cases c
    LEFT JOIN LATERAL (
        SELECT r.decision, r.approved_sensitivity, r.actor_ref, r.reason, r.recorded_at
        FROM rm.bottleneck_eval_case_reviews r
        WHERE r.case_id = c.id
        ORDER BY r.recorded_at DESC, r.id DESC
        LIMIT 1
    ) rev ON true;
REVOKE ALL ON rm.bottleneck_eval_case_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.bottleneck_eval_case_status TO rm_human, rm_verifier;

CREATE FUNCTION rm.capture_bottleneck_case(
    p_case_key text,
    p_claim_id uuid,
    p_contract_sha256 text,
    p_category text,
    p_case_kind text,
    p_expected_outcome text,
    p_split text,
    p_sensitivity text,
    p_scope_sha256 text,
    p_evidence_versions jsonb,
    p_source_record jsonb,
    p_actor text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE claim_row claims;
DECLARE saved bottleneck_eval_cases;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('rm.bottleneck_eval_cases', 17));
    IF p_claim_id IS NOT NULL THEN
        SELECT * INTO claim_row FROM claims WHERE id = p_claim_id AND frozen_at IS NOT NULL;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Frozen claim matching this bottleneck case was not found' USING ERRCODE = '23514';
        END IF;
        IF claim_row.contract_sha256 IS DISTINCT FROM p_contract_sha256 THEN
            RAISE EXCEPTION 'Bottleneck contract digest does not match the frozen claim' USING ERRCODE = '23514';
        END IF;
        IF claim_row.sensitivity = 'restricted' AND p_sensitivity <> 'restricted' THEN
            RAISE EXCEPTION 'A restricted claim cannot be captured as a public evaluation case' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF EXISTS (
        SELECT 1 FROM bottleneck_eval_cases existing
        WHERE existing.scope_sha256 = p_scope_sha256 AND existing.split <> p_split
    ) THEN
        RAISE EXCEPTION 'A recorded bottleneck scope cannot move between development and holdout splits' USING ERRCODE = '23514';
    END IF;
    INSERT INTO bottleneck_eval_cases (
        case_key, claim_id, contract_sha256, category, case_kind, expected_outcome,
        split, sensitivity, scope_sha256, evidence_versions, source_record, recorded_by
    ) VALUES (
        p_case_key, p_claim_id, p_contract_sha256, p_category, p_case_kind, p_expected_outcome,
        p_split, p_sensitivity, p_scope_sha256, p_evidence_versions, p_source_record, p_actor
    )
    RETURNING * INTO saved;
    RETURN (SELECT to_jsonb(s) FROM bottleneck_eval_case_status s WHERE s.id = saved.id);
END $$;

CREATE FUNCTION rm.review_bottleneck_case(
    p_case_id uuid,
    p_decision text,
    p_approved_sensitivity text,
    p_actor text,
    p_reason text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE case_row bottleneck_eval_cases;
BEGIN
    SELECT * INTO case_row FROM bottleneck_eval_cases WHERE id = p_case_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Bottleneck evaluation case not found' USING ERRCODE = '23514';
    END IF;
    IF case_row.sensitivity = 'restricted' AND p_approved_sensitivity <> 'restricted' THEN
        RAISE EXCEPTION 'A restricted bottleneck case cannot be approved for public evaluation' USING ERRCODE = '23514';
    END IF;
    INSERT INTO bottleneck_eval_case_reviews (
        case_id, decision, approved_sensitivity, actor_ref, reason
    ) VALUES (
        p_case_id, p_decision, p_approved_sensitivity, p_actor, p_reason
    );
    RETURN (SELECT to_jsonb(s) FROM bottleneck_eval_case_status s WHERE s.id = p_case_id);
END $$;

CREATE FUNCTION rm.list_bottleneck_cases(
    p_split text DEFAULT NULL,
    p_review_status text DEFAULT NULL
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at ASC, s.id ASC), '[]'::jsonb)
    FROM bottleneck_eval_case_status s
    WHERE (p_split IS NULL OR s.split = p_split)
      AND (p_review_status IS NULL OR s.review_status = p_review_status)
$$;

CREATE FUNCTION rm.capture_bottleneck_case_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'bottleneck_case.recorded',
        NEW.recorded_at,
        NULL,
        CASE WHEN NEW.claim_id IS NOT NULL THEN 'claim' ELSE 'workspace' END,
        NEW.claim_id,
        jsonb_build_object(
            'case_id', NEW.id,
            'case_key', NEW.case_key,
            'category', NEW.category,
            'case_kind', NEW.case_kind,
            'split', NEW.split,
            'sensitivity', NEW.sensitivity
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_bottleneck_case_recorded AFTER INSERT ON rm.bottleneck_eval_cases
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_bottleneck_case_recorded();

CREATE FUNCTION rm.capture_bottleneck_case_reviewed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE target_claim uuid;
BEGIN
    SELECT claim_id INTO target_claim FROM bottleneck_eval_cases WHERE id = NEW.case_id;
    PERFORM append_workspace_event(
        'bottleneck_case.reviewed',
        NEW.recorded_at,
        NULL,
        CASE WHEN target_claim IS NOT NULL THEN 'claim' ELSE 'workspace' END,
        target_claim,
        jsonb_build_object(
            'case_id', NEW.case_id,
            'review_id', NEW.id,
            'decision', NEW.decision,
            'approved_sensitivity', NEW.approved_sensitivity
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_bottleneck_case_reviewed AFTER INSERT ON rm.bottleneck_eval_case_reviews
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_bottleneck_case_reviewed();

REVOKE ALL ON FUNCTION
    rm.capture_bottleneck_case(text,uuid,text,text,text,text,text,text,text,jsonb,jsonb,text),
    rm.review_bottleneck_case(uuid,text,text,text,text),
    rm.list_bottleneck_cases(text,text),
    rm.capture_bottleneck_case_recorded(),
    rm.capture_bottleneck_case_reviewed()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.capture_bottleneck_case(text,uuid,text,text,text,text,text,text,text,jsonb,jsonb,text)
TO rm_human, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.review_bottleneck_case(uuid,text,text,text,text)
TO rm_human;

GRANT EXECUTE ON FUNCTION
    rm.list_bottleneck_cases(text,text)
TO rm_human, rm_verifier;
