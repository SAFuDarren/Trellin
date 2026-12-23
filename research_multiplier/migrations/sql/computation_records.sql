-- Append-only reproducible computation provenance linked to frozen claims,
-- exact evidence receipts, and Lean checks (#78).

CREATE TABLE rm.computation_records (
    id uuid PRIMARY KEY,
    claim_id uuid NOT NULL REFERENCES rm.claims(id),
    contract_sha256 rm.sha256_hex NOT NULL,
    evidence_id uuid REFERENCES rm.evidence(id),
    lean_check_id uuid REFERENCES rm.lean_checks(id),
    evidence_class text NOT NULL CHECK (evidence_class IN ('exact_certificate', 'numeric_observation', 'bounded_search')),
    domain text NOT NULL CHECK (btrim(domain) <> ''),
    tool_name text NOT NULL CHECK (btrim(tool_name) <> ''),
    tool_version text NOT NULL CHECK (btrim(tool_version) <> ''),
    code_version rm.sha256_hex NOT NULL,
    scope_sha256 rm.sha256_hex NOT NULL,
    input_sha256 rm.sha256_hex NOT NULL,
    result_sha256 rm.sha256_hex NOT NULL,
    certificate_sha256 rm.sha256_hex,
    verifier_name text,
    verifier_version text,
    checker_revision rm.sha256_hex,
    reproducible boolean NOT NULL DEFAULT false,
    record jsonb NOT NULL CHECK (jsonb_typeof(record) = 'object'),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((evidence_class = 'exact_certificate') OR (evidence_id IS NULL AND lean_check_id IS NULL AND certificate_sha256 IS NULL)),
    CHECK ((evidence_id IS NULL) OR (evidence_class = 'exact_certificate' AND certificate_sha256 IS NOT NULL AND verifier_name IS NOT NULL AND verifier_version IS NOT NULL))
);
CREATE INDEX computation_records_by_claim ON rm.computation_records (claim_id, recorded_at DESC, id);
CREATE INDEX computation_records_by_evidence ON rm.computation_records (evidence_id) WHERE evidence_id IS NOT NULL;
REVOKE ALL ON rm.computation_records FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER computation_records_append_only BEFORE UPDATE OR DELETE ON rm.computation_records
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE FUNCTION rm.computation_stale_reasons(rec rm.computation_records) RETURNS text[]
LANGUAGE sql STABLE SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT reason ORDER BY reason), ARRAY[]::text[])
    FROM (
        SELECT 'input_retired' AS reason
        FROM verification_input_retirements r
        WHERE r.input_kind = 'source'
          AND (
              r.sha256 = rec.input_sha256
              OR EXISTS (
                  SELECT 1 FROM jsonb_array_elements(coalesce(rec.record->'dependencies', '[]'::jsonb)) dep
                  WHERE dep->>'kind' = 'source' AND dep->>'sha256' = r.sha256
              )
          )
        UNION ALL
        SELECT 'verifier_retired' AS reason
        FROM verification_input_retirements r
        WHERE r.input_kind = 'verifier'
          AND (
              r.sha256 IN (rec.code_version, rec.checker_revision)
              OR EXISTS (
                  SELECT 1 FROM jsonb_array_elements(coalesce(rec.record->'dependencies', '[]'::jsonb)) dep
                  WHERE dep->>'kind' = 'verifier' AND dep->>'sha256' = r.sha256
              )
          )
        UNION ALL
        SELECT 'environment_retired' AS reason
        FROM verification_input_retirements r
        WHERE r.input_kind = 'environment'
          AND EXISTS (
              SELECT 1 FROM jsonb_array_elements(coalesce(rec.record->'dependencies', '[]'::jsonb)) dep
              WHERE dep->>'kind' = 'environment' AND dep->>'sha256' = r.sha256
          )
        UNION ALL
        SELECT 'basis_retired' AS reason
        FROM jsonb_array_elements(coalesce(rec.record->'dependencies', '[]'::jsonb)) dep
        JOIN formal_item_status item ON item.id::text = dep->>'id'
        WHERE dep->>'kind' = 'basis' AND (NOT item.admitted OR item.needs_recheck)
        UNION ALL
        SELECT 'evidence_needs_recheck' AS reason
        FROM evidence_foundation_status e
        WHERE rec.evidence_id IS NOT NULL AND e.id = rec.evidence_id AND e.needs_recheck
        UNION ALL
        SELECT 'evidence_returned' AS reason
        FROM evidence_foundation_status e
        WHERE rec.evidence_id IS NOT NULL AND e.id = rec.evidence_id AND e.review_status = 'returned'
    ) reasons
$$;
REVOKE ALL ON FUNCTION rm.computation_stale_reasons(rm.computation_records) FROM PUBLIC;

CREATE VIEW rm.computation_record_status WITH (security_barrier = true) AS
    SELECT
        rec.id,
        rec.claim_id,
        rec.contract_sha256,
        rec.evidence_id,
        rec.lean_check_id,
        rec.evidence_class,
        rec.domain,
        rec.tool_name,
        rec.tool_version,
        rec.code_version,
        rec.scope_sha256,
        rec.input_sha256,
        rec.result_sha256,
        rec.certificate_sha256,
        rec.verifier_name,
        rec.verifier_version,
        rec.checker_revision,
        rec.reproducible,
        rec.record,
        rec.recorded_at,
        e.review_status,
        rm.computation_stale_reasons(rec) AS stale_reasons,
        cardinality(rm.computation_stale_reasons(rec)) > 0 AS needs_recheck
    FROM rm.computation_records rec
    LEFT JOIN rm.evidence_foundation_status e ON e.id = rec.evidence_id;
REVOKE ALL ON rm.computation_record_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.computation_record_status TO rm_human, rm_verifier;

CREATE FUNCTION rm.record_computation(
    target_id uuid,
    target_claim uuid,
    target_contract text,
    target_evidence uuid,
    target_lean_check uuid,
    cls text,
    domain_name text,
    tool text,
    t_version text,
    c_version text,
    scope_sha text,
    input_sha text,
    result_sha text,
    cert_sha text,
    v_name text,
    v_version text,
    c_revision text,
    is_reproducible boolean,
    body jsonb
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE claim_row claims;
DECLARE ev_row evidence;
DECLARE check_row lean_checks;
DECLARE saved computation_records;
BEGIN
    SELECT * INTO claim_row FROM claims WHERE id = target_claim AND contract_sha256 = target_contract AND frozen_at IS NOT NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Frozen claim matching this computation scope was not found' USING ERRCODE = '23514';
    END IF;
    IF target_evidence IS NOT NULL THEN
        IF cls IS DISTINCT FROM 'exact_certificate' THEN
            RAISE EXCEPTION 'Only exact_certificate computations can attach to evidence' USING ERRCODE = '23514';
        END IF;
        SELECT * INTO ev_row FROM evidence WHERE id = target_evidence;
        IF NOT FOUND OR ev_row.claim_id IS DISTINCT FROM target_claim OR ev_row.contract_sha256 IS DISTINCT FROM target_contract THEN
            RAISE EXCEPTION 'Computation evidence does not match the frozen claim scope' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF target_lean_check IS NOT NULL THEN
        IF cls IS DISTINCT FROM 'exact_certificate' THEN
            RAISE EXCEPTION 'Only exact_certificate computations can link to a Lean check' USING ERRCODE = '23514';
        END IF;
        SELECT * INTO check_row FROM lean_checks WHERE id = target_lean_check;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Lean check not found' USING ERRCODE = '23514';
        END IF;
    END IF;
    INSERT INTO computation_records (
        id, claim_id, contract_sha256, evidence_id, lean_check_id, evidence_class,
        domain, tool_name, tool_version, code_version, scope_sha256, input_sha256,
        result_sha256, certificate_sha256, verifier_name, verifier_version,
        checker_revision, reproducible, record
    ) VALUES (
        target_id, target_claim, target_contract, target_evidence, target_lean_check, cls,
        domain_name, tool, t_version, c_version, scope_sha, input_sha,
        result_sha, cert_sha, v_name, v_version,
        c_revision, coalesce(is_reproducible, false), body
    )
    RETURNING * INTO saved;
    RETURN (SELECT to_jsonb(s) FROM computation_record_status s WHERE s.id = saved.id);
END $$;

CREATE FUNCTION rm.read_claim_computations(target_claim uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at DESC, s.id), '[]'::jsonb)
    FROM computation_record_status s
    WHERE s.claim_id = target_claim
$$;

CREATE FUNCTION rm.read_evidence_computation(target_evidence uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT to_jsonb(s)
    FROM computation_record_status s
    WHERE s.evidence_id = target_evidence
    ORDER BY s.recorded_at DESC, s.id
    LIMIT 1
$$;

CREATE FUNCTION rm.capture_computation_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'computation.recorded',
        NEW.recorded_at,
        NULL,
        'claim',
        NEW.claim_id,
        jsonb_build_object(
            'computation_id', NEW.id,
            'evidence_class', NEW.evidence_class,
            'evidence_id', NEW.evidence_id,
            'lean_check_id', NEW.lean_check_id
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_computation_recorded AFTER INSERT ON rm.computation_records
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_computation_recorded();

REVOKE ALL ON FUNCTION rm.record_computation(
    uuid,uuid,text,uuid,uuid,text,text,text,text,text,text,text,text,text,text,text,text,boolean,jsonb
), rm.read_claim_computations(uuid), rm.read_evidence_computation(uuid), rm.capture_computation_recorded()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION rm.record_computation(
    uuid,uuid,text,uuid,uuid,text,text,text,text,text,text,text,text,text,text,text,text,boolean,jsonb
) TO rm_human, rm_verifier;
GRANT EXECUTE ON FUNCTION rm.read_claim_computations(uuid), rm.read_evidence_computation(uuid) TO rm_human, rm_verifier;
