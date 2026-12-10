CREATE FUNCTION accessible_workspaces(player_id text, location_id text)
RETURNS text[]
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    accessible text[] := ARRAY['field'];
    rental_type text;
BEGIN
    FOR rental_type IN
        SELECT r.workspace_type
        FROM workspace_rentals r
        WHERE r.player_id = $1
          AND r.location_id = $2
          AND (r.expires_at IS NULL OR r.expires_at > NOW())
    LOOP
        IF rental_type NOT IN ('field', 'workshop', 'forge', 'laboratory') THEN
            RAISE EXCEPTION 'Invalid workspace_rentals.workspace_type: %', rental_type;
        END IF;
        accessible := array_append(accessible, rental_type);
    END LOOP;

    IF owns_portable_lab($1) THEN
        accessible := accessible || ARRAY['workshop', 'laboratory'];
    END IF;

    RETURN ARRAY(SELECT DISTINCT workspace_type FROM unnest(accessible) AS workspace_type ORDER BY workspace_type);
END;
$$;
