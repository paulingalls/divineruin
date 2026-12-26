-- Stall proxy: at least two closed play sessions and the latest known location
-- matches the location known before joining the newest one. Startup failures
-- are excluded. Players with no recorded moves are grouped by their stored location.
WITH visits AS (
    SELECT m.player_id, s.session_id, s.ended_at, min(m.joined_at) AS joined_at
    FROM session_members AS m
    JOIN sessions AS s USING (session_id)
    WHERE s.ended_at IS NOT NULL AND s.end_reason <> 'startup_failed'
    GROUP BY m.player_id, s.session_id
), ranked AS (
    SELECT *, row_number() OVER (PARTITION BY player_id ORDER BY ended_at DESC, session_id DESC) AS recent,
           count(*) OVER (PARTITION BY player_id) AS sessions
    FROM visits
)
SELECT COALESCE(latest.location, p.data->>'location_id') AS location, count(*) AS players
FROM ranked AS r
JOIN players AS p USING (player_id)
LEFT JOIN LATERAL (
    SELECT data->>'new_location' AS location
    FROM play_events
    WHERE player_id = r.player_id AND kind = 'location'
    ORDER BY created_at DESC, id DESC
    LIMIT 1
) AS latest ON true
LEFT JOIN LATERAL (
    SELECT data->>'new_location' AS location
    FROM play_events
    WHERE player_id = r.player_id AND kind = 'location' AND created_at < r.joined_at
    ORDER BY created_at DESC, id DESC
    LIMIT 1
) AS previous ON true
WHERE r.recent = 1 AND r.sessions >= 2 AND latest.location IS NOT DISTINCT FROM previous.location
GROUP BY COALESCE(latest.location, p.data->>'location_id')
ORDER BY players DESC, location NULLS LAST;
