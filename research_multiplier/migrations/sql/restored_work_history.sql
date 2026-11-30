-- Each edge records both identities read from a checked project archive and
-- both identities minted for its restore. Ordinary reidentification creates no edge.
CREATE TABLE rm.restored_workspace_history (
    restored_database_id uuid PRIMARY KEY,
    restored_workspace_id uuid NOT NULL UNIQUE,
    archived_database_id uuid NOT NULL UNIQUE,
    archived_workspace_id uuid NOT NULL UNIQUE,
    CHECK (restored_database_id <> archived_database_id AND restored_workspace_id <> archived_workspace_id)
);
REVOKE ALL ON rm.restored_workspace_history FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

CREATE FUNCTION rm.reidentify_verified_archive(expected_database uuid, expected_workspace uuid, new_workspace uuid)
RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE archived database_identity;
DECLARE fresh_id uuid;
BEGIN
    SELECT * INTO STRICT archived FROM database_identity WHERE singleton FOR UPDATE;
    IF ROW(archived.id, archived.workspace_id) IS DISTINCT FROM ROW($1, $2) THEN
        RETURN NULL;
    END IF;
    IF EXISTS (SELECT 1 FROM restored_workspace_history
               WHERE archived_workspace_id = $3 OR restored_workspace_id = $3) THEN
        RAISE EXCEPTION 'The restored workspace identity is not new.' USING ERRCODE = '23514';
    END IF;
    fresh_id := reidentify_restored_database($1, $3);
    IF archived.workspace_id IS NOT NULL THEN
        INSERT INTO restored_workspace_history VALUES (fresh_id, $3, archived.id, archived.workspace_id);
    END IF;
    RETURN fresh_id;
END $$;
REVOKE ALL ON FUNCTION rm.reidentify_verified_archive(uuid, uuid, uuid) FROM PUBLIC;

-- A chain of restores confers read access only to verified ancestors of the current pair.
CREATE VIEW rm.readable_archive_origins AS
    WITH RECURSIVE history(database_id, workspace_id) AS (
        SELECT h.archived_database_id, h.archived_workspace_id
        FROM rm.current_workspace_binding() b JOIN rm.restored_workspace_history h
          ON (h.restored_database_id, h.restored_workspace_id) = (b.database_id, b.workspace_id)
        UNION
        SELECT h.archived_database_id, h.archived_workspace_id
        FROM history prior JOIN rm.restored_workspace_history h
          ON (h.restored_database_id, h.restored_workspace_id) = (prior.database_id, prior.workspace_id)
    )
    SELECT * FROM history;
REVOKE ALL ON rm.readable_archive_origins FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

-- Share the historical visibility predicate between list and detail only.
-- Dispatch, retry, review, lease and predecessor checks keep their exact current binding.
CREATE VIEW rm.visible_agent_work AS
    SELECT work.id, work.updated_at,
        (to_jsonb(work) - 'result_sha256') ||
        CASE WHEN work.workspace_id = binding.workspace THEN '{}'::jsonb
             ELSE jsonb_build_object('archived_workspace_id', work.workspace_id) END AS document
    FROM rm.agent_work_snapshot work
    CROSS JOIN (SELECT rm.agent_work_workspace() AS workspace, rm.agent_work_user() AS actor OFFSET 0) binding
    WHERE work.user_id = binding.actor AND (work.workspace_id = binding.workspace OR EXISTS (
        SELECT 1 FROM rm.readable_archive_origins h WHERE h.workspace_id = work.workspace_id
    ));
REVOKE ALL ON rm.visible_agent_work FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

CREATE OR REPLACE FUNCTION rm.list_agent_work() RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(document ORDER BY updated_at DESC, id), '[]'::jsonb) FROM visible_agent_work
$$;

CREATE OR REPLACE FUNCTION rm.read_agent_work(target uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT document FROM visible_agent_work WHERE id = target
$$;

-- Do not reuse this read scope for scheduling. Every queue, wakeup and
-- transition of a Squad run must still match its original physical binding.
CREATE VIEW rm.visible_squad_runs AS
    SELECT r.id, r.offer_id, r.created_at,
           CASE WHEN r.workspace_id <> b.workspace_id THEN jsonb_build_object('archived_workspace_id', r.workspace_id)
                ELSE '{}'::jsonb END AS origin
    FROM rm.squad_runs r CROSS JOIN rm.current_workspace_binding() b
    WHERE r.user_id = rm.agent_work_user() AND (
        (r.workspace_id, r.database_id) = (b.workspace_id, b.database_id) OR EXISTS (
            SELECT 1 FROM rm.readable_archive_origins h
            WHERE (h.workspace_id, h.database_id) = (r.workspace_id, r.database_id)
        )
    );
REVOKE ALL ON rm.visible_squad_runs FROM PUBLIC, rm_human, rm_agent, rm_scheduler, rm_verifier;

CREATE OR REPLACE FUNCTION rm.read_squad_run(target uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT squad_run_projection(r.id) || r.origin FROM visible_squad_runs r WHERE r.id = $1
$$;

CREATE OR REPLACE FUNCTION rm.list_squad_runs(offer_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(squad_run_projection(recent.id) || recent.origin
                              ORDER BY recent.created_at DESC, recent.id), '[]'::jsonb)
    FROM (SELECT r.id, r.created_at, r.origin FROM visible_squad_runs r WHERE $1 IS NULL OR r.offer_id = $1
          ORDER BY r.created_at DESC, r.id LIMIT 100) recent
$$;
