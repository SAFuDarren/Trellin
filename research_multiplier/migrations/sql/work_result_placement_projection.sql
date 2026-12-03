-- The disposition names the exact delivered version. Live source and proof
-- fidelity are checked by the exact-run view, independently of this history.
CREATE VIEW rm.visible_work_result_placements AS
    SELECT delivery.task_id, state.status,
           jsonb_build_object(
               'placement', jsonb_build_object('status', state.status, 'reason', state.reason),
               'placement_decision', jsonb_build_object(
                   'run_id', placement.run_id, 'action_id', placement.action_id,
                   'decision', placement.decision, 'target', placement.basis #> '{proposal,target}')
           ) AS projection
    FROM rm.work_result_placement_decisions placement
    JOIN rm.visible_squad_runs visible ON visible.id = placement.run_id
    JOIN rm.squad_runs run ON run.id = visible.id
    JOIN rm.squad_run_steps delivery ON delivery.run_id = placement.run_id
        AND delivery.task_id = (placement.basis #>> '{proposal,delivery,task_id}')::uuid
        AND delivery.generation = (placement.basis #>> '{proposal,delivery,generation}')::integer
        AND delivery.result_sha256 = (placement.basis #>> '{proposal,delivery,delivery_sha256}')::rm.sha256_hex
    -- Verify visibility by the indexed signed task. Keep this lookup tied
    -- to that task so global counts need only walk the recorded decisions.
    JOIN LATERAL (
        SELECT work.archived FROM rm.visible_agent_work work
        WHERE (work.id, work.workspace_id, work.user_id, work.generation, work.result_sha256) =
              (delivery.task_id, run.workspace_id, run.user_id, delivery.generation, delivery.result_sha256)
        OFFSET 0
    ) task ON true
    CROSS JOIN LATERAL (
        SELECT CASE WHEN task.archived THEN 'historical'
                    WHEN placement.decision = 'attach' THEN 'attached' ELSE 'dismissed' END AS status,
               CASE WHEN task.archived THEN 'archived_run'
                    WHEN placement.basis #> '{proposal,basis,proof_note}' = 'null'::jsonb THEN 'recorded_claim'
                    ELSE 'recorded_proof_note' END AS reason
    ) state;
REVOKE ALL ON rm.visible_work_result_placements FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

CREATE FUNCTION rm.read_work_result_task_placement(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT projection FROM visible_work_result_placements WHERE task_id = $1
$$;

CREATE FUNCTION rm.read_work_result_linked_page(after_at timestamptz, after_task uuid, page_size integer) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    WITH page AS MATERIALIZED (
        SELECT read_work_result_page($1,$2,$3) AS document
    ), placements AS NOT MATERIALIZED (
        SELECT task_id, projection, status FROM visible_work_result_placements
    ), counts AS (
        -- Current signed deliveries were unplaced in the underlying inventory.
        -- Archived deliveries already count as historical there.
        SELECT count(*) FILTER (WHERE status = 'attached') AS attached,
               count(*) FILTER (WHERE status = 'dismissed') AS dismissed
        FROM placements
    )
    SELECT jsonb_build_object(
        'counts', (page.document->'counts') || jsonb_build_object(
            'unplaced', (page.document #>> '{counts,unplaced}')::bigint - counts.attached - counts.dismissed
        ) || CASE WHEN counts.attached > 0 THEN jsonb_build_object('attached', counts.attached) ELSE '{}'::jsonb END
          || CASE WHEN counts.dismissed > 0 THEN jsonb_build_object('dismissed', counts.dismissed) ELSE '{}'::jsonb END,
        'rows', coalesce((
            SELECT jsonb_agg(
                CASE WHEN placement.task_id IS NULL THEN item.document
                     ELSE (item.document - 'placement') || placement.projection END ORDER BY item.position
            )
            FROM jsonb_array_elements(page.document->'rows') WITH ORDINALITY AS item(document,position)
            LEFT JOIN placements placement ON placement.task_id = (item.document #>> '{task,id}')::uuid
        ), '[]'::jsonb)
    )
    FROM page CROSS JOIN counts
$$;

REVOKE ALL ON FUNCTION rm.read_work_result_task_placement(uuid),
    rm.read_work_result_linked_page(timestamptz,uuid,integer)
    FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;
GRANT EXECUTE ON FUNCTION rm.read_work_result_task_placement(uuid),
    rm.read_work_result_linked_page(timestamptz,uuid,integer) TO rm_human;
