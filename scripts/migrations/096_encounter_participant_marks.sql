CREATE FUNCTION pg_temp.encounter_participant_marks(actor jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    WITH keys(family, legacy, local, default_value) AS (
        VALUES ('choir', 'choir_reaction', 'reaction', 'null'::jsonb),
               ('choir', 'choir_silence_exposed', 'silence_exposed', 'false'::jsonb),
               ('choir', 'choir_suppression', 'suppression', 'null'::jsonb),
               ('choir', 'choir_movement_round', 'movement_round', 'null'::jsonb),
               ('still', 'still_dormant', 'dormant', 'false'::jsonb)
    ), families AS (
        SELECT family, array_agg(legacy) AS legacy,
               jsonb_object_agg(local, actor->legacy) FILTER (WHERE actor->legacy <> default_value) AS mark
        FROM keys
        WHERE actor ? legacy
        GROUP BY family
    )
    SELECT CASE WHEN count(*) = 0 THEN actor ELSE
        (actor - ARRAY(SELECT unnest(legacy) FROM families))
        || jsonb_build_object('family_marks', COALESCE(
            jsonb_object_agg(family, mark) FILTER (WHERE mark IS NOT NULL), '{}'::jsonb))
        END
    FROM families
$$;

CREATE FUNCTION pg_temp.encounter_marks_image(combat jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    SELECT jsonb_set(combat, '{participants}', COALESCE((
        SELECT jsonb_agg(pg_temp.encounter_participant_marks(actor) ORDER BY ordinal)
        FROM jsonb_array_elements(combat->'participants') WITH ORDINALITY AS actors(actor, ordinal)
    ), '[]'::jsonb), false)
$$;

CREATE FUNCTION pg_temp.encounter_marks_with_checkpoints(combat jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    SELECT CASE WHEN jsonb_typeof(combat->'round_checkpoints') = 'array'
        THEN jsonb_set(pg_temp.encounter_marks_image(combat), '{round_checkpoints}', (
            SELECT COALESCE(jsonb_agg(
                CASE WHEN checkpoint ? 'combat'
                     THEN jsonb_set(checkpoint, '{combat}', pg_temp.encounter_marks_image(checkpoint->'combat'))
                     ELSE checkpoint END ORDER BY ordinal), '[]'::jsonb)
            FROM jsonb_array_elements(combat->'round_checkpoints') WITH ORDINALITY AS entries(checkpoint, ordinal)
        ))
        ELSE pg_temp.encounter_marks_image(combat) END
$$;

WITH migrated AS (
    SELECT combat_id, pg_temp.encounter_marks_with_checkpoints(data) AS data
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
                THEN pg_temp.encounter_participant_marks(receipt->image_key)
                ELSE pg_temp.encounter_marks_with_checkpoints(receipt->image_key)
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

DROP FUNCTION pg_temp.encounter_marks_with_checkpoints(jsonb);
DROP FUNCTION pg_temp.encounter_marks_image(jsonb);
DROP FUNCTION pg_temp.encounter_participant_marks(jsonb);
