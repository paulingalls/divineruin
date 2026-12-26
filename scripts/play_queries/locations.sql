-- Re-entry counts as another visit. Initial positions are not recorded moves.
SELECT data->>'new_location' AS location, count(*) AS entries
FROM play_events
WHERE kind = 'location'
GROUP BY location
ORDER BY entries DESC, location;
