CREATE FUNCTION pg_temp.structure_contact_keys(image jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    old_key text;
    new_key text;
    item jsonb;
    migrated jsonb := '{}'::jsonb;
BEGIN
    CASE jsonb_typeof(image)
        WHEN 'object' THEN
            FOR old_key, item IN SELECT key, value FROM jsonb_each(image) LOOP
                new_key := CASE old_key
                    WHEN 'thornwall_damage_round' THEN 'structure_contact_round'
                    WHEN 'thornwall_id' THEN 'structure_contact_id'
                    WHEN 'thornwall_blocked' THEN 'structure_blocked'
                    WHEN 'thornwall_damage' THEN 'structure_contact_damage'
                    WHEN 'thornwall_move' THEN 'structure_move'
                    ELSE old_key END;
                IF new_key <> old_key AND image ? new_key THEN
                    RAISE EXCEPTION 'conflicting combat keys % and %', old_key, new_key
                        USING ERRCODE = '22023';
                END IF;
                migrated := migrated || jsonb_build_object(new_key, pg_temp.structure_contact_keys(item));
            END LOOP;
            RETURN migrated;
        WHEN 'array' THEN
            RETURN COALESCE((
                SELECT jsonb_agg(pg_temp.structure_contact_keys(value) ORDER BY ordinal)
                FROM jsonb_array_elements(image) WITH ORDINALITY AS entries(value, ordinal)
            ), '[]'::jsonb);
        ELSE
            RETURN image;
    END CASE;
END
$$;

WITH migrated AS MATERIALIZED (
    SELECT combat_id, pg_temp.structure_contact_keys(data) AS data
    FROM combat_instances
)
UPDATE combat_instances AS live SET data = migrated.data
FROM migrated WHERE live.combat_id = migrated.combat_id AND live.data <> migrated.data;

WITH scenes AS MATERIALIZED (
    SELECT player_id, flag.key, (flag.value #>> '{}')::jsonb AS receipt,
           CASE WHEN starts_with(flag.key, 'choir_scene_') THEN 'owner' ELSE 'snapshot' END AS image_key
    FROM players
    CROSS JOIN LATERAL jsonb_each(data->'flags') AS flag
    WHERE starts_with(flag.key, 'choir_scene_')
       OR starts_with(flag.key, 'architect_scene:')
       OR starts_with(flag.key, 'still_scene:')
), migrated AS MATERIALIZED (
    SELECT player_id, key, receipt, image_key, pg_temp.structure_contact_keys(receipt->image_key) AS image
    FROM scenes
), updated_flags AS (
    SELECT player_id, jsonb_object_agg(key, jsonb_set(receipt, ARRAY[image_key], image)::text) AS flags
    FROM migrated
    WHERE image <> receipt->image_key
    GROUP BY player_id
)
UPDATE players AS player
SET data = jsonb_set(player.data, '{flags}', (player.data->'flags') || updated_flags.flags)
FROM updated_flags WHERE player.player_id = updated_flags.player_id;

DROP FUNCTION pg_temp.structure_contact_keys(jsonb);
