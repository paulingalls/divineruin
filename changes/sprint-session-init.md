Bump: minor

The session-start hydration is now covered by one schema, closing the last open game event. The agent sends a declared character snapshot instead of the raw stored player row. It refuses a snapshot that is missing a stored field, where it used to fill in 0/0 HP, "Adventurer" and stats of 10. Mobile reads the validated snapshot directly, with no fallback defaults. The player record's equipment shape now lives only in the player schema.

A player row missing a field the player schema requires (name, class, level, xp, location_id, hp, attributes, ac, proficiencies, saving_throw_proficiencies, equipment or gold) can no longer start a session. Current creation writes all of them. Rows from much older builds might not.

Release steps: before deploying the agent, run this query against production: `SELECT player_id FROM players WHERE data ? 'location_id' AND NOT (data ?& array['name','class','level','xp','hp','attributes','ac','proficiencies','saving_throw_proficiencies','equipment','gold'])`. It must return no rows. Repair any it returns. Then deploy the agent before the mobile build.
