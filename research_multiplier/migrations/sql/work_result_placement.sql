-- Contextual attachments carry delivery and review provenance. They never add a proof edge.
CREATE TABLE rm.work_result_placement_decisions (
    run_id uuid PRIMARY KEY REFERENCES rm.squad_runs(id),
    action_id uuid NOT NULL UNIQUE,
    claim_id uuid NOT NULL REFERENCES rm.claims(id),
    decision text NOT NULL CHECK (decision IN ('attach','dismiss')),
    proposal_sha256 rm.sha256_hex NOT NULL,
    basis jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON rm.work_result_placement_decisions FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;
CREATE INDEX work_result_attachments_by_claim
    ON rm.work_result_placement_decisions (claim_id, recorded_at DESC, run_id)
    WHERE decision = 'attach';
CREATE TRIGGER work_result_placement_append_only BEFORE UPDATE OR DELETE ON rm.work_result_placement_decisions
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();
CREATE CONSTRAINT TRIGGER publish_work_result_placement
    AFTER INSERT ON rm.work_result_placement_decisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION rm.capture_workspace_change_event('activity', 'claim');

-- Form the durable proposal from authorized database records. Workbench also checks
-- the projected node, delivery objects and the original files before authorizing it.
CREATE FUNCTION rm.work_result_placement_basis(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT jsonb_build_object(
        'proposal', jsonb_build_object(
            'kind', 'contextual_attachment',
            'target', jsonb_build_object(
                'claim_id', c.id, 'contract_sha256', c.contract_sha256,
                'node_id', coalesce(note.node_id, 'goal:' || c.id::text)),
            'delivery', jsonb_build_object(
                'task_id', execution.task_id, 'generation', execution.generation,
                'delivery_sha256', execution.result_sha256),
            'basis', jsonb_build_object(
                'run_id', r.id, 'offer_id', offer.id, 'proof_note', offer.direction->'proof_note')),
        'accepting_review', jsonb_build_object(
            'task_id', review.task_id, 'generation', review.generation, 'delivery_sha256', review.result_sha256),
        'inputs', offer.inputs)
    FROM squad_runs r
    JOIN current_workspace_binding() binding USING (database_id,workspace_id)
    JOIN research_issue_offers offer ON offer.id = r.offer_id AND offer.user_id = r.user_id
    JOIN claims c ON c.id = (offer.direction->>'claim_id')::uuid
    JOIN claim_foundation_status foundation ON foundation.id = c.id
    JOIN LATERAL (
        SELECT count(*) AS n FROM squad_run_steps s WHERE s.run_id = r.id
    ) steps ON steps.n IN (2,4)
    JOIN squad_run_steps execution ON execution.run_id = r.id
        AND execution.stage = CASE steps.n WHEN 2 THEN 'execute' ELSE 'rework' END
    JOIN squad_run_steps review ON review.run_id = r.id
        AND review.stage = CASE steps.n WHEN 2 THEN 'review' ELSE 'review-rework' END
        AND (review.predecessor_id,review.predecessor_sha256) = (execution.task_id,execution.result_sha256)
    LEFT JOIN workbench_proof_drafts note ON note.user_id = r.user_id AND note.claim_id = c.id
        AND note.claim_id::text = offer.direction #>> '{proof_note,claim_id}'
        AND note.node_id = offer.direction #>> '{proof_note,node_id}'
        AND note.revision::text = offer.direction #>> '{proof_note,draft_revision}'
    WHERE r.id = $1 AND r.user_id = agent_work_user()
      AND (r.state,r.stage,r.outcome) = ('completed','report','passed')
      AND c.kind = 'researcher_claim' AND c.contract_sha256 IS NOT NULL
      AND c.status NOT IN ('archived','superseded') AND foundation.status <> 'needs_recheck'
      AND (offer.direction->'proof_note' = 'null'::jsonb OR note.revision IS NOT NULL)
      AND review.verdict = 'accept' AND review.result_sha256 IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM agent_work_reviews human
          WHERE human.decision = 'return' AND (human.task_id,human.generation) IN (
              (execution.task_id,execution.generation),(review.task_id,review.generation)))
$$;

CREATE FUNCTION rm.read_work_result_placement(target uuid, include_candidate boolean) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT jsonb_build_object('decision', to_jsonb(placement), 'candidate', preview.basis,
        'proposal_sha256', encode(sha256(convert_to(preview.basis::text, 'UTF8')), 'hex')) || visible.origin
    FROM visible_squad_runs visible
    LEFT JOIN work_result_placement_decisions placement ON placement.run_id = visible.id
    LEFT JOIN LATERAL (
        SELECT work_result_placement_basis(visible.id) AS basis
        WHERE $2 AND placement.run_id IS NULL AND visible.origin = '{}'::jsonb
        OFFSET 0
    ) preview ON true
    WHERE visible.id = $1
$$;

CREATE FUNCTION rm.record_work_result_placement(target uuid, action uuid, disposition text, expected rm.sha256_hex)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE current_record jsonb;
DECLARE existing jsonb;
DECLARE recorded work_result_placement_decisions;
BEGIN
    IF $1 IS NULL OR $2 IS NULL OR $3 IS NULL OR $3 NOT IN ('attach','dismiss') OR $4 IS NULL THEN
        RAISE EXCEPTION 'Invalid placement decision' USING ERRCODE = '22023';
    END IF;
    -- A run has one signed disposition. Competing decisions must see the winner's receipt.
    PERFORM pg_advisory_xact_lock(hashtextextended($1::text, 9089));
    current_record := read_work_result_placement($1, true);
    IF current_record IS NULL THEN
        RAISE EXCEPTION 'Work run unavailable' USING ERRCODE = 'P0002';
    END IF;
    IF current_record ? 'archived_workspace_id' THEN
        RAISE EXCEPTION 'Archived Work placements are read-only' USING ERRCODE = '23514';
    END IF;
    existing := current_record->'decision';
    IF existing <> 'null'::jsonb THEN
        IF (existing->>'action_id',existing->>'decision',existing->>'proposal_sha256') = ($2::text,$3,$4::text) THEN
            RETURN existing;
        END IF;
        RAISE EXCEPTION 'Work placement already decided' USING ERRCODE = '23505';
    END IF;
    IF current_record->>'proposal_sha256' IS DISTINCT FROM $4::text THEN
        RAISE EXCEPTION 'Work placement changed' USING ERRCODE = '23514';
    END IF;
    INSERT INTO work_result_placement_decisions (run_id,action_id,claim_id,decision,proposal_sha256,basis)
    VALUES ($1,$2,(current_record #>> '{candidate,proposal,target,claim_id}')::uuid,$3,$4,current_record->'candidate')
    RETURNING * INTO recorded;
    RETURN to_jsonb(recorded);
END $$;

CREATE FUNCTION rm.list_work_result_attachments(target uuid, after_time timestamptz, after_id uuid, page_size integer)
RETURNS TABLE (result jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT to_jsonb(placement) || visible.origin
    FROM work_result_placement_decisions placement JOIN visible_squad_runs visible ON visible.id = placement.run_id
    WHERE placement.claim_id = $1 AND placement.decision = 'attach'
      AND ($2 IS NULL OR placement.recorded_at < $2 OR (placement.recorded_at = $2 AND placement.run_id > $3))
    ORDER BY placement.recorded_at DESC, placement.run_id LIMIT least(greatest($4,1),101)
$$;

REVOKE ALL ON FUNCTION rm.work_result_placement_basis(uuid),
    rm.read_work_result_placement(uuid, boolean), rm.record_work_result_placement(uuid, uuid, text, rm.sha256_hex),
    rm.list_work_result_attachments(uuid, timestamptz, uuid, integer)
    FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;
GRANT EXECUTE ON FUNCTION rm.read_work_result_placement(uuid, boolean),
    rm.record_work_result_placement(uuid, uuid, text, rm.sha256_hex),
    rm.list_work_result_attachments(uuid, timestamptz, uuid, integer) TO rm_human;
