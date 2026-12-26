-- Each recorded fighter exit is one exposure, including repeat fights at the same level.
SELECT CASE WHEN e.data ? 'encounter_id' THEN 'authored' ELSE 'generated' END AS source,
       COALESCE(e.data->>'encounter_id', e.data->>'generated_family') AS encounter,
       f.level, count(*) AS exposures, count(*) FILTER (WHERE f.died) AS deaths
FROM fight_members AS f
JOIN play_events AS e ON e.id = f.start_event_id
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3;
