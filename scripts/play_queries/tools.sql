SELECT data->>'name' AS tool, count(*) FILTER (WHERE data->>'outcome' = 'refused') AS refusals,
       count(*) FILTER (WHERE data->>'outcome' = 'raised') AS errors
FROM play_events
WHERE kind = 'tool' AND data->>'outcome' IN ('refused', 'raised')
GROUP BY tool
ORDER BY count(*) DESC, tool;
