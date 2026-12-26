-- Wall-clock seconds, including offline time, from creation or the previous
-- level-up to the next level-up. Multi-level awards form one interval. Without
-- a recorded creation, timing starts at the first recorded level-up.
WITH milestones AS (
    SELECT player_id, created_at, id, kind,
           lag(created_at) OVER (PARTITION BY player_id ORDER BY created_at, id) AS previous_at
    FROM play_events
    WHERE (kind = 'gold' AND data->>'source' = 'creation')
       OR (kind = 'xp' AND (data->>'level_after')::integer > (data->>'level_before')::integer)
)
SELECT p.player_id, count(m.previous_at) AS intervals,
       round(avg(extract(epoch FROM m.created_at - m.previous_at)), 2) AS mean_seconds
FROM players AS p
LEFT JOIN milestones AS m ON m.player_id = p.player_id AND m.kind = 'xp'
GROUP BY p.player_id
ORDER BY p.player_id;
