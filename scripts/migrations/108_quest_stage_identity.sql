-- Guidance ranks quests by this timestamp, so the backfill must preserve it.
ALTER TABLE player_quests DISABLE TRIGGER trg_player_quests_updated_at;

DO $$
DECLARE
    invalid RECORD;
BEGIN
    SELECT pq.player_id, pq.quest_id, pq.data->'current_stage' AS stage
    INTO invalid
    FROM player_quests pq
    LEFT JOIN quests q ON q.id = pq.quest_id
    WHERE COALESCE(pq.data->>'status', 'active') = 'active'
      AND NOT CASE
          WHEN jsonb_typeof(pq.data->'current_stage') = 'number'
               AND pq.data->>'current_stage' ~ '^[0-9]+$'
          THEN COALESCE((pq.data->>'current_stage')::numeric < jsonb_array_length(q.data->'stages'), false)
          ELSE false
      END
    LIMIT 1;

    IF FOUND THEN
        RAISE EXCEPTION 'Cannot migrate player % quest % with current_stage %',
            invalid.player_id, invalid.quest_id, invalid.stage;
    END IF;
END $$;

WITH legacy AS (
    SELECT pq.player_id, pq.quest_id, pq.data, q.data->'stages' AS stages,
           CASE WHEN pq.data->>'current_stage' ~ '^[0-9]+$'
                THEN (pq.data->>'current_stage')::numeric END AS position
    FROM player_quests pq
    LEFT JOIN quests q ON q.id = pq.quest_id
),
converted AS (
    SELECT player_id, quest_id,
           (data - 'current_stage') ||
           jsonb_build_object('completed_stages', COALESCE((
               SELECT jsonb_agg(stage->'id' ORDER BY ordinal)
               FROM jsonb_array_elements(stages) WITH ORDINALITY AS entries(stage, ordinal)
               WHERE ordinal <= COALESCE(position, jsonb_array_length(stages))
           ), '[]'::jsonb)) ||
           CASE WHEN COALESCE(data->>'status', 'active') = 'active'
                THEN jsonb_build_object('stage_id', stages->(position::int)->'id')
                ELSE '{}'::jsonb END AS data
    FROM legacy
)
UPDATE player_quests pq SET data = converted.data
FROM converted
WHERE (pq.player_id, pq.quest_id) = (converted.player_id, converted.quest_id);

ALTER TABLE player_quests ENABLE TRIGGER trg_player_quests_updated_at;
