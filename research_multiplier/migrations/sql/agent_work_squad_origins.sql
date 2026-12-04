-- A step owns its task before a delivery exists. Resolve just the requested
-- task IDs, independently of the recent-run window and of receipt state.
CREATE FUNCTION rm.read_agent_work_squad_origins(targets uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    IF targets IS NULL OR cardinality(targets) > 100 THEN
        RAISE EXCEPTION 'Invalid Agent Work origin batch' USING ERRCODE = '22023';
    END IF;
    RETURN (
        SELECT coalesce(jsonb_object_agg(step.task_id, jsonb_build_object(
                   'run_id', step.run_id, 'stage', step.stage)), '{}'::jsonb)
        FROM squad_run_steps step
        JOIN visible_squad_runs visible ON visible.id = step.run_id
        JOIN squad_runs run ON run.id = visible.id
        JOIN visible_agent_work work ON (work.id, work.workspace_id, work.user_id) =
                                        (step.task_id, run.workspace_id, run.user_id)
        WHERE step.task_id = ANY(targets)
    );
END $$;

REVOKE ALL ON FUNCTION rm.read_agent_work_squad_origins(uuid[])
    FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT EXECUTE ON FUNCTION rm.read_agent_work_squad_origins(uuid[]) TO rm_human;
