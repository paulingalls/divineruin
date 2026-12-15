CREATE FUNCTION pg_temp.roll_facts(image jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    item_key text;
    item jsonb;
    migrated jsonb := '{}'::jsonb;
BEGIN
    CASE jsonb_typeof(image)
        WHEN 'object' THEN
            FOR item_key, item IN SELECT key, value FROM jsonb_each(image) LOOP
                IF item_key = 'attacker_data' AND jsonb_typeof(item) = 'object' AND item ? 'season' THEN
                    IF item ? 'roll_facts' THEN
                        RAISE EXCEPTION 'attacker_data holds both season and roll_facts'
                            USING ERRCODE = '22023';
                    END IF;
                    item := (item - 'season')
                        || jsonb_build_object('roll_facts', jsonb_build_object('thyra_seasons', item->'season'));
                END IF;
                migrated := migrated || jsonb_build_object(item_key, pg_temp.roll_facts(item));
            END LOOP;
            RETURN migrated;
        WHEN 'array' THEN
            RETURN COALESCE((
                SELECT jsonb_agg(pg_temp.roll_facts(value) ORDER BY ordinal)
                FROM jsonb_array_elements(image) WITH ORDINALITY AS entries(value, ordinal)
            ), '[]'::jsonb);
        ELSE
            RETURN image;
    END CASE;
END
$$;

WITH migrated AS MATERIALIZED (
    SELECT combat_id, pg_temp.roll_facts(data) AS data
    FROM combat_instances
)
UPDATE combat_instances AS live SET data = migrated.data
FROM migrated WHERE live.combat_id = migrated.combat_id AND live.data <> migrated.data;

WITH scenes AS MATERIALIZED (
    SELECT player_id, flag.key, (flag.value #>> '{}')::jsonb AS receipt
    FROM players
    CROSS JOIN LATERAL jsonb_each(data->'flags') AS flag
    WHERE starts_with(flag.key, 'choir_scene_')
       OR starts_with(flag.key, 'architect_scene:')
       OR starts_with(flag.key, 'still_scene:')
), migrated AS MATERIALIZED (
    SELECT player_id, key, receipt, pg_temp.roll_facts(receipt) AS image
    FROM scenes
), updated_flags AS (
    SELECT player_id, jsonb_object_agg(key, image::text) AS flags
    FROM migrated
    WHERE image <> receipt
    GROUP BY player_id
)
UPDATE players AS player
SET data = jsonb_set(player.data, '{flags}', (player.data->'flags') || updated_flags.flags)
FROM updated_flags WHERE player.player_id = updated_flags.player_id;

DROP FUNCTION pg_temp.roll_facts(jsonb);
