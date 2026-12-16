CREATE FUNCTION pg_temp.inner_fire_combat_keys(image jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    cursor_record jsonb;
    owners jsonb;
    migrated jsonb;
    player_image record;
    session_flags jsonb;
    spent jsonb;
    owner_record jsonb;
    has_use_list boolean;
BEGIN
    CASE jsonb_typeof(image)
        WHEN 'object' THEN
            IF image ? 'combat' AND image ? 'players' THEN
                FOR player_image IN SELECT key, value FROM jsonb_each(image->'players') LOOP
                    session_flags := player_image.value->'session_flags';
                    IF session_flags ? 'draethar_inner_fire_used' THEN
                        IF jsonb_typeof(session_flags->'draethar_inner_fire_used') <> 'boolean' THEN
                            RAISE EXCEPTION 'invalid draethar_inner_fire_used session flag' USING ERRCODE = '22023';
                        END IF;
                        IF session_flags->'draethar_inner_fire_used' = 'true'::jsonb THEN
                            spent := COALESCE(image #> '{combat,inner_fire_used_by}', '[]'::jsonb);
                            IF jsonb_typeof(spent) <> 'array' THEN
                                RAISE EXCEPTION 'invalid inner_fire_used_by list' USING ERRCODE = '22023';
                            END IF;
                            image := jsonb_set(image, '{combat,inner_fire_used_by}', spent || to_jsonb(player_image.key));
                        END IF;
                        image := image #- ARRAY['players', player_image.key, 'session_flags', 'draethar_inner_fire_used'];
                    END IF;
                END LOOP;
            END IF;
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

    has_use_list := migrated ? 'inner_fire_used_by';
    spent := COALESCE(migrated->'inner_fire_used_by', '[]'::jsonb);
    IF has_use_list THEN
        IF jsonb_typeof(spent) <> 'array' THEN
            RAISE EXCEPTION 'invalid inner_fire_used_by list' USING ERRCODE = '22023';
        END IF;
        IF EXISTS (
            SELECT FROM jsonb_array_elements(spent) AS ids(value)
            WHERE jsonb_typeof(value) <> 'string' OR value = '""'::jsonb
        ) THEN
            RAISE EXCEPTION 'invalid inner_fire_used_by player id' USING ERRCODE = '22023';
        END IF;
    END IF;

    cursor_record := NULLIF(migrated->'inner_fire_continuation', 'null'::jsonb);
    migrated := migrated - 'inner_fire_continuation' - 'inner_fire_used_by';
    IF cursor_record IS NOT NULL OR (has_use_list AND spent <> '[]'::jsonb) THEN
        owners := COALESCE(migrated->'ability_records', '{}'::jsonb);
        IF jsonb_typeof(owners) <> 'object'
           OR (cursor_record IS NOT NULL AND jsonb_typeof(cursor_record) <> 'object') THEN
            RAISE EXCEPTION 'invalid inner_fire_continuation or ability_records' USING ERRCODE = '22023';
        END IF;
        owner_record := '{}'::jsonb;
        IF cursor_record IS NOT NULL THEN
            IF owners ? 'draethar_inner_fire' AND owners->'draethar_inner_fire' <> cursor_record THEN
                RAISE EXCEPTION 'conflicting inner_fire_continuation and ability_records.draethar_inner_fire'
                    USING ERRCODE = '22023';
            END IF;
            spent := spent || (cursor_record->'player_id');
            owner_record := jsonb_build_object('continuation', cursor_record);
        END IF;
        SELECT jsonb_agg(value ORDER BY first_seen) INTO spent FROM (
            SELECT value, min(ordinal) AS first_seen
            FROM jsonb_array_elements(spent) WITH ORDINALITY AS ids(value, ordinal)
            GROUP BY value
        ) AS unique_ids;
        owner_record := owner_record || jsonb_build_object('used_by', spent);
        owners := owners || jsonb_build_object('draethar_inner_fire', owner_record);
        migrated := migrated || jsonb_build_object('ability_records', owners);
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
