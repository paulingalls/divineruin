CREATE FUNCTION pg_temp.inner_fire_combat_keys(image jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    cursor_record jsonb;
    owners jsonb;
    migrated jsonb;
BEGIN
    CASE jsonb_typeof(image)
        WHEN 'object' THEN
            SELECT COALESCE(jsonb_object_agg(key, pg_temp.inner_fire_combat_keys(value)), '{}'::jsonb)
            INTO migrated FROM jsonb_each(image);
        WHEN 'array' THEN
            RETURN COALESCE((
                SELECT jsonb_agg(pg_temp.inner_fire_combat_keys(value) ORDER BY ordinal)
                FROM jsonb_array_elements(image) WITH ORDINALITY AS entries(value, ordinal)
            ), '[]'::jsonb);
        ELSE
            RETURN image;
    END CASE;

    IF migrated ? 'inner_fire_continuation' THEN
        cursor_record := migrated->'inner_fire_continuation';
        migrated := migrated - 'inner_fire_continuation';
        IF cursor_record <> 'null'::jsonb THEN
            owners := COALESCE(migrated->'ability_records', '{}'::jsonb);
            IF jsonb_typeof(owners) <> 'object' OR jsonb_typeof(cursor_record) <> 'object' THEN
                RAISE EXCEPTION 'invalid inner_fire_continuation or ability_records' USING ERRCODE = '22023';
            END IF;
            IF owners ? 'draethar_inner_fire' AND owners->'draethar_inner_fire' <> cursor_record THEN
                RAISE EXCEPTION 'conflicting inner_fire_continuation and ability_records.draethar_inner_fire'
                    USING ERRCODE = '22023';
            END IF;
            owners := owners || jsonb_build_object('draethar_inner_fire', cursor_record);
            migrated := migrated || jsonb_build_object('ability_records', owners);
        END IF;
    END IF;
    RETURN migrated;
END
$$;

WITH migrated AS MATERIALIZED (
    SELECT combat_id, data AS original, pg_temp.inner_fire_combat_keys(data) AS data
    FROM combat_instances FOR UPDATE
)
UPDATE combat_instances AS live SET data = migrated.data
FROM migrated WHERE live.combat_id = migrated.combat_id AND migrated.original <> migrated.data;

WITH scenes AS MATERIALIZED (
    SELECT player_id, flag.key, (flag.value #>> '{}')::jsonb AS receipt
    FROM players
    CROSS JOIN LATERAL jsonb_each(data->'flags') AS flag
    WHERE starts_with(flag.key, 'architect_scene:') OR starts_with(flag.key, 'still_scene:')
    FOR UPDATE OF players
), migrated AS MATERIALIZED (
    SELECT player_id, key, receipt, pg_temp.inner_fire_combat_keys(receipt->'snapshot') AS snapshot
    FROM scenes
), updated_flags AS (
    SELECT player_id, jsonb_object_agg(key, jsonb_set(receipt, '{snapshot}', snapshot)::text) AS flags
    FROM migrated
    WHERE snapshot <> receipt->'snapshot'
    GROUP BY player_id
)
UPDATE players AS player
SET data = jsonb_set(player.data, '{flags}', (player.data->'flags') || updated_flags.flags)
FROM updated_flags WHERE player.player_id = updated_flags.player_id;

DROP FUNCTION pg_temp.inner_fire_combat_keys(jsonb);
