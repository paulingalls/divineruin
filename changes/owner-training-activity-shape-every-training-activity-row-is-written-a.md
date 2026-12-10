Bump: patch

The REST server and Dungeon Master validate training starts, midpoint decisions, narration retries, and completed cycles against one stored-row contract. Invalid records report the row and field.

Release steps: For local databases with older training records, delete each rejected row from `training_activities` by the ID in the error before retrying the reader. Deletion discards that cycle.
