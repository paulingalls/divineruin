-- Keep in-flight activities occupying their slots across the deployment.
UPDATE async_activities
SET data = jsonb_build_object('slot', CASE data->>'activity_type'
    WHEN 'companion_errand' THEN 'companion'
    ELSE data->>'activity_type'
END) || data
WHERE NOT data ? 'slot'
  AND data->>'status' IN ('in_progress', 'resolving')
  AND data->>'activity_type' IN ('training', 'crafting', 'companion', 'companion_errand');

CREATE FUNCTION owns_portable_lab(player_id text)
RETURNS boolean
LANGUAGE sql
STABLE
AS $$
    SELECT EXISTS (
        SELECT 1 FROM player_inventory i
        WHERE i.player_id = $1
          AND i.item_id = 'artificers_portable_lab'
          AND i.tainted = false
          AND COALESCE((i.data->>'quantity')::int, 1) >= 1
    );
$$;

CREATE FUNCTION claim_activity_slot(player_id text, activity_type text)
RETURNS text
LANGUAGE plpgsql
VOLATILE
AS $$
DECLARE
    training_count bigint;
    crafting_count bigint;
    companion_count bigint;
BEGIN
    -- Count in a separate statement so a waiter sees the preceding claimant's insert.
    PERFORM pg_advisory_xact_lock(hashtextextended('activity_slot:' || $1, 0));

    SELECT count(*) FILTER (WHERE slot = 'training'),
           count(*) FILTER (WHERE slot = 'crafting'),
           count(*) FILTER (WHERE slot = 'companion')
    INTO training_count, crafting_count, companion_count
    FROM (
        SELECT a.data->>'slot' AS slot
        FROM async_activities a
        WHERE a.player_id = $1 AND a.data->>'status' IN ('in_progress', 'resolving')
        UNION ALL
        SELECT 'training'
        FROM training_activities t
        WHERE t.player_id = $1 AND t.state != 'complete'
    ) occupied;

    CASE $2
        WHEN 'training' THEN
            IF training_count > 0 THEN
                RAISE EXCEPTION USING ERRCODE = 'P7501', MESSAGE = 'Training slot is full';
            END IF;
            RETURN 'training';
        WHEN 'crafting' THEN
            IF crafting_count = 0 THEN
                RETURN 'crafting';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM players p
                WHERE p.player_id = $1 AND lower(p.data->>'class') = 'artificer'
            ) OR NOT owns_portable_lab($1) THEN
                RAISE EXCEPTION USING ERRCODE = 'P7501', MESSAGE = 'Crafting slot is full';
            END IF;
            IF training_count > 0 THEN
                RAISE EXCEPTION USING ERRCODE = 'P7501', MESSAGE = 'Both crafting and training slots are full';
            END IF;
            RETURN 'training';
        WHEN 'companion_errand' THEN
            IF companion_count > 0 THEN
                RAISE EXCEPTION USING ERRCODE = 'P7501', MESSAGE = 'Companion slot is full';
            END IF;
            RETURN 'companion';
        ELSE
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = format('Invalid activity type: %s', $2);
    END CASE;
END;
$$;
