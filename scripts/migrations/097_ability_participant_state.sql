CREATE FUNCTION pg_temp.ability_participant_state(actor jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    form jsonb := actor->'wild_shape';
    states jsonb := COALESCE(actor->'ability_states', '{}'::jsonb);
BEGIN
    IF form IS NULL THEN
        RETURN actor;
    END IF;
    IF form <> 'null'::jsonb THEN
        IF jsonb_typeof(states) <> 'object' THEN
            RAISE EXCEPTION 'participant % has wild_shape with invalid ability_states', actor->>'id'
                USING ERRCODE = '22023';
        END IF;
        IF states->'wild_shape' <> form THEN
            RAISE EXCEPTION 'participant % has conflicting wild_shape state', actor->>'id'
                USING ERRCODE = '22023';
        END IF;
        states := states || jsonb_build_object('wild_shape', form);
    END IF;
    RETURN (actor - 'wild_shape') || jsonb_build_object('ability_states', states);
END
$$;

CREATE FUNCTION pg_temp.ability_state_image(combat jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    SELECT jsonb_set(combat, '{participants}', COALESCE((
        SELECT jsonb_agg(pg_temp.ability_participant_state(actor) ORDER BY ordinal)
        FROM jsonb_array_elements(combat->'participants') WITH ORDINALITY AS actors(actor, ordinal)
    ), '[]'::jsonb), false)
$$;

CREATE FUNCTION pg_temp.ability_state_with_checkpoints(combat jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    SELECT CASE WHEN jsonb_typeof(combat->'round_checkpoints') = 'array'
        THEN jsonb_set(pg_temp.ability_state_image(combat), '{round_checkpoints}', (
            SELECT COALESCE(jsonb_agg(
                CASE WHEN checkpoint ? 'combat'
                     THEN jsonb_set(checkpoint, '{combat}', pg_temp.ability_state_image(checkpoint->'combat'))
                     ELSE checkpoint END ORDER BY ordinal), '[]'::jsonb)
            FROM jsonb_array_elements(combat->'round_checkpoints') WITH ORDINALITY AS entries(checkpoint, ordinal)
        ))
        ELSE pg_temp.ability_state_image(combat) END
$$;

WITH migrated AS (
    SELECT combat_id, pg_temp.ability_state_with_checkpoints(data) AS data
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
), migrated AS (
    SELECT player_id, key, receipt, image_key,
           CASE WHEN image_key = 'owner'
                THEN pg_temp.ability_participant_state(receipt->image_key)
                ELSE pg_temp.ability_state_with_checkpoints(receipt->image_key)
           END AS image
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

DROP FUNCTION pg_temp.ability_state_with_checkpoints(jsonb);
DROP FUNCTION pg_temp.ability_state_image(jsonb);
DROP FUNCTION pg_temp.ability_participant_state(jsonb);
