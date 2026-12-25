-- Append-only customization content digest pins on runs, deliveries, and plugin executions (#464, B7).

CREATE TABLE rm.customization_pins (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_kind text NOT NULL CHECK (subject_kind IN (
        'squad_run',
        'delivery',
        'plugin_run',
        'claim',
        'work_item'
    )),
    subject_id uuid NOT NULL,
    scope text NOT NULL CHECK (scope IN ('builtin', 'user', 'project')),
    kind text NOT NULL CHECK (kind IN ('workflow_template', 'plugin_config', 'skill', 'prompt')),
    customization_id text NOT NULL CHECK (customization_id ~ '^[a-z0-9][a-z0-9._-]{0,79}$'),
    schema_version integer NOT NULL CHECK (schema_version >= 1),
    sensitivity text NOT NULL CHECK (sensitivity IN ('public', 'restricted')),
    content_sha256 rm.sha256_hex NOT NULL,
    snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot) = 'object'),
    actor_ref text NOT NULL CHECK (length(btrim(actor_ref)) BETWEEN 1 AND 200),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (subject_kind, subject_id, kind, customization_id, content_sha256)
);
CREATE INDEX customization_pins_by_subject
    ON rm.customization_pins (subject_kind, subject_id, recorded_at ASC, id ASC);
CREATE INDEX customization_pins_by_digest
    ON rm.customization_pins (kind, customization_id, content_sha256);
REVOKE ALL ON rm.customization_pins FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

CREATE TRIGGER customization_pins_append_only
    BEFORE UPDATE OR DELETE ON rm.customization_pins
    FOR EACH ROW EXECUTE FUNCTION rm.reject_mutation();

CREATE VIEW rm.customization_pin_status WITH (security_barrier = true) AS
    SELECT
        id,
        subject_kind,
        subject_id,
        scope,
        kind,
        customization_id,
        schema_version,
        sensitivity,
        content_sha256,
        snapshot,
        actor_ref,
        recorded_at
    FROM rm.customization_pins;
REVOKE ALL ON rm.customization_pin_status FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;
GRANT SELECT ON rm.customization_pin_status TO rm_human, rm_scheduler, rm_verifier;

CREATE FUNCTION rm.pin_customization(
    p_subject_kind text,
    p_subject_id uuid,
    p_scope text,
    p_kind text,
    p_customization_id text,
    p_schema_version integer,
    p_sensitivity text,
    p_content_sha256 text,
    p_snapshot jsonb,
    p_actor text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
DECLARE saved customization_pins;
BEGIN
    INSERT INTO customization_pins (
        subject_kind, subject_id, scope, kind, customization_id,
        schema_version, sensitivity, content_sha256, snapshot, actor_ref
    ) VALUES (
        p_subject_kind, p_subject_id, p_scope, p_kind, p_customization_id,
        p_schema_version, p_sensitivity, p_content_sha256, p_snapshot, p_actor
    )
    ON CONFLICT (subject_kind, subject_id, kind, customization_id, content_sha256) DO NOTHING
    RETURNING * INTO saved;
    IF NOT FOUND THEN
        SELECT * INTO STRICT saved
        FROM customization_pins p
        WHERE p.subject_kind = p_subject_kind
          AND p.subject_id = p_subject_id
          AND p.kind = p_kind
          AND p.customization_id = p_customization_id
          AND p.content_sha256 = p_content_sha256;
    END IF;
    RETURN (SELECT to_jsonb(s) FROM customization_pin_status s WHERE s.id = saved.id);
END $$;

CREATE FUNCTION rm.list_customization_pins(
    p_subject_kind text,
    p_subject_id uuid
) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
    SELECT coalesce(jsonb_agg(to_jsonb(s) ORDER BY s.recorded_at ASC, s.id ASC), '[]'::jsonb)
    FROM customization_pin_status s
    WHERE s.subject_kind = p_subject_kind AND s.subject_id = p_subject_id
$$;

CREATE FUNCTION rm.capture_customization_pin_recorded() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, rm, pg_temp AS $$
BEGIN
    PERFORM append_workspace_event(
        'customization_pin.recorded',
        NEW.recorded_at,
        NULL,
        CASE WHEN NEW.subject_kind = 'claim' THEN 'claim' ELSE 'workspace' END,
        CASE WHEN NEW.subject_kind = 'claim' THEN NEW.subject_id ELSE NULL END,
        jsonb_build_object(
            'pin_id', NEW.id,
            'subject_kind', NEW.subject_kind,
            'subject_id', NEW.subject_id,
            'scope', NEW.scope,
            'kind', NEW.kind,
            'customization_id', NEW.customization_id,
            'content_sha256', NEW.content_sha256
        )
    );
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER publish_customization_pin_recorded AFTER INSERT ON rm.customization_pins
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION rm.capture_customization_pin_recorded();

REVOKE ALL ON FUNCTION
    rm.pin_customization(text,uuid,text,text,text,integer,text,text,jsonb,text),
    rm.list_customization_pins(text,uuid),
    rm.capture_customization_pin_recorded()
FROM PUBLIC, rm_human, rm_scheduler, rm_agent, rm_verifier;

GRANT EXECUTE ON FUNCTION
    rm.pin_customization(text,uuid,text,text,text,integer,text,text,jsonb,text),
    rm.list_customization_pins(text,uuid)
TO rm_human, rm_scheduler, rm_verifier;
