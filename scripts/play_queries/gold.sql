-- Current signed amounts are in gold. Creation is an opening balance.
-- Historical sinks retain silver. A current purchase's silver quote is
-- metadata for the same gold movement and must not be counted a second time.
WITH movements AS (
    SELECT 'gold' AS unit, data->>'source' AS source, (data->>'amount')::numeric AS amount
    FROM play_events
    WHERE kind = 'gold' AND data->>'source' <> 'creation'
    UNION ALL
    SELECT 'silver', data->>'sink_type', -(data->>'amount_sp')::numeric
    FROM play_events
    WHERE kind = 'historical_sink'
)
SELECT unit, source, coalesce(sum(amount) FILTER (WHERE amount > 0), 0) AS earned,
       coalesce(-sum(amount) FILTER (WHERE amount < 0), 0) AS spent
FROM movements
GROUP BY unit, source
ORDER BY unit, source;
