-- Reuse the same current and verified archive scope as exact task reads.
-- Expose typed receipt keys to the owner of the read function, so the history
-- scan and counts do not serialize every task document.
CREATE OR REPLACE VIEW rm.visible_agent_work AS
    SELECT work.id, work.updated_at,
        (to_jsonb(work) - 'result_sha256') ||
        CASE WHEN work.workspace_id = binding.workspace THEN '{}'::jsonb
             ELSE jsonb_build_object('archived_workspace_id', work.workspace_id) END AS document,
        work.workspace_id, work.user_id, work.generation, work.result_sha256, work.spec,
        work.workspace_id <> binding.workspace AS archived
    FROM rm.agent_work_snapshot work
    CROSS JOIN (SELECT rm.agent_work_workspace() AS workspace, rm.agent_work_user() AS actor OFFSET 0) binding
    WHERE work.user_id = binding.actor AND (work.workspace_id = binding.workspace OR EXISTS (
        SELECT 1 FROM rm.readable_archive_origins h WHERE h.workspace_id = work.workspace_id
    ));

CREATE FUNCTION rm.read_work_result_page(after_at timestamptz, after_task uuid, page_size integer) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM agent_work_workspace();
    PERFORM agent_work_user();
    IF $3 IS NULL OR $3 NOT BETWEEN 1 AND 100 OR ($1 IS NOT NULL AND $2 IS NULL) THEN
        RAISE EXCEPTION 'Invalid Work result page' USING ERRCODE = '22023';
    END IF;

    RETURN (
        WITH delivered AS NOT MATERIALIZED (
            SELECT * FROM visible_agent_work WHERE result_sha256 IS NOT NULL
        ), squad_receipts AS NOT MATERIALIZED (
            SELECT s.*, run.offer_id, run.outcome, run.workspace_id, run.user_id
            FROM squad_run_steps s JOIN visible_squad_runs scope ON scope.id = s.run_id
            JOIN squad_runs run ON run.id = scope.id
            WHERE s.result_sha256 IS NOT NULL
        ), receipts AS (
            SELECT work.id, attempt.finished_at, previous.id AS predecessor_id,
                step.run_id, step.offer_id, step.stage, step.verdict, step.outcome,
                CASE WHEN work.archived AND step.run_id IS NULL THEN 'archived_delivery'
                     WHEN work.archived THEN 'archived_run'
                     WHEN step.stage IN ('execute', 'review') AND EXISTS (
                         SELECT 1 FROM squad_run_steps rework
                         WHERE rework.run_id = step.run_id AND rework.stage = 'rework'
                             AND rework.result_sha256 IS NOT NULL
                     ) THEN 'superseded_by_rework'
                     WHEN step.stage IN ('execute', 'rework') AND EXISTS (
                         SELECT 1 FROM squad_run_steps review
                         WHERE review.run_id = step.run_id
                             AND review.stage = CASE WHEN step.stage = 'execute' THEN 'review' ELSE 'review-rework' END
                             AND review.predecessor_id = work.id
                             AND review.predecessor_sha256 = work.result_sha256 AND review.verdict = 'return'
                     ) THEN 'squad_review_returned'
                     WHEN work.spec->>'mode' = 'review' AND previous.id IS NOT NULL THEN 'review_of_delivery'
                     WHEN work.spec->>'mode' = 'review' THEN 'predecessor_unavailable'
                     ELSE 'claim_binding_unavailable' END AS reason
            FROM delivered work
            JOIN agent_work_attempts attempt ON (attempt.task_id, attempt.generation) = (work.id, work.generation)
            LEFT JOIN squad_receipts step
              ON (step.task_id, step.generation, step.result_sha256, step.workspace_id, step.user_id) =
                 (work.id, work.generation, work.result_sha256, work.workspace_id, work.user_id)
             AND (step.predecessor_id::text, step.predecessor_sha256::text)
                 IS NOT DISTINCT FROM (work.spec->>'predecessor_id', work.spec->>'predecessor_sha256')
             AND work.spec->>'mode' = CASE WHEN step.stage IN ('review', 'review-rework') THEN 'review' ELSE 'draft' END
            LEFT JOIN delivered previous
              ON previous.id = CASE
                     WHEN pg_input_is_valid(work.spec->>'predecessor_id', 'uuid')
                     THEN (work.spec->>'predecessor_id')::uuid END
             AND previous.result_sha256::text = work.spec->>'predecessor_sha256'
             AND previous.workspace_id = work.workspace_id
             AND (work.spec->>'mode' = 'review' OR step.stage = 'rework')
        ), history AS MATERIALIZED (
            SELECT receipts.*,
                CASE WHEN reason = 'review_of_delivery' THEN 'supporting'
                     WHEN reason IN ('archived_delivery', 'archived_run', 'superseded_by_rework') THEN 'historical'
                     ELSE 'unplaced' END AS placement
            FROM receipts
        ), counts AS (
            SELECT count(*) FILTER (WHERE placement = 'supporting') AS supporting,
                   count(*) FILTER (WHERE placement = 'historical') AS historical,
                   count(*) AS total
            FROM history
        ), page AS MATERIALIZED (
            SELECT * FROM history
            WHERE $2 IS NULL
                OR ($1 IS NOT NULL AND finished_at IS NULL)
                OR finished_at < $1
                OR (finished_at IS NOT DISTINCT FROM $1 AND id > $2)
            ORDER BY finished_at DESC NULLS LAST, id
            LIMIT $3 + 1
        )
        SELECT jsonb_build_object(
            'counts', jsonb_build_object('unplaced', total - supporting - historical, 'supporting', supporting)
                || CASE WHEN historical > 0 THEN jsonb_build_object('historical', historical) ELSE '{}'::jsonb END,
            'rows', coalesce((
                SELECT jsonb_agg(jsonb_build_object(
                    'task', read_agent_work(page.id),
                    'predecessor', CASE WHEN page.predecessor_id IS NOT NULL THEN read_agent_work(page.predecessor_id) END,
                    'placement', jsonb_build_object('status', page.placement, 'reason', page.reason),
                    'squad', CASE WHEN page.run_id IS NOT NULL THEN jsonb_build_object(
                        'run_id', page.run_id, 'offer_id', page.offer_id, 'stage', page.stage,
                        'verdict', page.verdict, 'outcome', page.outcome) END
                ) ORDER BY page.finished_at DESC NULLS LAST, page.id)
                FROM page
            ), '[]'::jsonb)
        )
        FROM counts
    );
END $$;

REVOKE ALL ON FUNCTION rm.read_work_result_page(timestamptz, uuid, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION rm.read_work_result_page(timestamptz, uuid, integer) TO rm_human;
