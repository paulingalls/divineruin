Bump: minor

Every place now has its own background sound by day and by night. The Accord forge and training hall are no longer silent, and towns, villages and the forest have night sounds. In the Ashmark, the Hollow drone plays at the front, the Lost Voices and the Architect's Works. The Still sounds like a perfect spring meadow.

The Hollow now breaks the mixing rules. Its drone stays level while the DM speaks, cuts to silence for a moment every twelve seconds, and wavers in pitch. The music of deep corruption wavers too. A texture left sounding in the last place no longer follows the player into the next one.

For authors, one content row describes each sound: its file, how it plays, how it mixes and the prompt and settings that can make it again. Location pictures have rows of their own. The app's sound and picture lists are generated from those rows, and `content check` refuses a place without a day or night sound, or a sound without a file.

A content release made before this version lacks the required place sounds, so it can no longer be rolled back to. The rollback command refuses it and changes nothing.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 120, writes the local database and makes no paid calls.
2. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production, makes no paid provider calls, applies migration 120 and seeds before starting the services.
3. After the deploy, release the iOS build, because the new sounds are bundled in the app. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity. Older builds do not contain the five new loops or the Still's meadow.
