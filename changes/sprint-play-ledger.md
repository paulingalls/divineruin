Bump: minor

Every session now leaves a record, and nine questions about play can be answered with one command.

- Each session has a row from before the DM first speaks, closed with a reason however it ends: a goodbye, the idle or time limit, a dropped connection, a takeover, a shutdown or a crash. It shows who was present and when.
- Gold, XP, location moves, quest changes and deaths are logged as they happen, in the same step as the change itself, so the log and the player's state cannot disagree. Starting gold is logged but not counted as income. Every death counts, with a mark when its cost was waived.
- Each fight records who fought, how it ended, how many rounds it took, and each player's level, health and falls as it ended, before revival or rewards.
- Each tool the DM uses is logged with its duration and whether it worked, was refused or failed. Each spoken reply is logged with the time from the player's last word to the DM's voice starting on the server. The trip to the phone is not included. Neither log can delay a reply.
- `bun run play:query` lists the questions and runs a report: one session's timeline, deadliest fights, where players stall, leveling speed, gold made and spent, slow replies, how sessions end, refused or failing tools, and busiest locations. It cannot write, and it refuses a remote database unless `SEED_PRODUCTION=1` is set. What a player costs waits for the cost work.
- No speech and no free text is stored in these logs. Deleting a player deletes their history.
- When two players press Leave together, the second Leave is now honored and that player gets a recap. Before, it was ignored and the session stayed open for two more minutes.
- A guest who drops while joining now gets the usual two minutes to return. Before, they could stay in the party for good.

Migrations 128, 129 and 130 add `sessions`, `session_members`, `play_events` and `fight_members`. Migration 129 moves every `sink_event_log` row into `play_events` and permanently drops the old table. The stamp columns on `session_summaries` stay as history and are no longer written.

Release steps:

1. On the production host, stop the services and take the verified backup as in steps 1 and 2 of 0.136.0, naming the file `pre-play-ledger.dump`. This stops production services, reads production and has no paid API calls. An earlier DM process fails every merchant purchase after migration 129, so it must not run during the migration.
2. Run `bash scripts/deploy-up.sh` from the same checkout. It migrates, seeds and starts the new services. It writes production and has no paid API calls.
3. On a local stack, run `bun run migrate` and then `bun run seed` with Valkey running, before starting the agent or worker. These commands write the local database and have no paid API calls.

Do not roll back to an earlier agent build after migration 129: merchant purchases there write to the dropped table and fail. Recover with a corrective release, or restore the backup and start the saved earlier images directly.
