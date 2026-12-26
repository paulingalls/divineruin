-- Denominator: spoken replies with measured first audio. Exactly 1500 ms is
-- within budget. Unmeasured replies and interruptions are separate counts.
WITH totals AS (
    SELECT count(*) FILTER (WHERE data->>'outcome' = 'spoken'
                             AND (data->>'duration_ms')::numeric > 1500) AS over_budget,
           count(*) FILTER (WHERE data->>'outcome' = 'spoken') AS measured,
           count(*) FILTER (WHERE data->>'outcome' = 'unmeasured') AS unmeasured,
           count(*) FILTER (WHERE data->>'outcome' = 'interrupted') AS interrupted
    FROM play_events
    WHERE kind = 'latency'
)
SELECT over_budget, measured, round(100.0 * over_budget / nullif(measured, 0), 2) AS percent_over_budget,
       unmeasured, interrupted
FROM totals;
