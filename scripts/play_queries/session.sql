-- The session row distinguishes an empty session from an unknown session ID.
SELECT s.session_id, s.end_reason, e.id AS event_id, e.created_at, e.player_id, e.kind, e.data
FROM sessions AS s
LEFT JOIN play_events AS e ON e.session_id = s.session_id
WHERE s.session_id = $1
ORDER BY e.created_at, e.id;
