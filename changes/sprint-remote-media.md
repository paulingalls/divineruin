Bump: minor

The app no longer carries every sound and picture. Music, location pictures and most place sounds download the first time they are needed and stay on the phone. A new place can now arrive with its own sound and picture without an app update.

A place is never silent while its sound downloads. One of three stand-in loops in the app plays until the real one is ready. The game server tells each player's app what is near the party, so the sounds and pictures of the current region, and of a region one exit away, are usually on the phone before anyone walks in. Combat music is fetched at the start of every session. If it has not arrived when a fight starts, the fight's own sounds play at once and the music joins in later. Dice, interface and combat hit sounds stay in the app.

The phone keeps up to 64 MB of downloads and drops the least recently used ones first. It checks each file before playing it.

For authors, a sound or picture row says whether its file ships in the app or downloads. Deploying or applying a content release uploads the files that download, under names taken from their contents, before the release goes live. Publishing the same release again uploads nothing.

The simulator test that needs a microphone is now its own Proof task, `native-microphone`. The other simulator journeys run on any Mac set up for them.

This has run against a local S3-compatible store and the iOS simulator only. No production bucket exists yet.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 121, writes the local database and makes no paid calls. The local server then serves the downloads itself, so no bucket is needed.
2. Before the first production deploy, create the DigitalOcean Spaces bucket with public read of its objects. This is billed and needs the human's approval. Set `MEDIA_BASE_URL` in the production env file to the bucket's public address. Put `MEDIA_S3_BUCKET`, `MEDIA_S3_ENDPOINT`, `MEDIA_S3_REGION`, `MEDIA_S3_ACCESS_KEY_ID` and `MEDIA_S3_SECRET_ACCESS_KEY` in a separate private file, and export its path as `MEDIA_PUBLISH_ENV_FILE` in the operator shell.
3. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production and the bucket (about 31 MB), makes no paid provider calls, applies migration 121, uploads and verifies the files, and seeds before starting the services.
4. After the deploy, release the iOS build, because older builds cannot download sounds or pictures. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity.
