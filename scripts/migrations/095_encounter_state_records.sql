CREATE FUNCTION pg_temp.encounter_record_image(combat jsonb) RETURNS jsonb
LANGUAGE SQL IMMUTABLE STRICT AS $$
    SELECT CASE WHEN combat ?| ARRAY['architect_encounter', 'choir_encounter', 'still_encounter', 'choir_silences']
        THEN (combat - ARRAY['architect_encounter', 'choir_encounter', 'still_encounter', 'choir_silences'])
             || jsonb_build_object('family_records',
                 CASE WHEN combat->>'architect_encounter' IS NOT NULL
                     THEN jsonb_build_object('architect', combat->'architect_encounter')
                     ELSE '{}'::jsonb END
                 || CASE WHEN combat->>'still_encounter' IS NOT NULL
                     THEN jsonb_build_object('still', combat->'still_encounter')
                     ELSE '{}'::jsonb END
                 || CASE WHEN combat->>'choir_encounter' IS NOT NULL
                     THEN jsonb_build_object('choir', combat->'choir_encounter' || jsonb_build_object(
                         'silences', COALESCE(combat->'choir_silences', '{}'::jsonb)
                     ))
                     ELSE '{}'::jsonb END
             )
        ELSE combat END
$$;

WITH migrated AS (
    SELECT combat_id,
           CASE WHEN jsonb_typeof(data->'round_checkpoints') = 'array'
               THEN jsonb_set(pg_temp.encounter_record_image(data), '{round_checkpoints}', (
                   SELECT COALESCE(jsonb_agg(
                       CASE WHEN checkpoint ? 'combat'
                           THEN jsonb_set(checkpoint, '{combat}', pg_temp.encounter_record_image(checkpoint->'combat'))
                           ELSE checkpoint END ORDER BY ordinal), '[]'::jsonb)
                   FROM jsonb_array_elements(data->'round_checkpoints') WITH ORDINALITY AS entries(checkpoint, ordinal)
               ))
               ELSE pg_temp.encounter_record_image(data) END AS data
    FROM combat_instances
)
UPDATE combat_instances AS live SET data = migrated.data
FROM migrated WHERE live.combat_id = migrated.combat_id AND live.data <> migrated.data;

WITH scenes AS MATERIALIZED (
    SELECT player_id, flag.key, (flag.value #>> '{}')::jsonb AS receipt
    FROM players
    CROSS JOIN LATERAL jsonb_each(data->'flags') AS flag
    WHERE starts_with(flag.key, 'architect_scene:') OR starts_with(flag.key, 'still_scene:')
), migrated AS (
    SELECT player_id, key, receipt,
           pg_temp.encounter_record_image(receipt->'snapshot') AS snapshot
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

DROP FUNCTION pg_temp.encounter_record_image(jsonb);
