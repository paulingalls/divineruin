# Changelog

## 0.138.2

Prevent native Maestro checks from starting an adb server on the host while preserving access to the checkout's Android emulator.

Release steps: none.

## 0.138.1

The nightly test job runs at normal scheduling priority so concurrent builds are less likely to starve it into timeouts.

Release steps:

- Run `bash scripts/super-test-install.sh` on the Mac Mini from a checkout of the stamped release before the next nightly. Deploy timing is independent. Wait for any active nightly to finish before reinstalling because the installer unloads the existing job. The command updates the local schedule and its runner copies, makes no paid calls, and writes no production data.

## 0.138.0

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

## 0.137.1

Proof now chooses a direct importer to represent each family for widely shared
acceptance helpers when available. A test file's own task takes precedence.
The total number of helper keys stays the same.

Release steps: none.

## 0.137.0

The app is now tested on Android as well as iOS.

- Ten of the eleven app journeys run on an Android emulator: launch, sign-in, gestures, the fight with the choir, patron abilities, Iron Resolve, both inventory journeys, live materials and media download. The microphone journey stays on iOS, because sound fed to the Android emulator reached the app in only one run of five.
- Each checkout creates its own Android emulator on first use and removes it with its worktree. Test runs never touch a connected phone or another project's emulator.
- The nightly runs eight journeys four to a platform and swaps them the next night. Launch and sign-in run on both platforms every night, and the microphone journey runs on iOS every night. The log gives each journey's last pass per platform, and the run fails when one is more than 48 hours old.
- The line that says where a sign-in code was sent is easier to read. Inventory quantity badges no longer cover item names, and region names on the map sit clear of their markers.
- Test databases started by the Choir and local test scripts now remove their storage when they finish. Each run used to leave up to 143 MB behind.

Release steps:

1. On the nightly Mac, after merge and before the next 00:30 run, in a clean and updated `develop` checkout: run `bun install --frozen-lockfile`, then `bash scripts/super-test-install.sh`. The installed runner is a copy. The installer refuses by name if an Android tool is missing. It needs the Android SDK and JDK 17, makes no paid calls and writes nothing to production.
2. In production, run the standard `deploy-up.sh` from the release checkout. This release adds no migration. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.

## 0.136.4

The player hints integration test gives agent startup a separate clock and reports Python thread stacks when startup or delivery stalls.

Release steps: none.

## 0.136.3

The DM's scene, NPC presence, dispositions and weather share one world-clock reading on every prompt rebuild.

Release steps: none.

## 0.136.2

Python acceptance tests declare their Proof family in the test file. Adding or renaming one no longer requires editing a central pattern, and coverage measurement digests survive the migration.

Release steps: none.

## 0.136.1

Local reseeds now clear cached game content after saving the new rows, so the next read sees the update immediately. Local reseeds require a reachable Valkey and report a failure if they cannot clear the cache.

Release steps: none.

## 0.136.0

The story's scripted moments are now content, and a whole region can go live while people are playing.

- The opening scene, the wounded rider and the lost scout are written as scenes and events in the game pack instead of engine code. A different game can write its own first minutes. The old modules, and the registry that admitted them, are gone.
- The Hollow ambush in the north fields now happens. It is heard once, when the party arrives at that point in the quest or is already there. A party that flees can start the fight again.
- Finishing the Greyvale quest brings one whisper from the lead player's patron, with its own mood. It replaces the generic one, and a favor whisper due to that player at the same moment does not double it. Favor earned is unchanged.
- In a party, everyone present for an event gets its personal rewards, once per character. A guest who was in the rider's fight holds the fragment and the quest, and does not meet the rider again when they lead. A patron's whisper is spoken only for the lead player.
- Walking back into the market now counts as arriving there, so the rider can also find a player who left and came back.
- The DM is told which voice belongs to each person when the party enters a room.
- A region of five places, six voiced people, two quests, three fights and a scripted scene was applied to a running server, worker and DM with nothing rebuilt or restarted. A session already open stays on its own release, and a new session can play the region.
- Faction arrivals, the ruins ripple and the Millhaven siege are still held back.
- Applying content now reads a running container's version from the container itself, so an image rebuilt under the same tag no longer breaks the preview.

Migrations 125 and 126 add tables for events and scenes. Migration 127 permanently drops the retired `scene_encounters` table. Content snapshots already made keep their own copy until they are retired. Scene progress saved by an older build is not carried over, so an existing local character can meet the lost scout again, and the rider does not come for them.

Release steps:

1. On the production host, export the existing `DEPLOY_ENV_FILE`, `MEDIA_PUBLISH_ENV_FILE`, `COMPOSE_PROJECT_NAME`, and managed Postgres `DATABASE_URL` in the release checkout. `deploy-up.sh` refuses without the media publisher file. Run `docker compose -f deploy/compose.yml stop agent worker world` before taking the backup. This stops production services and has no paid API calls.
2. Run `pg_dump --dbname="$DATABASE_URL" --format=custom --file=pre-scene-registry-drop.dump` and verify the backup with `pg_restore --list pre-scene-registry-drop.dump`. These commands read production and write the local backup. After both succeed, run `bash scripts/deploy-up.sh` from the same checkout. Deployment builds, publishes media, migrates and seeds before starting the new services. It writes production and has no paid API calls. Migration and seeding commit separately. If seeding fails after migration 127, keep the services stopped while fixing forward or restoring the backup.
3. On a local stack, run `bun run migrate` and then `bun run seed` before starting the agent or worker. These commands write the local database and have no paid API calls.

Applying or rolling back to a pre-drop content artifact with current tooling fails with `unbound: scene_encounters.json`. The v0.134.0 seed tool fails on the missing `public.scene_encounters` relation and rolls back. Newly started agent and worker builds immediately preceding the drop fail preflight on `scene_encounters`. The v0.134.0 binaries fail earlier on the newer `regions.json` fields. Running sessions retain access to their pinned snapshots until those snapshots retire. Recover with a corrective release or restore the pre-drop backup and start the saved pre-drop images directly. Running `deploy-up.sh` would apply migration 127 again.

After the merge, on the Mac that runs the nightly tests, run `bash scripts/super-test-install.sh` from a clean, updated develop checkout. It updates the local scheduler and has no paid calls or production writes.

## 0.135.2

Proof now skips type-only imports when deciding which Bun tests need to rerun.

Release steps: none.

## 0.135.1

Simulator checks reuse the iOS development build across checkouts and load each run's app code and API from its own Metro server. The scheduled checks share one new build per run. Local Postgres startup waits for the TCP listener before migrations begin.

Release steps: After merge and before the next scheduled super run, run `bash scripts/super-test-install.sh` and `cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"` from a clean, updated develop checkout on the Mac that runs super. These commands update the local scheduler and require no paid services or production writes.

## 0.135.0

The world changes while you are away.

- Outdoors, the DM now knows what the sky is doing. Each surface region has its own weather for each season, everyone in a region shares it, and it changes when the time of day does. The DM no longer rolls or invents it. The Still keeps its own false spring. Weather has no effect on checks, prices or sound, and a forecast from Druidcraft or expert Nature is still made up.
- What an NPC feels about you fades back toward their usual manner when nothing renews it: one step every 28 real days for a major character, every 14 for a minor one. Grudges fade at the same rate. Any deed that earns a standing starts the clock again. Prices, secrets, mentors and social checks all follow the faded standing. Companions do not fade.
- The Hollow's hold on each region creeps over months, and world news can report when it passes a threshold. Greyvale reaches its first in about two months. Nothing in play reads the level yet, so combat, gear wear and resonance are unchanged.
- The world worker runs a third job, `corruption`. A month of missed ticks gives exactly the same level and reports as a month of running.

Release steps:

1. On a local stack, run `bun run seed` from the repository root, then restart the agent and the world worker. It writes the local database and makes no paid calls. This release adds no migration of its own.
2. In production, run the standard `deploy-up.sh` from the release checkout. It writes production and makes no paid provider calls. Afterwards, check that the `world` service logs `loop_running` with `gathering_respawn`, `market_events` and `corruption`. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.

## 0.134.0

The world can hold back, and it can change for good.

- Exits and places can stay shut until the season, the world or the party is ready. The DM says so aloud, and tells anyone who was turned away once when the way opens. Resurrection and resumed sessions are never blocked. Greyvale's ruins still open with either the seal discovery or the veil fragment.
- A quest starts when its giver is present and its time has come, and the DM offers it only then. The three authored Greyvale prerequisites are now enforced. Quests already under way continue as before.
- Finishing a quest can open a place for everyone, set a shared world flag, offer the party a follow-up quest, or move someone to a new place for good. No shipped quest uses these yet. Content check refuses conflicting NPC destinations across the catalog, including retired quests that parties may still finish.
- Boss and scene kits run only in the places they own, and the warm prompt is built in its own module.
- Proof no longer refuses a source that needs more than five covering readers.

Release steps: Stop the old server and agent. From the new release checkout configured for production, run `bun run migrate`, then `bun run seed`. Both write production PostgreSQL and use no paid providers. Start the new server and agent after both succeed. Sessions pinned to an older release are refused rather than resumed, and so is a content rollback to one.

## 0.133.1

Eight test tasks that need a database now run when a story lands, not on every commit. A server database problem shows up at land instead of at commit.

Release steps: none.

## 0.133.0

Trade in each region now reacts to what happens there. Bandits, sickness, a good harvest, a rich seam in the mines, a pilgrimage, a festival or a cut trade route can start at dawn, last for days and then ease off.

While one is live, the goods it touches cost more or less. A price never goes below half or above three times the usual, and that limit now includes a traveling merchant's surcharge. When there is a glut, merchants pay less for the same goods. A shortage does not raise what they pay. If a price moves while a player is deciding, the merchant makes a new offer and no money changes hands.

The Dungeon Master is given the cause, so a merchant can say why a price moved and a town can sound like it is in trouble. That has not been heard with the real voice model yet.

Shops refill at a merchant's first visit after dawn. That was already how the game worked, and it is now the recorded decision.

For authors, an economic event row carries its regions, chances, durations, price effects and spoken lines, and items carry economic tags.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 122, writes the local database and makes no paid calls.
2. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production and the media bucket, makes no paid provider calls, applies migration 122 and seeds before starting the services. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.

## 0.132.1

Local acceptance runs reuse more proofs by selecting measured readers of shared agent code and named schema readers. The nightly run refreshes measurements from successful acceptance tasks, including on a night with test failures.

Release steps: After merge and before the next 00:30 nightly run, run `bash scripts/super-test-install.sh` from clean, updated `develop` on the scheduler Mac. Then run `cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"` there. Both commands are unpaid and independent of deploy. They update and verify the local scheduler copy.

## 0.132.0

The app no longer carries every sound and picture. Music, location pictures and most place sounds download the first time they are needed and stay on the phone. A new place can now arrive with its own sound and picture without an app update.

A place is never silent while its sound downloads. One of three stand-in loops in the app plays until the real one is ready. The game server tells each player's app what is near the party, so the sounds and pictures of the current region, and of a region one exit away, are usually on the phone before anyone walks in. Combat music is fetched at the start of every session. If it has not arrived when a fight starts, the fight's own sounds play at once and the music joins in later. Dice, interface and combat hit sounds stay in the app.

The phone keeps up to 64 MB of downloads and drops the least recently used ones first. It checks each file before playing it.

For authors, a sound or picture row says whether its file ships in the app or downloads. Deploying or applying a content release uploads the files that download, under names taken from their contents, before the release goes live. Publishing the same release again uploads nothing.

The simulator test that needs a microphone is now its own Proof task, `native-microphone`. The other simulator journeys run on any Mac set up for them.

This has run against a local S3-compatible store and the iOS simulator only. No production bucket exists yet.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 121, writes the local database and makes no paid calls. The local server then serves the downloads itself, so no bucket is needed.
2. Before the first production deploy, create the DigitalOcean Spaces bucket with public read of its objects. This is billed and needs the human's approval. Set `MEDIA_BASE_URL` in the production env file to the bucket's public address. Put `MEDIA_S3_BUCKET`, `MEDIA_S3_ENDPOINT`, `MEDIA_S3_REGION`, `MEDIA_S3_ACCESS_KEY_ID` and `MEDIA_S3_SECRET_ACCESS_KEY` in a separate private file, and export its path as `MEDIA_PUBLISH_ENV_FILE` in the operator shell.
3. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production and the bucket (about 39 MB), makes no paid provider calls, applies migration 121, uploads and verifies the files, and seeds before starting the services.
4. After the deploy, release the iOS build, because older builds cannot download sounds or pictures. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity.

## 0.131.9

Session-limit voice tests wait for the detector to process player speech before starting the goodbye. Timeout messages identify where the test stalled.

Release steps: none.

## 0.131.8

The deployment smoke accepts equivalent image configurations after cold Docker builds and prints the failing source line in its task output.

Release steps: none.

## 0.131.7

Native microphone probe failures now include per-second LiveKit receiver statistics alongside the captured audio path.

Release steps: none.

## 0.131.6

Test timeouts identify the stalled step and report how long earlier steps took. Inventory tests share one Python startup, and sign-in and takeover tests give setup its own time budget.

Release steps: none.

## 0.131.5

If the Dungeon Master's goodbye stalls when a session reaches its time or idle limit, the game drops the goodbye and saves your recap.

Release steps: none.

## 0.131.4

Async pytest timeouts now report pending task names and the coroutine frames where they were waiting before pytest reports the timeout.

Release steps: none.

## 0.131.3

Live game events reuse an index built during agent startup. This reduces time spent checking events on the voice session's event loop.

Release steps: none.

## 0.131.2

Scripted Expo runs skip the React Native DevTools download so stopping Metro cannot leave partial downloads on disk. The nightly super run removes clone artifacts and raw coverage folders older than seven days and keeps its run logs.

Release steps: Run `bash scripts/super-test-install.sh` from the updated checkout on the Mac Mini after merge, outside the 00:30 nightly run. This step is unpaid, makes no production writes, and is independent of deploy.

## 0.131.1

The opening prologue has been recorded again, so new players hear Aethos and Alindra said the way the rest of the game says them. The audio sample on the website is the same recording.

Release steps:

1. Run the standard `deploy-up.sh` from the release checkout, because the agent image contains the prologue and the website contains the sample. It writes production and makes no paid provider calls. This release adds no migration.

## 0.131.0

Names that were hard to say or hear have been replaced. Every name in the game was spoken by six voices and played to the speech recognizer. The ones it kept getting wrong are gone, and all 123 names in the game now pass.

- Gods: Zhael is Kismet and Aelora is Kindra. Kindra is now the Builder, and Veythar is the Sage.
- Peoples and cultures: Vaelti is Fennick, Drathian is Dravik, Keldaran is Brannock and Tideborn is Saltborn.
- Places: the Thornveld is the Thornwall, and the fallen city of Aelindra is Alindra. Thyra's Thornwall gift is now Bramble Wall.
- Creatures: Shadeling is Shade, Mawling is Gnasher, Veilrender is Riftbreaker, Wyrm is Drake, Treant is Barkwalker and Hollowmoth is Dustwing.
- The Beastcaller is the Beastmaster, Wyrmtooth is Drakefang, and generated townsfolk have plainer names.

Live voices and newly generated recordings use the pack’s pronunciations. The prologue recording and the website’s copy were made before the pronunciation list. The recognizer gets hints for the names it needs help with, including the peoples offered at character creation. Whispers in the catch-up feed show each god's real title; eight of the ten were wrong.

For authors, `prompt_world.json` lists every name with how it is said, whether the recognizer needs a hint, and its voice test score. It replaces `spoken_names`. `content check` refuses a name that is not listed or has not passed. `scripts/name_voice_check.py` prints what a test would cost and, with approval, runs it. The guide is under Choosing and Testing Names in `docs/world_data_simulation.md`.

Release steps:

1. Worlds from before this release cannot be carried over, because the ids of renamed places, items and people changed. The seed refuses such a database and names the missing rows. On a local stack, recreate the database, then run `bun run migrate && bun run seed` from the repository root. This deletes the local world, writes the local database and makes no paid calls.
2. A production database that holds an older release is refused in the same way, and rolling back to an older release is refused too. Nothing is deployed today. Start production on a new database, then run the standard `deploy-up.sh` from the release checkout. It writes production, makes no paid provider calls, applies migration 121 and seeds before starting the services.
3. After the deploy, release the iOS build, because the new names and their pictures are bundled in the app. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity.

## 0.130.0

Every place now has its own background sound by day and by night. The Accord forge and training hall are no longer silent, and towns, villages and the forest have night sounds. In the Ashmark, the Hollow drone plays at the front, the Lost Voices and the Architect's Works. The Still sounds like a perfect spring meadow.

The Hollow now breaks the mixing rules. Its drone stays level while the DM speaks, cuts to silence for a moment every twelve seconds, and wavers in pitch. The music of deep corruption wavers too. A texture left sounding in the last place no longer follows the player into the next one.

For authors, one content row describes each sound: its file, how it plays, how it mixes and the prompt and settings that can make it again. Location pictures have rows of their own. The app's sound and picture lists are generated from those rows, and `content check` refuses a place without a day or night sound, or a sound without a file.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 120, writes the local database and makes no paid calls.
2. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production, makes no paid provider calls, applies migration 120 and seeds before starting the services.
3. After the deploy, release the iOS build, because the new sounds are bundled in the app. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity. Older builds do not contain the five new loops or the Still's meadow.

## 0.129.2

Upgrade the local verification runner to Proof 0.42.0 and document how to retry a task after inspecting its prior failure. Configure Claude and Codex shells to skip optional Git index locks during read-only status checks.

Release steps: none.

## 0.129.1

The voice recognizer now gets pack-authored names for places and characters. If the DM chooses an unavailable travel destination, it gets the reachable names and IDs so it can retry the journey.

Release steps: Standard deployment seeds the target database before the agent restarts. For a local checkout, run `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.

## 0.129.0

A content release now goes live without a restart. New sessions start on the new content. A session already in progress keeps the release it started with until it ends, even if the player reconnects. The server and the activity worker switch over by themselves, and stay on the last good release if a new one fails to load.

Authors can retire items, spells, recipes, quests, NPCs and places. Players keep what they have: held items still work, known recipes still craft, and quests in progress can be finished for their full reward. Nobody new can get them. Someone standing in a retired place starts their next session in the successor place the author named, and the DM tells them why. The content check requires one live place tagged `starting_area`, so tag a new one before retiring the old.

A retired row can be deleted from the content files only once nobody holds it. `scripts/content_release.py plan` says who still does. The seed refuses an unmarked removal by name; it no longer keeps the row silently.

An operator can put the previous release back with `scripts/content_release.py rollback`. Players keep the items, gold and progress they gained in between. Anything the newer release added is retired, unless other content still needs it; the command lists what it kept and why. The next `deploy-up.sh` applies the checkout's own content again, so bring the checkout in line with the rollback first. The steps are in the [deployment runbook](../docs/ops/production-deployment-architecture.md#roll-back-a-content-release).

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This writes the local database and makes no paid calls. Every process now refuses to start until a release has been applied this way. If the seed names rows that are missing from the content files, the database still holds content from an old branch: recreate that stack's database, then migrate and seed again.
2. If 0.125.0 or 0.126.0 has yet to be deployed, follow their one-way release steps first, as described under 0.127.0. One backup covers them all.
3. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production, makes no paid provider calls, applies migrations 113 and 119, and seeds before starting the services. Older images have not been tested against the migrated database, so an engine rollback restores the backup.

## 0.128.0

People in Aethos now keep hours. If someone has stepped away, ask the DM where they went or when they will return. The market quiets after dark, and the DM describes the change in atmosphere and danger. Quest markers for moving people can lag until the next update. Quests started during play gain their marker on the next session snapshot.

For local stacks, run `bun run seed` from the repository root before restarting the agent. This refreshes the local database and location cache without paid calls. The old market row fails the stricter location schema.

Release steps:

1. After the standard agent deploy, promptly release the iOS build. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity. Old mobile builds reject quest updates carrying the new marker field. The new build rejects the market snapshot from an old agent because it still carries the retired condition field.

## 0.127.1

The nightly super run builds the shipped images and checks server, agent, migration, media and configuration behavior. It reports failures by smoke mode.

Release steps: none.

## 0.127.0

Depleted gathering nodes with a respawn schedule refill as world time passes.
The new `world` service runs the scheduler alongside the server, voice agent
and activity worker. Migration 118 is additive and the deployment uses the
existing environment variables.

Release steps:

1. In a local checkout, run `bun run migrate && bun run seed` before starting
   the updated local stack. This writes the local database and calls no paid
   providers.
2. If 0.125.0 or 0.126.0 has yet to be deployed, follow the one-way release
   steps for [0.125.0](../CHANGELOG.md#01250) and
   [0.126.0](../CHANGELOG.md#01260) before the production deploy, including
   their backup, mobile rollout and rollback instructions. Append `world` to
   each writer-stop command, including the rollback stop before restore.
   Keep `world` stopped when rolling back to images that predate it.
3. From the release checkout on the production host, run
   `DEPLOY_ENV_FILE=/absolute/private/production.env DEPLOY_HTTP_PORT=3001 COMPOSE_PROJECT_NAME=divineruin bash scripts/deploy-up.sh`.
   This is the deploy step. It migrates and seeds production before starting
   the services. The command requires no paid provider calls. Verify the
   scheduler startup receipts using the [world tick runbook](../docs/ops/world-tick.md).

## 0.126.1

Native microphone verification waits for the app’s microphone before sending the probe tone. The stimulus plays the marker once. Decoder diagnostics use the microphone audio received through LiveKit.

Release steps: none.

## 0.126.0

Editing a quest no longer disturbs players who are partway through it. Each player keeps their place, the stages they finished and the rewards they earned. When an edit puts a stage behind someone who has not played it, the author marks it `play` or `skip`: the DM takes the player there next, or leaves it out. In a party, everyone follows their own path, and each phone shows its own player's objective.

A content update now leaves the live world as play left it. NPC state, depleted gathering nodes, merchant shelves and purses all survive. Items removed from a shop's stock list still leave its shelves.

Each seed applies a content release with a version and a hash, and records who applied it and when. `scripts/content_release.py plan <file>` shows what a release would add, change or retire, which players it touches, and what the seed would refuse. It cannot write to the database. Each session summary records the content release and code version it ran on.

A production seed now refuses an edit that removes the stage a player is on, leaves an unplayed stage behind them with no mark, or removes a decision or option they chose, even on a completed quest. Production agents and workers refuse to start on a database with no recorded release.

Release steps:

1. Stop the agent and worker, back up the database, then run `deploy-up.sh`, with the commands below. It applies migrations 108 to 111 and seeds, which records the first release. If v0.125.0 has not been deployed yet, this is the same single deploy: its migration 112 runs with these, and one backup covers both.
2. Release the mobile build only after the agent is deployed. Release it promptly: older builds refuse the new quest update, so their quest panel and objective stay out of date until the player updates. The DM still speaks every quest change.
3. On a local stack, run `bun run migrate` and then `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.

On the deployment host, from the release checkout, export the existing `COMPOSE_PROJECT_NAME`, the absolute private `DEPLOY_ENV_FILE`, the matching `DATABASE_URL`, and a new absolute `CONTENT_RELEASE_BACKUP` path. `deploy-up.sh` sets `RELEASE_VERSION` and `CONTENT_APPLIED_BY` itself. These commands write to production and make no paid provider calls.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker
for service in agent server; do
  container_id=$(docker compose -f deploy/compose.yml ps -a -q "$service")
  image_id=$(docker inspect --format '{{.Image}}' "$container_id")
  docker image tag "$image_id" "${COMPOSE_PROJECT_NAME}-${service}:pre-content-releases"
done
umask 077
pg_dump --format=custom --file="$CONTENT_RELEASE_BACKUP" --dbname="$DATABASE_URL"
pg_restore --list "$CONTENT_RELEASE_BACKUP" > /dev/null
bash scripts/deploy-up.sh
```

Migration 108 stops the deploy and names the row if a player's active quest points at a stage that does not exist. Nothing is changed in that case.

Migrations 108 and 109 are a one-way boundary. An older agent cannot read the new quest progress or the renamed gods table. To roll back, follow the rollback commands under 0.125.0 in `CHANGELOG.md`, using `$CONTENT_RELEASE_BACKUP` for the backup and `pre-content-releases` for the image tag.

Spoken commands in voice acceptance tests wait for the player's turn. Interrupting a background reply no longer loses a command.

Release steps: none.

## 0.125.2

API requests now fail promptly during a Valkey outage. The health endpoint reports Valkey and PostgreSQL status, and session requests recover when Valkey returns.

Release steps: none.

## 0.125.1

Native voice checks save the microphone audio when a marker fails to decode and identify silent loopback recordings in the playback receipt.

Release steps: none.

## 0.125.0

An Aethos day now lasts 48 real hours, with dawn, morning, afternoon, dusk and night. The DM's narration, background sounds and the HUD follow that clock when you join, reconnect or arrive, and change during play when night falls. At night the scene can describe closed stalls while their keepers are still present; keeper schedules come with M11.3.

A new season begins at dawn every two real weeks, and Thyra's Seasonal Attunement follows it. At deploy, the live world moves from spring to the season the clock shows. Fate-held rolls keep the bonuses they captured.

The traveling market opens at 06:00 and closes at 20:00 Aethos time, a span of 28 real hours, and the DM speaks its hours in Aethos time. Existing consignments keep the same number of Aethos days until sale. The traveling cart gets one fresh stock roll, and fixed merchants may carry or reroll weekly stock once as the week index changes.

NPC schedules now accept overnight ranges and gaps, and impossible or overlapping hours are refused by the content check, the seed and agent startup. Production reseeds refuse a pack that would move the world epoch, dawn hour or day length. Period and season tuning can still deploy.

Release steps:

1. Follow the commands below in order: stop the agent and worker, back up, then deploy. `deploy-up.sh` applies migration 112 and reseeds the clock.
2. Release the mobile build only after the agent is deployed. The new build accepts only the five Aethos periods and refuses the previous agent's "evening". Older mobile builds log and ignore the new live period event.
3. On a local stack, run `bun run seed` from the repository root before restarting the agent. This writes the local database and makes no paid calls.

On the deployment host, from the release checkout, export the existing `COMPOSE_PROJECT_NAME`, the absolute private `DEPLOY_ENV_FILE`, the matching `DATABASE_URL`, and a new absolute `LONG_DAY_BACKUP` path. Use a fail-fast shell. These commands write to production and incur no paid provider calls. Keep the pre-release images and backup through verification.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker
for service in agent server; do
  container_id=$(docker compose -f deploy/compose.yml ps -a -q "$service")
  image_id=$(docker inspect --format '{{.Image}}' "$container_id")
  docker image tag "$image_id" "${COMPOSE_PROJECT_NAME}-${service}:pre-long-day"
done
umask 077
pg_dump --format=custom --file="$LONG_DAY_BACKUP" --dbname="$DATABASE_URL"
pg_restore --list "$LONG_DAY_BACKUP" > /dev/null
bash scripts/deploy-up.sh
```

Migration 112 is a one-way boundary for stored data. An older agent reads converted consignments as expired and returns the goods. For rollback, use the same deployment host and exports. Stop the new services, restore the pre-release backup, then start the saved images. Keep the migrate service stopped during rollback and skip `deploy-up.sh`. The schema reset and restore run in one transaction and restore the pre-112 migration ledger along with the data.

```sh
set -eu
docker compose -f deploy/compose.yml stop agent worker server
umask 077
pg_restore --file="$LONG_DAY_BACKUP.sql" "$LONG_DAY_BACKUP"
psql --dbname="$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
  -c 'DROP SCHEMA public CASCADE' -c 'CREATE SCHEMA public' -f "$LONG_DAY_BACKUP.sql"
for service in agent server; do
  docker image tag "${COMPOSE_PROJECT_NAME}-${service}:pre-long-day" "${COMPOSE_PROJECT_NAME}-${service}:latest"
done
docker compose -f deploy/compose.yml up -d --force-recreate --no-build --no-deps server agent worker
for service in server agent worker; do
  saved_service=$service
  if [ "$service" = worker ]; then saved_service=agent; fi
  container_id=$(docker compose -f deploy/compose.yml ps -q "$service")
  running_image=$(docker inspect --format '{{.Image}}' "$container_id")
  saved_image=$(docker image inspect --format '{{.Id}}' "${COMPOSE_PROJECT_NAME}-${saved_service}:pre-long-day")
  test "$running_image" = "$saved_image"
done
```

## 0.124.7

Every sample session-start payload in the tests and dev tools now derives from one shared wire sample. The temporary-HP, patron and native transport variants are small deltas over it, location included, and the browser tests and debug console compose their own overrides. A field added to session start is now edited in one place. The debug console's two session-start buttons work again: they send to the entered Player ID and refuse when it is empty. The Claude roles in the XP workflow now run on Opus 5.6.

Release steps: none.

## 0.124.6

Acoustic run markers use a priming tone so an attenuated microphone onset leaves the marker decodable.

Release steps: none.

## 0.124.5

Claude Code sessions in this repo now refuse a detached long run (shell `&`, `nohup`, `disown`) and require the tracked background flag for xp story, free and sprint commands, git push, and the super, free-acceptance and e2e scripts.

Release steps: none.

## 0.124.4

Worktree sweep cleans up orphaned Proof stacks in registered checkouts and preserves stacks whose Proof runs are still active.

Release steps: none.

## 0.124.3

Worktree sweeps remove proof stacks left by stale checkouts and report any Docker resources that survive cleanup. Proof stack stop attempts both containers and keeps its state file when removal fails so cleanup can be retried.

Release steps: none.

## 0.124.2

The native gestures test now opens Market Square for the signed-in player. Session-limit test timeouts now show the pending shutdown stage and the state of each closing speech handle.

Release steps: none.

## 0.124.1

Seeding now validates every catalog table the seeder writes. The seed gate takes its table list from the seeder's own table map instead of a hand-kept copy, and it passes the whole snapshot to the server's TypeScript parsers, which pick their own tables. A reader-required table such as `prompt_world` can no longer seed empty. Quest completion conditions must now carry the fields their type needs, for example a `location` for `location_reached`. The content checker and seed refuse a condition that lacks one, and mobile's generated session validator follows the same quest schema. The shared TypeScript package's unread creature, encounter and quest type trees are deleted, along with the two compile tests that restated the content schemas. Every content rule now has one owner, which closes the one-owner-per-rule milestone.

Release steps: none.

## 0.124.0

Each encounter family now reaches the game engine only through its own registration. Travel, Nythera's gateway, charm cleansing, resurrection, discovery, skill checks, scene narration, the cathedral save bonus and the patron strikes all ask the registered families. None of them imports Architect, Choir or Still code any more. A game pack that doesn't register the Still no longer loads any Still code, including its action rules. Play in the shipped pack is unchanged: refusals, narration facts and creature diagnostics stay the same. The land-time import check now refuses any engine import of a family module.

Release steps: none.

## 0.123.1

Creature, enemy-action and encounter rules now have one owner: the agent's Python admission. The shared TypeScript package's copies of those validators had no production caller, so they're deleted, along with its copies of the damage-type, action-kind, Still-kind, resistance-tag and encounter-role lists. Each rule those copies checked now has a Python test that refuses the same input with the owner's exact diagnostic. The remaining TypeScript types use plain strings where they used to restate a list. No content, wire or gameplay change.

Release steps: none.

## 0.123.0

Session entry and reconnection now send a declared character snapshot. The agent and mobile HUD validate session hydration against the same schema. Native test sessions now hydrate both character and inventory for the connected player.

Deploy the agent before releasing the mobile build with strict session-init validation.

Release steps: none.

Mobile now hydrates the character sheet, quests, map and portraits from the validated session payload. Wire replay checks the mobile stores against what Python publishes.

Release steps: none.

The session-start hydration is now covered by one schema, closing the last open game event. The agent sends a declared character snapshot instead of the raw stored player row. It refuses a snapshot that is missing a stored field, where it used to fill in 0/0 HP, "Adventurer" and stats of 10. Mobile reads the validated snapshot directly, with no fallback defaults. The player record's equipment shape now lives only in the player schema.

A player row missing a field the player schema requires (name, class, level, xp, location_id, hp, attributes, ac, proficiencies, saving_throw_proficiencies, equipment or gold) can no longer start a session. Current creation writes all of them. Rows from much older builds might not.

Release steps: before deploying the agent, run this query against production: `SELECT player_id FROM players WHERE data ? 'location_id' AND NOT (data ?& array['name','class','level','xp','hp','attributes','ac','proficiencies','saving_throw_proficiencies','equipment','gold'])`. It must return no rows. Repair any it returns. Then deploy the agent before the mobile build.

## 0.122.2

When Mortaen returns someone after combat, the DM learns who died, where they returned, and what the revival cost. This includes guests who return to their own anchor while the primary player stays at the combat site.

Release steps: none.

## 0.122.1

Pin Bun 1.5.0 and uv 0.14.0 for development, CI, and deployment images. Supply the stray-player combat test with the fixture-pack weapon catalog so it passes with an empty Valkey item cache.

Release steps: none.

## 0.122.0

Generate TypeScript wire payload types from the same schemas that validate game events and inventory responses.

Release steps: none.

The game agent and mobile HUD now use the same event contract. Invalid packets are rejected before publication or HUD updates. Discovery reveals stay on the agent’s background event bus.

Release steps: none.

Combat, dice, and magic HUD updates now use a shared packet contract. Easy encounters keep their authored difficulty, and the combat tracker preserves Wild Shape identity and health.

Release steps: none.

The HUD validates XP, level, favor, loot, currency, quest, and specialization updates against the same packet contract as the game master. Malformed updates leave the HUD and character state intact.

Release steps: none.

Validate sound, location, world and onboarding updates against the same game event contract on the server and mobile client.

Release steps: none.

Use one Valkey schema for session room keys and validate session outcome records wherever the server or agent reads or writes them.

Release steps: none.

Every game event the agent sends to the mobile HUD now follows one schema, except the session-start hydration, which stays open until next sprint. The agent checks each event before it reaches the bus or the room, and mobile checks it on arrival with validators and TypeScript types generated from the same files. A malformed event is refused with a logged diagnostic and leaves the HUD unchanged, where mobile used to fill in defaults. This includes a malformed end-of-session summary, which no longer moves the session to ended. The session room and outcome keys in Valkey now come from one schema that the agent and the server both read. Material rarities must come from the item rarity list, so seeding refuses an unknown one.

During the deploy window, a mobile build from this release that talks to an agent from an earlier release refuses packets the earlier agent shaped loosely. So deploy the agent before shipping the mobile build. The Valkey key names are unchanged, so live sessions and stored outcomes carry across the deploy.

Release steps: none.

## 0.121.5

The DM agent and mobile character sheet now use the same patron snapshot contract for session setup and live updates.

Release steps: none.

HP updates now carry current, maximum, and temporary HP together. Mobile applies the full update after validating it.

Release steps: none.

Inventory refresh, session hydration and activity responses validate the same inventory snapshot. Invalid room updates leave the last valid inventory visible.

Release steps: none.

Session summaries use the same format whether the recap arrives in the room or is recovered after disconnecting. If the generated recap is incomplete, the summary uses recent session events and keeps the earned XP, finds, and quest progress.

Release steps: none.

Creation taps, specialization taps and leave requests use the same wire contract on mobile and in the agent. The agent logs malformed hints and drops them before they consume a valid tap or start a departure.

Release steps: none.

<!--
Player hint literal census

Protocol values
- schema/wire/player_hints.schema.json: creation_card_tap (creationTap.type), specialization_choice_tap (specializationTap.type), leave_requested (leaveRequest.type), player_hints (topic).
- packages/shared/src/wire/generated/player_hints.js: all four values are generated from those definitions.
- apps/agent/tests/test_card_tap_handler.py: creation_card_tap in wrong topic, outside creation, unknown card, rapid tap, after cooldown and the specialization listener's valid alternate branch. specialization_choice_tap in SPEC_TAP and the malformed semantic ID case.
- apps/agent/tests/test_guest_social.py: specialization_choice_tap in the guest fork resolution.
- apps/agent/tests/acceptance/test_leave_summary.py: leave_requested in the shared real-room sender and the authorized extra-field case. player_hints in those two publish calls and the handoff collector.
- e2e/specs/session-summary.e2e.ts: leave_requested and player_hints in the browser's explicit leave packet.
- apps/mobile/src/__tests__/specialization-choice.test.ts and apps/mobile/src/__tests__/use-creation-hints.test.ts: no retained literals. The real producers replace the positive and copied expectations.
- apps/server/src/debug-page.ts and packages/shared/fixtures/event_wire.json: none of the four values.

Other raw player_hints hits identify files or modules
- apps/agent/card_tap_handler.py and apps/agent/event_types.py: schema filename in the parser and the three schema const reads.
- apps/agent/tests/test_event_payload_owners.py and apps/agent/tests/acceptance/test_leave_summary.py: schema filename in the declaration check and warning expectation.
- apps/mobile/src/audio/event-types.ts, apps/mobile/src/audio/player-hints.ts and apps/mobile/src/__tests__/wire-player-hints.integration.test.ts: schema imports, validator imports, diagnostic filename and the integration's Python bridge path.
- packages/shared/package.json and scripts/proof-bun-tasks.json: validator export, generated file paths and the Python bridge path.
- schema/wire/player_hints.schema.json and docs/milestones/16_one_owner_per_rule.md: schema ID and milestone link.
-->

Five data-channel payloads now follow one schema file each under schema/wire/: the patron snapshot, HP updates, inventory snapshots, session summaries and player hints. The agent checks each payload before it sends it, and mobile checks it on arrival with a validator generated from the same file. A malformed packet is refused with a logged diagnostic instead of rendering blank or default values. Inventory views no longer list a stored stack whose quantity is zero.

During the deploy, a recap stored before this release that fails the new summary schema returns an error instead of a partial recap. That exposure lasts at most until the two-hour session outcome key expires.

Release steps: Run `bun run scripts/migrate.ts` in the production deployment environment against the managed PostgreSQL database before the new server and agent take traffic. This applies migration 106, which replaces the `inventory_snapshot` function so it leaves out zero-quantity stacks. It writes the production schema and makes no paid provider calls.

## 0.121.4

Native microphone verification now records the BlackHole input during playback and reports its peak and loud-frame count to help diagnose failed marker delivery.

Release steps: none.

## 0.121.3

Dependency changes that leave the upgrade report stale now fail Proof checks before landing.

Release steps: none.

## 0.121.2

Proof 0.39.10 reports host load and CPU count when a task fails or remains incomplete to help diagnose timeouts. This update also improves diagnostics for Python import shadowing and missing relative modules.

Release steps: none.

## 0.121.1

The agent and app now use the same vocabulary for Resonance, Hollow Echo and music events. Character creation can publish every music state the app supports, including exploration and silence.

Release steps: none.

The combat HUD displays Temporary Hollowed with its own label and icon. Content validation uses the same condition names as the game and HUD.

Release steps: none.

Spell training uses the same source eligibility in the activity list and when a player starts a study cycle.

Release steps:

- Deploy the Python projection writer first. On the deployment host, from this release checkout with its production environment and managed PostgreSQL `DATABASE_URL`, run `SEED_PRODUCTION=1 bun run seed`. The command uses no paid providers and writes production catalog data and player projections. Activate the REST revision after the reseed succeeds.
- For a combined deployment, use a maintenance window. Pause player traffic and the old writer processes before the release's seed step, then restore traffic after the updated services are active.

Removed unused TypeScript terrain and settlement lists. Python owns terrain and settlement policy, and inventory stock still follows the shared schema.

Release steps: none.

NPC defaults and mentor standing requirements use the same disposition ladder as gameplay. Content validation reports unknown standings at the offending field.

Release steps: none.

The agent, the app, the REST server and content validation now share one list for each of these: Resonance states, Hollow Echo bands, music states, condition names and NPC dispositions. Character creation can play every music state the app supports. The combat HUD shows Temporary Hollowed with its own label and icon. Content naming an unknown condition or disposition is refused at the offending field. Spell training lists and admits the same spell sources by voice and through REST, because Python now stamps each player's admitted sources.

Release steps: run these in order on the deployment host, before the new server, agent and worker take traffic. This release has no migrations. None of these steps is paid, and the reseed writes production.

1. Stop the REST server, the agent workers and the async worker.
2. With the new Python code installed and the production database and Valkey environment loaded, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This stamps every existing player's admitted spell sources.
3. Restart the readers once the reseed succeeds.

The story notes list the same steps for each change. This order covers all of them.

## 0.121.0

Voice crafting, experimentation, and the crafting menu use the same inventory allocation rules. Crafts leave stolen materials untouched and use eligible tainted materials first.

Release steps: Run `bun run scripts/migrate.ts` in the production deployment environment against the managed PostgreSQL database before the new server and agent take traffic. This applies migration 104, writes the production schema, and makes no paid provider calls.

The inventory HUD and the Dungeon Master's inventory query now read from the same PostgreSQL snapshot. This keeps stack order, taint and stolen provenance consistent during play.

Release steps: Run `bun run scripts/migrate.ts` in the production deployment environment against the managed PostgreSQL database before the new server and agent take traffic. This applies migration 105, writes the production schema, and makes no paid provider calls.

Python stamps each classed player's assigned companion. Voice, the worker, and REST use that stored identity.
Reassigning existing players after a companion catalog change requires a migration.

Release steps: on the deployment host, stop the REST server and async worker. With the new Python code and the production database and Valkey environment, run `SEED_PRODUCTION=1 bun run seed`. Restart the readers after the reseed succeeds.

Spell training choices now use the same unlock rules as the Dungeon Master. Newly unlocked spells appear when a character levels up.

Release steps:

- From the repository root, after installing the new Python code, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This unpaid command writes production data and refreshes existing player spell tiers. Complete it before the new REST readers serve traffic and before starting agent workers. Restart any workers that started before the reseed.

REST and voice now share one owner for four rules that used to be written twice: which materials a craft uses up, the inventory a player sees, the companion a player is assigned, and which spell tiers a player can train. A player gets the same answer whether they speak to the Dungeon Master or use the app. `GET /api/content/archetypes` no longer includes `spell_tier_min_levels`, which no client read.

Release steps: run these in order on the deployment host, before the new server, agent and worker take traffic. None of them is paid, and all of them write production.

1. From the repository root, run `bun run scripts/migrate.ts` against the managed PostgreSQL database. This applies migrations 104 and 105.
2. Stop the REST server, the agent workers and the async worker.
3. With the new Python code installed and the production database and Valkey environment loaded, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This stamps every existing player's assigned companion and unlocked spell tiers.
4. Restart the readers once the reseed succeeds.

The story notes list the same steps for each change. This order covers all of them.

## 0.120.2

Check for Python agent import cycles at land, before they can reach the overnight suite.

Release steps: none.

## 0.120.1

Fixed an import-order crash when the native Choir encounter probe starts.

Release steps: none.

## 0.120.0

The creature engine no longer knows the Architect, the Choir or the Still by name. Each family's registration module (`architect_registration.py`, `choir_registration.py`, `still_registration.py`) now publishes that family's creature rules. These cover condition immunities, which executed actions are exempt from deferred-effect guidance, reaction kinds, Entomb's duration exemption and the Architect's legendary bindings. The translator, the effect guidance and creature admission read those rules from the registry. Both packs' `encounter_families.json` now point at the registration modules. Seed, content check and startup refuse a pack whose family exempts an action its creature does not author, and the refusal names the family, the creature and the action. The encounter import guard now scans `creature_*.py`. No fight plays differently: whole-catalog translations are byte-identical on both packs.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: reseed both packs. The `encounter_families` rows now name the `*_registration` modules, and a stack seeded before this release still names `*_scene` modules, which no longer register families, so the agent refuses to start. No migration. Not paid; there is no production database yet.

## 0.119.2

Proof now keys every shared agent Python source an acceptance task reaches when its test file, scenario file, or private helper changes after coverage measurement. Shared-helper edits rely on the weekly coverage refresh.

Release steps: none.

## 0.119.1

Split relationship, crafting, and quest reads into their own modules so the weekly acceptance coverage refresh fits the existing representative limit.

Release steps: none.

## 0.119.0

The combat engine no longer imports any mentor-variant, Lost Scout, first-episode or Draethar module. Ability variants, the Lost Scout and first-episode scenes, and Draethar's Inner Fire reach the core through registered roles. The scene encounter registry is new, and its rows live in each pack's `scene_encounters.json`. A fixture-pack process loads no Lost Scout or first-episode module. Fights, discoveries, settlements, god whispers and Inner Fire play and report as before, with two exceptions.

Inner Fire is now once per fight across a same-scene reentry. Before, re-entering a dormant scene encounter reset it, so a player could burn it twice in what was the same fight. In a pack that does not register Inner Fire, activating it now refuses before anything is written. Before, it wrote a combat record that the pack could not load.

The engine Measure reads distance 22 (imports 1), down from 33 (imports 12). Proof is v0.39.7.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `102_scene_encounters.sql` (creates the `scene_encounters` table) and `103_inner_fire_continuation.sql` (moves saved Inner Fire cursors and use lists, in live combats, round checkpoints and scene snapshots, into ability-owned combat state). Then reseed both packs for the new `scene_encounters` rows and the `draethar_inner_fire` `ability_modules` row. An unmigrated saved combat fails to load and names migration 103. A stack that applied an earlier draft of 103 needs the local reset/migrate/seed flow. Not paid; there is no production database yet.

## 0.118.1

Failed nightly super runs open or update a rolling GitHub issue with the tested commit, failure diagnostics and the local log path. The lead closes the issue after identifying the cause.

Release steps: After merge and before the next nightly run, run `bash scripts/super-test-install.sh` from clean, merged `develop` on the scheduled-super Mac. This unpaid step updates the local launch agent and scripts. It writes no production game data.

## 0.118.0

Four gods' gifts now reach play through the shipped pack's ability registrations
instead of engine code that names them: Zhael's Fate's Thread, Lucky, Foretold
Words and Unravel Fate; Thyra's Seasonal Attunement and Thornwall; Veythar's
Wellspring Echo; and Aelora's Hearthfire. Each behaves as before, with one fix:
a Veythar devotee who casts a prepared reaction with the Wellspring Echo armed
now spends the Echo. Before, the reaction kept it, so it saved Focus and doubled
Resonance on every reaction. A pack whose module claims an ability without the
role it needs now fails at startup and names the module and the id, instead of
failing mid-turn.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `099_roll_facts.sql` (moves a held attack's Seasons fact under `roll_facts`), `100_structure_contact.sql` (renames saved Thornwall contact markers in live combats and scene snapshots) and `101_ability_combat_records.sql` (moves saved Hearthfire zones into ability-owned combat state), then reseed both packs for the new and renamed `ability_modules` rows (`season` is now `thyra_seasons`). An unmigrated saved combat fails to load and names the old key. Not paid; there is no production database yet.

## 0.117.3

Deterministic multiplayer voice acceptance now uses the test speech recognizer's end-of-speech events to commit each turn and counts only completed gameplay tool receipts. The multiplayer harness exercises production Silero and turn detection in the opt-in paid live-voice tests with real speech recognition.

Release steps: none.

## 0.117.2

Run the mobile browser test server with Metro watching disabled so generated files cannot interrupt page rendering.

Release steps: none.

## 0.117.1

The mobile combat tracker and persistent health bar show the druid’s beast form and its health during Wild Shape.

Release steps: none.

## 0.117.0

Game packs now register their ability modules, and Wild Shape is the first. Both
Wild Shape activations (the druid ability and the primal spell) reach combat
through that registration. A shaped druid's form now lives in the ability's own
participant state. Selection, resource costs, damage, dismissal and combat end
behave as before. A pack that names an unknown ability module, or two modules
claiming one id, fails at startup and names it. Story land now refuses a new
import of a `test_*` module from the other game pack.

Release steps:
- Local stacks, after the merge and before starting the agent or worker: run `bun run migrate` to apply `097_ability_participant_state.sql` (rewrites saved Wild Shape forms in live combats, round checkpoints and Architect, Still and Choir scene flags) and `098_ability_modules.sql`, then reseed both packs. An unmigrated saved form fails to load and names the old `wild_shape` key. Without the `ability_modules` row, startup preflight refuses. Not paid; there is no production database yet.

## 0.116.2

The engine-separation measure now also reads the creature loader (`creature_*.py`), so per-family rules kept in generic loading code count against the goal. Its reading moves from 41 to 63.

Release steps: none.

## 0.116.1

Recap tests now use the saved character shape created in production and report background session errors.

Release steps: none.

## 0.116.0

The combat engine no longer imports any Architect module. Entomb chambers, Reshape and the legendary terrain actions, the Cathedral's bonus and its end, Legendary Resistance's grant, the tidewalker's crossing of the Architect's domain and the construct summon all reach the core through the encounter registry. Fights play and report as before.

The Architect, Choir and Still rules follow the owning creature row in the selected pack. No engine code names their creature ids. Each registered family requires exactly one owner, and content check, seeding and startup refuse a pack with none or two, naming the family and the rows. Scene entry follows the encounter template's creature reference, so a template id is authored independently of its owner. The fixture pack registers only the Architect and Choir, the two families it authors. Python alone validates legendary blocks: the unused TypeScript copy is gone.

The engine Measure also counts family values spelled as constant string expressions (`+`, constant f-strings, `"".join`), and the encounter import guard also scans `reaction_windows.py`.

Release steps: none.

## 0.115.0

The Architect, Choir and Still now keep their own fight state, combatant marks, action kinds and combat facts. The combat engine no longer names any of them. Fights, saves, reloads, round checkpoints and dormant scenes behave as before. A saved fight in the old shape now refuses to load and names the old key. The engine-separation milestone fell from 125 to 70. The 11 family values left in the core are all Architect geometry (reshape, shift wall and the domain terrain), and a later sprint takes them.

Release steps:
- Local stacks: before starting the agent, run migrations `scripts/migrations/095_encounter_state_records.sql` and `scripts/migrations/096_encounter_participant_marks.sql`. Together they rewrite saved fights, round checkpoints and dormant Architect and Still scene receipts. Then reseed both packs. Not paid. No production database exists yet.

## 0.114.1

The engine-separation milestone now counts every place the combat core names an encounter family: imports, family-only action kinds and owner ids, and fields or keys led by a family name. Before, it counted imports only. It reads 125 on the tree that the import-only count put at 61.

Release steps: none.

## 0.114.0

The combat engine no longer names the Architect, Choir and Still encounters. Each encounter registers its hooks with the engine from its game pack: start, end and reload, declarations and special actions, turn and round effects, and damage, defeat and targeting. Fights play out as before. A creature that names an unknown encounter family, or whose family disagrees with its owner, now stops the agent at startup with a message naming both. A land-tier guard refuses new content imports in the combat core outside a shrinking allowlist. The core's content imports fell from 134 to 61.

Release steps:
- Local stacks: run migration `scripts/migrations/094_encounter_families.sql` and reseed both packs before starting the agent, after deploy of the merge. Not paid; there is no production database yet.

## 0.113.0

When a player asks to start a second training cycle, the DM now goes to the engine, which refuses and names the cycle already running. It no longer refuses in its own words or offers a switch the rules forbid. Each player's training status, a guest's included, reaches the DM in the background context.

Crafting narrates with the recipe's own artisan, including work already queued, and training uses the mentor saved when the cycle began. Companion errand narration uses the frames authored for each companion; Kite reports through sounds and movement.

Gear without a catalog id is refused at every reader and names the item. The starter name-to-id alias is gone.

Engine tests run on the fixture pack, the six paid tests included, and the pending shipped-pack marker is deleted.

Release steps: none.

## 0.112.0

Engine unit tests now run on the small fixture pack unless they test Divine Ruin's own content. Named gods' gifts, authored catalogs and the shipped world's settlements stay on the shipped pack. The census of engine tests still bound to the shipped pack fell from 295 files to 7. All 7 are paid tests, which move in the next sprint's single approved paid run.

No player-facing behavior changes.

Release steps: none.

## 0.111.0

The catch-up feed now draws its idle lines from the game pack. Each companion's chatter and the quiet background lines are pack content, so any pack's companions have their own chatter.

Combat engine tests now run on the small fixture pack unless they test authored Divine Ruin fights. Boss fights, Hollow troop encounters, the choir and the god-gift fights stay on the shipped pack. The census of engine tests still bound to the shipped pack fell from 571 to 295 files.

The standard deployment reseeds the pack through its migrate service before it starts the server, agent and worker, which writes the new chatter fields.

Release steps: none.

## 0.110.3

Patron action tests remove their seeded players after each case, even when a test fails.

Release steps: none.

## 0.110.2

Choir rollback checks wait for an ordered delivery marker and report the type of any leaked gameplay event. The native probe keeps the newest observation when snapshots arrive out of order, so it neither repeats an event nor hides a drain marker.

Release steps: none.

## 0.110.1

Compile agent dependencies during checkout setup to keep worker startup within the existing test deadlines.
Run the native inventory capture against the shipped game pack so Maestro can verify Thornwatch provenance.

Release steps: none.

## 0.110.0

No change to play. Character creation reads its archetype and culture roster from the game's content instead of a list in code. Which archetypes can raise a Veil Ward, and at what level and cost, now comes from each archetype's content row. An archetype without a Ward source now hears "The <archetype> archetype cannot raise a Veil Ward at will." The engine's tests now run on a small fixture game pack instead of Divine Ruin's world: every TypeScript test and most Python families moved over. The remaining Divine Ruin-bound tests are marked and counted by `python3 scripts/shipped_pack_census.py`.

Release steps: all steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None calls a paid provider.

1. Before deploy: run `bun run scripts/migrate.ts`. Migration 080 adds the `creation_offer` table. This writes production.
2. Before deploy: run `SEED_PRODUCTION=1 bun run seed` so `creation_offer` and the archetype `veil_ward` rows are seeded. This writes production.
3. Start the updated server and agent after steps 1 and 2 succeed.

## 0.109.0

Voice and REST now use the same workspace access rules for crafting, including timed rentals and Portable Labs.

Release steps:
- Before deploying the agent or server, run `bun run migrate` from the release checkout with `DATABASE_URL` set to the production database. This writes the production schema and calls no paid providers.

Craft Blessing uses the same favor tier and whole-second duration bounds whether you start crafting by voice or through the app.

Release steps:

Run from the release checkout on the production host, using the private production environment file. Stop the current readers, then apply migrations and run the full production reseed. The reseed writes the projected tier for existing pledged characters. Start the new readers only after the migration and reseed succeed. These commands change production and make no paid provider calls.

```sh
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml stop server agent worker
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml up --build --exit-code-from migrate migrate
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml up -d --build server agent worker
```

Training starts from the same PostgreSQL clock and authored duration bounds in the app and by voice, including mentor variants. Apply migration 092 before starting the new server and agent.

Release steps: apply migration 092 before starting the new server and agent; the sprint note gives the full order.

The server and Dungeon Master use one stored activity contract for crafts, errands, purification, and companion idle clips. Invalid activity records report the row and field that need attention.

Release steps: none.

The REST server and Dungeon Master validate training starts, midpoint decisions, narration retries, and completed cycles against one stored-row contract. Invalid records report the row and field.

Release steps: For local databases with older training records, delete each rejected row from `training_activities` by the ID in the error before retrying the reader. Deletion discards that cycle.

Crafting and training now follow one rule each, whether the player asks by voice or through the app. One Postgres function decides which workspaces a craft can use, including timed rentals and Portable Labs. A Craft Blessing reads the favor tier the game stores and shortens a craft by the same whole seconds on both surfaces; the app can no longer send its own blessing. One Postgres function starts every training cycle, mentor variants included, from the database clock. Every async activity row (crafts, errands, purification, companion idle clips) and every training row is checked against one schema when it is written and when it is read, so a renamed or missing field fails loudly with the row and field instead of reaching the other side silently. A character's favor tier now comes back with the character.

Release steps: this list gives the whole order; the five card notes each list part of it. All steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None of them calls a paid provider.

1. Before deploy: stop the activity writers and readers with `docker compose -f deploy/compose.yml stop server agent worker`.
2. Run `bun run scripts/migrate.ts`. Migration 090 adds `accessible_workspaces`, 091 adds `blessed_craft_bounds`, 092 adds `start_training_cycle`. Migration 093 fills missing slots on existing crafts, companion errands and training cycles at every status. This writes production.
3. Run `SEED_PRODUCTION=1 bun run seed`. The full reseed stamps the stored favor tier on existing pledged characters. This writes production.
4. Start the updated server, agent and worker only after steps 2 and 3 succeed.

## 0.108.0

Voice and REST now share the same activity slots. Training respects a slot borrowed by an Artificer’s Portable Lab, and simultaneous companion dispatches can start only one errand.

Release steps: From the deployed repository root, quiesce the existing activity writers with `docker compose -f deploy/compose.yml stop server agent` using the configured deployment environment. Run `bun run scripts/migrate.ts` against the configured production Postgres before starting the updated server and agent. Migration 078 writes the slot claim function and stamps in-flight activities. These commands call no paid providers.

The home screen reads the same maximum HP that the game calculates, including patron bonuses and permanent death penalties.

Release steps: none.

Companion errands now give the same refusal reason through voice and REST. Both surfaces use the seeded errand restrictions and the destination's static danger level.

Release steps: From the deployed repository root, run `bun run migrate` followed by `bun run seed` against the configured production database before starting the updated server and agent. Restart both processes so startup validates the new catalog and loads the reseeded templates. These commands call no paid providers.

Craft waits now come from each recipe's authored bounds. Existing recipes keep their current wait times.

Release steps:

- Quiesce the server and agent readers. From the newly deployed checkout, with production `DATABASE_URL` and `REDIS_URL`, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py` before starting the new readers. This unpaid command writes production content and invalidates its caches.
- Start the server and agent readers after the seed completes.

Starting an activity now follows one rule everywhere. Training, crafting and companion errands each claim their slot through one Postgres function, whether the player asks by voice or through the app. Voice training used to skip the slot check, and voice errands counted without a lock, so two requests at once could both start. Both are fixed. Voice refusals still tell the DM what to say: the player waits for the current activity to finish, and the DM offers to check on it. An Artificer with a Portable Lab can still borrow the training slot for a second craft. Errands are refused for the same reason on both surfaces, by one content-driven gate. A craft takes exactly the time its recipe row lists, and every shipped recipe keeps its current time. The home screen shows the same max HP the game uses, Kaelen's Warrior's Endurance included, because Python now stores it.

Release steps: this list gives the whole order; the four card notes each list part of it. All steps run from the deployed release checkout against production with its `DATABASE_URL` and `REDIS_URL`. None of them calls a paid provider.

1. Before deploy: stop the activity writers and readers with `docker compose -f deploy/compose.yml stop server agent`.
2. Run `bun run scripts/migrate.ts`. Migration 078 adds the slot functions and stamps slots on in-flight activities; 079 adds the errand gate. This writes production.
3. Run `SEED_PRODUCTION=1 bun run seed`. It loads recipe durations and errand templates, refreshes stored max HP, and invalidates cached content. This writes production.
4. Start the updated server and agent.

## 0.107.0

The game pack now carries every character's voice and the world's prompt text. Each voice row in `voice_registry.json` names its Inworld voice, speaking-rate offset and prompt order. That includes the roles and gods that used to fall back silently to the narrator. The fifty `INWORLD_VOICE_*` environment variables are gone. World news now speaks in the narrator's real voice instead of sending the literal `narrator_default` to TTS. The world's own strings in the Dungeon Master prompt are `prompt_world` content rows: the setting, place names, and the Greyvale decision knowledge, which now lives on the quest's option rows. The engine has no copies of the corpus left in its code: starting kits, culture affinities and the other rosters are read from the pack. A small fictional fixture pack (`games/fixture`) passes content check, and both languages' tests can select it with one helper. No test pins a count or a full list of shipped content anymore, so adding a spell, creature or place no longer breaks unrelated tests.

Release steps: Run `SEED_PRODUCTION=1 bun run seed` from the release checkout with production database and cache settings, after migrations and before rolling out the release. This writes production catalog data (voice rows and `prompt_world` rows) and invalidates cached content. It makes no paid calls. The `INWORLD_VOICE_*` variables can then be removed from the deployment environment.

## 0.106.0

Python owns weapon kinds and proficiency tokens across the game’s catalogs.

Release steps: none.

The unused repair quote endpoint was removed. Players still repair gear by speaking to the blacksmith, who calculates and charges the repair price.

Release steps: none.

Removed the redundant TypeScript creature-tier rules so the Python agent owns the player-level bands.

Release steps: none.

Selling a crafted item through the app or by voice pays the quote set when the craft finished, even if prices have since changed.

Release steps: none.

Python is now the only owner of five rules the server also computed: crafted sale pricing, whole-silver rounding, repair quotes, creature tiers and weapon vocabulary. A crafted sale pays the same stored quote by voice or through the app. The unused repair quote endpoint is gone.

Release steps: none.

## 0.105.1

Move Marshal orders into their own module so the nightly coverage map refresh can select representatives within its per-module cap.

Release steps: none.

## 0.105.0

The game's content is now a game pack. Content rows and the audio manifest live in `games/divineruin/content/`, found through one configured path (`GAME_PACK_DIR`, defaulting to that pack), and the JSON Schemas live in a top-level `schema/` folder. Every content kind in the pack now has exactly one schema: archetypes and abilities, companions, spells and gods, items, recipes, pricing, training and errands, creatures, loot tables and both sound catalogs. The Python seeder, the Dungeon Master, the worker and the TypeScript server each validate a row against that one schema where they read it, so a malformed row is refused with its file, row and field instead of failing later in play. The hand-written TypeScript copies of these checks (including the creature validator) are deleted.

Release steps: none.

## 0.104.0

The world now has one content contract. A single command, `content check`, names every broken cross-reference in the content tree: missing locations, NPCs, items, creatures, scenes, voices, ambience and sound files. It runs at every commit, in the release build, and before every seed. Each world kind (regions, locations, NPCs, quests, scenes, encounters, gathering nodes and more) has one JSON Schema that the Python seeder and the TypeScript loaders both validate against. Regions, gathering difficulties, location corruption, starting locations, NPC effect aliases and map positions are content rows rather than code. The game server, the Dungeon Master and the background worker read their content from the database, and no runtime image ships content rows. The agent image now builds for the host's architecture.

Release steps: none.

## 0.103.7

The agent and worker images build for the Docker host, including Apple Silicon.

Release steps: none.

## 0.103.6

Native verification shuts down its owned iOS simulator after completion, including when backend preflight fails or a scheduled run is canceled.

Release steps: none.

## 0.103.5

Coverage refresh nights launch the scheduled super suite from Bash, preserving
the same Simulator microphone permission behavior as other nights. Coverage
receipts are reduced after the suite passes.

Release steps: After merge and before the next 00:30 run, the lead runs
`bash scripts/super-test-install.sh` on the scheduler Mac from clean, updated
`develop`, then verifies the installed runner with
`cmp scripts/super-test.sh "$HOME/.xp/super/super-test.sh"`. This updates local
launchd and runner files, is unpaid, and is independent of application deploy.

## 0.103.4

Plan only: Phase 17 (`docs/milestones/17_live_world.md`) sets out how content reaches a running world as a release, how an operator sees and steers the world, and how an author tests content. `.xp/milestones.md` now gives the order of work. Season 1 is one shared world, 8 weeks, levels 1–5. No player-facing change.

Release steps: none.

## 0.103.3

Local Docker cleanup discovers resources through the current Divine Ruin clone's
ownership label. Per-run test databases carry that label, and worktree cleanup
checks every member of a discovered Compose project before removing a stale stack.

Release steps: none.

## 0.103.2

Worktree sweeps skip Docker resources that disappear during enumeration and continue cleaning up stale checkouts. Present resources with unreadable ownership still halt the sweep before deletion.

Release steps: none.

## 0.103.1

Story and free-patch lands now clean up Docker resources left by removed checkouts in the same clone.

Release steps: none.

## 0.103.0

The spell family's tests now script dice through the shared `rolls` fixture instead of patching each module that rolls. Every row kept its assertions. Call-count and notation checks became finite queues and receipt evidence, so a premature or extra draw fails the row. Eight of nine `D20Roll` overrides are gone; the Harmonic Shield override is kept on purpose. The commit ratchet's dice-patch ceiling drops from 1,098 to 1,023.

Release steps: none.

## 0.102.0

When a player goes quiet, the game steps in gently, using the quest they're on. After about 18 seconds the DM redescribes the scene with a hint in it. Then the companion suggests something. Then the DM offers clear options. Last, the DM offers to read the quest journal, nearest and main-quest objectives first. Each step fires once per silence, and any word from the player starts over. Without a companion, the companion step is skipped and the DM steps in sooner. Every stage of all four quests now carries three spoken hints, from a nudge to a direct pointer.

A player can now turn the companion away at the first meeting. "Not right now" means the companion heads north on their own business, and the player will keep crossing paths with them in Millhaven and at the Greyvale ruins. "Leave me alone" means they're gone, until the player asks after them at the Accord guild hall, where someone has been asking about the player too. Either way, the player can invite them back, and a companion the player sought out remembers that it was the player's choice. A player who refused gets no companion errands, chatter or "show your companion" choices, in the voice session and in the app alike.

Release steps:
- After deploy and before the agent starts, reseed content (`SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, from the deployed release checkout) against the production database. It writes production and isn't paid. The reseed loads the quest-stage hints and the guild-hall line about the refused companion. No migration.

## 0.101.2

Inventory and item acquisition cards now show the authored art for 21 items. The Veil Fragment card displays without an image until its art is generated.

Release steps: Run `SEED_PRODUCTION=1 bun run seed` from the release checkout with production database and cache settings before rolling out the release. This writes production catalog data and invalidates cached content. It makes no paid calls.

## 0.101.1

Guard reviews now prove worded claims against ordinary edit sequences and record the failure in the guard's committed tier.

Release steps: none.

## 0.101.0

The Architect encounter's tests now script dice through the shared `rolls` fixture instead of patching each module that rolls. Every row kept its assertions. A scripted face a test never consumes now fails that test. The commit ratchet's dice-patch ceiling drops from 1,202 to 1,098. The patches that remain watch real save and attack inputs, inject rollback faults, or cover `combat_maneuver`'s direct `random` use.

The Testable design milestone now measures structural coupling (mocks, literal patches of our own modules and private imports) instead of the retired 2x test-line ratio.

Release steps: none.

## 0.100.0

`dice.roll` draws from one roll source, so tests script rolls instead of patching each module that rolls. Production still rolls with SystemRandom, and an explicit `rng=` still takes precedence. ADR 0009 records the design and lists the 35 modules that use `random` directly as cutover candidates.

Zhael's tests script their rolls through the shared `rolls` fixture, with no `dice.roll` patches left and 144 fewer test lines. A scripted face a test never consumes now fails that test, and about 25 rows that had patched rolls they never made were corrected. The commit check counts dice patches written as `patch("…")` with a literal target and requires that count to match the tracked ceiling. The count fell from 1,342 to 1,202.

Release steps: none.

## 0.99.1

Development review guidance now requires shell-side fault injections for deleted shell tests and pinned commit hashes for measurement gates.

Release steps: none.

## 0.99.0

No gameplay change. Zhael's Fate's Thread, Lucky, Unravel Fate and Foretold Words behave as before. Under the hood, each now decides on plain data in a pure core: who may take a reroll offer, whether a round may be rewound and what the rewind restores, and what a forecast binds. The database and voice layers load facts, call the core and save the result. The Fate tests now share one party setup, and duplicate rows are gone. Zhael's test-to-code ratio fell from 10.12 to 7.45, and its mock and private-import count fell from 46 to 41. Unravel Fate's rewind also restores stolen-item marks correctly.

Release steps: none.

## 0.98.1

Story review now treats the conditions inside SQL statements as guards to test, the same as code conditions. A missed delete condition in the fence sprint showed the gap.

Release steps: none.

## 0.98.0

Nella at Accord Dockside pays half the ordinary merchant quote, rounded down, for stolen goods. Hear her offer and accept it to sell the selected stack for silver.

Release steps: none.

Rogues can now profit from theft. A Quick Fingers steal marks the item as stolen and names the faction it was taken from, such as Thornwatch for an Ashmark patrol. That mark stays with the item: planting stolen goods and looting them back doesn't clean them. Ordinary merchants refuse stolen goods and point you to a fence. Nella, at Accord Dockside, buys them at half the usual price, and an Aelora rogue gets 60% (Honest Hustle). Each sale of faction-marked goods rolls your Deception against DC 12. If you fail, that faction hears about it and your standing drops by 3. You can still use stolen goods up, such as drinking a stolen potion, but they can't go into crafting.

All ten patrons and the Unbound Path can now be chosen at creation. Character creation still offers the four first-share patrons, and naming any other patron, or the Unbound Path, now works.

Release steps:
- Before the agent starts after deploy, apply migration `scripts/migrations/073_inventory_stolen.sql` to the production database. It writes production, is not paid, and leaves every existing inventory row clean.
- Then reseed content from the deployed release checkout: `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, against the production database. It writes production, is not paid, and loads Nella, the fence buying profile, the active Aelora clause and the fence pricing.

## 0.97.2

Plan review now writes a value trace table (writers, readers and clearers by file:line, including the DM response for writes another player triggers). Story review takes its guard list from the diff, not the handback (retro lessons #836, L37, #843).

Release steps: none.

## 0.97.1

Story review now checks that a test setup credited with covering an acceptance clause actually drives it: the reviewer makes that setup a no-op and reruns the case. If the case still passes, the clause is uncovered (retro lesson #864).

Release steps: none.

## 0.97.0

Neris Cartwright, a traveling merchant, now visits Millhaven twice a week. She trades in the square from 06:00 to 20:00 Aethos time on visit days, and at least one day passes between her visits. Her cart is rolled fresh on each visit: the everyday basics, a half load of the general goods a town shop carries, and one or two exotic goods. Anything that sells out stays gone until her next visit. She charges 10% over the usual price and pays 10% less when she buys, she takes no consignments, and she always says when she's leaving.

Each visit brings one rare piece from her rotation, with a short story about where she found it, and no two visits in a row bring the same piece. City shops keep their own rare pieces. Players gathering intel on the Greyvale Anomaly or assessing Millhaven's defenses hear her road rumors and can buy her notes. Buying them doesn't advance the quest.

Merchant tests now cover every settlement size and personality cell, the buyback-limit edges and every consignment expiry path.

Release steps:
- After deploy and before the agent starts, reseed content (`SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, from the deployed release checkout) against the production database. It writes production and isn't paid. The reseed loads Neris, her itinerary with its feature rotation and rumors, and the new rumor items. No migration.

## 0.96.1

Recorded spell pilot measurements identify their commits. Measure Acceptance
checks the live tree against thresholds.

Release steps: none.

## 0.96.0

No gameplay change: spells cast exactly as before. Under the hood, spell casting now decides everything on plain data in one place. That covers whether a cast is allowed, what it costs in Focus, how much Resonance it makes, concentration, ward modifiers, Hollow Echo rolls and which sounds and updates fire. The database and voice layers just load, call that core, and save. The spell tests now drive that core directly instead of mocking our own modules. Mock and private-import couplings in the spell tests fell from 213 to 55, and spell test lines fell from 9,526 to 8,721. This is the pilot for the Testable design milestone. Its rule for the next subsystems is in .xp/system.md.

Release steps: none.

## 0.95.5

First-episode and session-limit acceptance walks wait for the exploration HUD snapshot before taking another turn. The Audio and HUD milestone now tracks the combat victory gold chip alongside the DM's spoken reward.

Release steps: none.

## 0.95.4

The local and sprint test runner (Proof) moves from v0.38.3 to v0.38.4. Each test sandbox now keeps a short fingerprint of every file it checks instead of a full copy, so it uses less memory. Nothing players see changes.

Release steps: none.

## 0.95.3

When a player leaves a party, their session recap can still open if the voice room disconnects before the recap arrives.

Release steps: none.

## 0.95.2

The local and sprint test runner (Proof) moves from v0.38.2 to v0.38.3, which keeps its peak memory close to the memory it is actually using. Nothing players see changes.

Release steps: none.

## 0.95.1

The local and sprint test runner (Proof) moves from v0.38.1 to v0.38.2, which holds less memory while planning a run. Nothing players see changes.

Release steps: none.

## 0.95.0

Each agent event and each shared game calculation now has one owner, so the HUD and the DM hear the same numbers everywhere.

When a social check, a quest or the session changes an NPC's disposition, your companion names who it was. Before, it sometimes said "someone". Intimidating or persuading an enemy creature in combat now works; before, it was refused as an unknown NPC.

Every dice roll reaches the overlay with its real roll, modifier and total, including Choir searches, de-escalation, travel, gathering and death saves. Saving-throw receipts carry their rally, oath and override details from the save itself, and every session snapshot carries the session's real time of day.

Skill checks now get first stay, terrain and season from one place, so gathering, travel, social, Choir, Still and de-escalation rolls gain the seasonal bonus they were missing. Queued crafting and experiments roll with the same Arcana modifier as a live check, read when the work settles, so a condition picked up after queueing counts and a live ally changes an experiment the way it changes a live check.

A spell that drops the last enemy gets the last-enemy moment a weapon would, and a spell that opens a fight gets the first-attack moment. A second Cleave swing on the last foe now gets the last-enemy moment too. Combat uses one rule for whether a participant is standing. Gold toasts carry the exact amount and balance the purse changed by, and divine favor, ability save DCs and de-escalation Focus use the same rules everywhere.

A new code check refuses any publisher that hand-builds one of these events instead of using its builder.

Release steps: none.

## 0.94.1

Choir capstone voice test timeouts report the missing turn's last observed stage, transcript, SDK events, and pending tasks.

Release steps: none.

## 0.94.0

Reaction spells from the spell library now work in combat. A caster who has learned Shield or Barkskin can cast it the moment an attack comes in, as long as their class doesn't already have its own version of the spell. Shield of Faith lets a divine caster turn a hit on an ally within 30 feet into a miss after the roll, and the ally keeps +2 armour class until the caster's next turn. Shield of Faith stacks with Barkskin, but two casters' Shield of Faith on one ally does not stack. Nature's Grasp lets a druid on natural ground root an enemy that moves into reach: it stops moving and its remaining attacks that turn have disadvantage. Counterspell lets a mage, or anyone who has learned it, stop an enemy's spell before it lands. The cult leader's Hold Person, Shadow Bolt and Dark Pulse can now be countered, with a check against DC 10 plus the spell's Focus cost.

A guest who leaves mid-fight now leaves the fight. Enemy attacks aimed at them end with a receipt that they left, the rest of the round carries on, and their character is saved as it stood when they left, so a buff they spent in the fight stays spent. Before, damage to a departed guest could stop the fight from advancing.

Unravel Fate now refuses to rewind a round that someone joined partway through, and says why. The gift stays unspent.

Release steps:

- Run `SEED_PRODUCTION=1 bun run seed` to write the updated spell and creature catalogs, then restart the agent and worker so they load them.

The local and sprint test runner (Proof) moves from v0.34.1 to v0.38.1. A full sprint run no longer grows memory with every parallel test sandbox: under v0.34.1 one run peaked at 15 GB. Nothing players see changes.

Release steps: none.

## 0.93.0

Shops now hold real stock. Walk into a shop and the shopkeeper names three or four things worth a look, rarest first; ask for anything else by name ("got any rope?", "a short sword?") and they'll tell you if it's on the shelf. Ask the price, say yes, and the item is yours: the shop's shelf and purse and your gold and pack change together, and you hear it land in your pack.

What a shop carries depends on where it is. A city smith stocks more than a village one, a military town is heavy on arms, a struggling hamlet has little, and a capital has the most. Shelves refill at Aethos dawn, the same way every time for the same day. Rare pieces turn up only some weeks, and once sold they stay gone until the next week. Smiths now sell masterwork weapons, which hit one point harder; one rotates onto the shelf each week. Prices follow how the shopkeeper feels about you, and frontier shops charge more.

Release steps:
- Before the agent starts after deploy, apply migration `scripts/migrations/072_sink_event_log.sql` and then reseed content (`SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, from the deployed release checkout) against the production database. Both write production; neither is paid. The migration adds the purchase sink log. The reseed loads the tiered pools, the stock matrix and the masterwork weapons, retires the three old pool rows, and clears any merchant shelf holding an item its pool no longer stocks.

## 0.92.2

Healing, wards, and combat recovery now use the same HUD health calculation, including max HP changes from fraying and Warrior's Endurance.

Release steps: none.

## 0.92.1

Release subscribed LiveKit tracks before closing acceptance-test rooms to prevent intermittent teardown failures.

Release steps: none.

## 0.92.0

Shopkeepers buy from a daily purse and have a daily limit for each item. They can offer their remaining silver or a reduced price, and wait for the player to accept before taking the goods.

Release steps: Run `docker compose -f deploy/compose.yml run --build --rm migrate` on the deployment host, from the release checkout with the standard `DEPLOY_ENV_FILE` and deployment environment, before starting the new server and agent. This runs migration 071 and reseeds the economy pricing row in production. It makes no paid provider calls.

Shopkeepers now have a day's coin. Each one starts the day with a purse that suits their town. A prosperous Accord merchant can buy a fine piece; Millhaven's innkeeper has a few silver to spare. When a shop can't pay in full, the shopkeeper offers what they have. A friendly shopkeeper will also take the piece on consignment: it sells in one to four days, and you come back for 90% of its price. Leave the coin for more than a week and the item comes back to you.

Shops won't buy endless copies of one thing in a day: up to three of a common weapon, five of a consumable, two of an uncommon item, one of a rare one. Past that they'll take one more at half price, then nothing until dawn. Purses refill at dawn on the new Aethos clock, which runs on US Eastern time.

Release steps:
- Before the agent starts after deploy, apply migration `scripts/migrations/071_merchant_state.sql` and reseed content (`bun run seed`) against the production database. Both write production; neither is paid. The migration adds the merchant purse table, and the reseed loads the purse allocations and the Aethos clock epoch.

## 0.91.1

The commit hook checks milestone totals and documentation index ranges. Run `python3 scripts/doc_index.py --write` to refresh both after editing the documentation.

Release steps: none.

## 0.91.0

Marshals can call Rally in combat. Every other ally within 30 ft who can hear the call gains temporary HP equal to the marshal's Charisma modifier plus level. A larger pool already held is kept. Players keep Rally's temporary HP until it is spent or they take a long rest, and companions keep it for the fight. An Orenthel marshal's Rally at Dawn adds 1 more temporary HP to each recipient. Rally cannot be called outside combat, and is refused before any Focus is spent.

Renewing Spark rewrites the Orenthel mage synergy. When an Orenthel mage casts Shield, Fly, Invisibility or Haste on themself or a willing ally, the recipient gains 1 temporary HP. This works in combat and out, including a spell cast directly during combat.

Landfall Orders: when combat starts somewhere a Nythera marshal has never been, the marshal and every ally who hears the opening call gain +1 initiative. A silenced marshal gives no call. The initiative receipt and the DM's combat summary now list every initiative award per player. A Valdris marshal's Lawful Command and Landfall Orders stack when both apply.

Two new coastal encounters, a fight on a moving ship deck and a dock boarding, carry a vessel fact the engine reads. On the deck, a Nythera warrior's melee attacks gain +1 (Deck Footing). In the boarding, a Nythera guardian within 5 ft of an ally gains +1 AC (Gangway Guard).

Release steps:

- After merge, run `bun run seed` from the repository root against the local stack. This reseeds abilities, gods, the engine catalog and encounter templates, is unpaid, and writes only to the local stack.
- Before deploying the release, run `SEED_PRODUCTION=1 uv run --project scripts --frozen python scripts/seed_content.py` from the release checkout with the production database environment. This writes authored content to production and makes no paid provider calls.

## 0.90.1

Combat rewards, equipment repairs, and workspace rentals now settle fractional gold exactly. Party reward shares round down to whole copper. The character purse updates after a repair or rental commits.

Release steps: none.

## 0.90.0

You can sell to the shops now. Tell the DM you want to trade, and the shop door creaks open. Then tell the shopkeeper what you're selling. A sale pays half the item's value in silver. Friendly shopkeepers pay more, unfriendly ones pay less, and hostile ones won't buy at all. Each shop buys only its own trade. Grimjaw takes weapons and armour, the temple takes potions and remedies, and the general stores take common goods. If a shop doesn't deal in what you're carrying, the shopkeeper tells you who might.

Finished crafts can be kept or sold by voice. Tell the DM which you choose, or use the button in the app. Selling a craft pays 80% of its value, once.

Release steps:
- Before the agent starts after deploy, reseed content: `bun run seed` against the production database. This writes production. It isn't paid. It loads the new sale prices, the shops' buying rules, the four shopkeepers' stock lists and the two new trade sounds.
- The trade sounds also need a mobile build that includes `content/action_sounds.json`. Older builds stay silent on the two new cues.

## 0.89.1

LiveKit acceptance tests now use explicit signing credentials that meet the JWT key length requirement.

Release steps: none.

## 0.89.0

Spells that inflict conditions now apply them in the engine instead of leaving them to narration. Hold Person paralyzes one humanoid, Power Word Stun stuns a foe at 75 HP or less (and fails quietly above it), Slow takes away an affected creature's quick actions, and Faerie Fire outlines creatures in its cube so attacks against them have advantage. Spark's shock stops its target's reactions until its next turn. Each condition that allows a save repeats it each turn, and two casters cannot share one hold.

Guiding Light marks one foe, giving the next attack against it advantage. Invisibility helps an ally sneak and makes them harder to hit until they attack or cast a hostile spell. Faerie Fire reveals the invisible and stops an outlined creature from vanishing again.

Bless adds one d4 to each attack and rolled saving throw while a caster sustains it for that ally. Overlapping casts keep it active until the ally's last sustaining caster stops. Beacon of Hope maximizes every healing the ally receives, Second Wind included. Warding and Protection from the Hollow now affect damage, saves and attacks as written.

A concentration spell now ends when its duration runs out. In combat it counts rounds. Outside combat, travel and rests advance the clock. Spells of a minute or less end when combat ends, a short rest ends spells of up to an hour, and a long rest ends them all. Previously saved Bless effects with no recorded caster need a recast.

Release steps:

- Before deploying, run `bun run migrate` against production. Migration 069 removes saved Bless effects with no recorded caster, and migration 070 adds a duration to active concentration records.
- Then run `SEED_PRODUCTION=1 bun run seed` to write the updated spell catalog, and restart the agent and worker so they load it.

## 0.88.1

Zhael paladins can swear one Promised Hour per encounter. A new encounter lets them swear again.

Release steps: none.

## 0.88.0

Paladins of Valdris and Zhael can swear an oath aloud, and the engine holds them to it. A Valdris paladin swears the Oath of Justice. Striking first, striking a surrendered enemy or striking a yielded ally breaks it, and a broken oath locks Valdris's three tier abilities for the rest of that gameplay session, for hosts and guests alike. While the oath is kept, the paladin gains +2 on combat attacks and saves involving recorded wrongdoers, and on skill, social and discovery checks outside combat when the Dungeon Master says justice is at stake. A Zhael paladin swears a timed oath in combat, to defeat a foe or to keep an ally standing by a named round. Until the deadline the paladin gains +1 on every saving throw, death saves included. The DM announces when the oath is fulfilled or lapses.

Concentration saves now follow the natural 1 and natural 20 rule for every caster: a natural 1 breaks concentration even when the total meets the DC, and a natural 20 holds it. Discovery checks now accept the patron query's context tags, so investigation clauses apply on discovery as they already did on skill checks.

Release steps:

- Before deploying the release, run `SEED_PRODUCTION=1 uv run --project scripts --frozen python scripts/seed_content.py` from the release checkout with the production database environment. This writes authored content to production and makes no paid provider calls.

## 0.87.1

Process only: the team's working rules drop a per-card check for session-start files. The land run every card already does before handback covers the same suites.

Release steps: none.

The Dungeon Master’s combat roster now distinguishes terminal death from a fallen ally who can still be saved, and reports remaining temporary hit points. A regression check requires every combat participant field to be visible in the roster or documented as internal.

Release steps: none.

## 0.87.0

Eight combat reactions that used to spend their cost and do nothing now work:

- Warriors can Brace for Impact to take less damage from a hit.
- Mages can raise a Shield Spell barrier (+3 AC) that lasts until their next turn starts.
- Whispers can use Thought Shield to halve psychic damage from the action that targeted them.
- Guardians with a shield strike back with Retaliating Shield.
- Skirmishers can Riposte against a missed melee swing, including one that Bark Skin turned aside. Sidestep moves a skirmisher 5 ft without provoking, and leaves shorter weapons swinging at air.
- Bards can spend 2 Focus on Dissonant Whisper. An attacker that fails its Wisdom save attacks at disadvantage.
- Whispers can spend 2 Focus on Implant Doubt after an enemy attack hits. If the attacker fails its Wisdom save, it rerolls at disadvantage and keeps the reroll.

When a reaction has no effect, the DM is told why.

Release steps:
- After deploying the code and before starting the new agent processes, run `SEED_PRODUCTION=1 bun run seed` from the deployed repository root with the production environment. The command is unpaid and writes production content.

## 0.86.0

Druids, beastcallers and wardens can now really take a beast's shape in a fight. From level 5 they can become a grey wolf, a wild boar or a steppe bison, and from level 10 a dire bear. The beast has its own HP and AC, and it fights with its own bite, gore or claws, opportunity strikes included. Damage comes off the beast first, and anything left over reaches the character when the form drops. A shaped character can't cast spells until level 10 (cantrips only) or level 20 (everything). They can end the form by saying so, and it ends on its own when the fight is over. Followers of Thyra take the shape with 5 temporary HP.

Release steps:
- Reseed content (`bun run seed` against the target database) before the agent starts after deploy. Agent startup now requires Wild Shape's form catalog in the spell rows. It writes the target database, is not paid, and runs before the new agent starts.

## 0.85.6

Proof now reruns every reaching acceptance task when a shared agent source defines a function added since the last coverage refresh.

Release steps: none.

## 0.85.5

Proof invalidates every affected acceptance check when coverage for a shared agent source or a reaching acceptance task has yet to be measured.

Release steps: none.

## 0.85.4

Refresh the dependency inventory for the current lockfiles and Expo SDK 58. The manual all-scope report check now validates the refreshed inventory.

Release steps: none.

## 0.85.3

The mobile app now uses Expo SDK 58 with a refreshed LiveKit native audio stack.

Release steps: none.

## 0.85.2

Documented the behavior of all 87 catalog spells. The spell ledger identifies 11 engine-resolved spells, 4 narration-owned spells and 72 spells with unfinished mechanics, each linked to its Phase 14 follow-up.

Release steps: none.

## 0.85.1

The engine-completeness milestone now records Guardian Intercept and druid/warden Bark Skin as built (v0.85.0).

Release steps: none.

## 0.85.0

A guardian can spend 3 Stamina to take a hit's damage for an ally within 5 ft.
The guardian's own reductions apply, and the struck ally still gets the hit's
non-damage effects. One guardian can Intercept each hit. Shield wear and broken
concentration follow whoever took the damage.

Druids and wardens can use Bark Skin to turn a narrow hit into a miss. It adds
2 AC against the triggering attack and until the end of the round. A natural 20
still hits.

Aelora's guardians regain up to 2 Stamina when Intercept takes damage for an
ally, and her wardens regain the same when Bark Skin applies. Her artificers,
bards and diplomats gain +1 from Common Bond on live Crafting checks, recipe
experiments and newly started crafting projects, and it stacks with Craft
Blessing. Projects queued before this release resolve without it.

Still pending, and recorded in docs/milestones/REMAINING.md and
14_engine_completeness.md:
- Guardian upgrades: Shield Mastery's 1d8 reduction, Warden-Commander's 10 ft
  range, and the Thornridge's Stand 15 ft override and Last Wall.
- Bark Skin: the Primal Bark Skin spell (no reaction path offers it) and the
  Thornveld Guardian Shield's free cast.

Release steps:
- Run these after the existing deploy (scripts/deploy-up.sh), from the deployed
  repository root with its production environment loaded:
  `SEED_PRODUCTION=1 bun run seed`. It is unpaid, writes production content
  (patron catalog, abilities, spells) and invalidates catalog caches.
- Then restart the agent and the worker using the existing deployment procedure,
  so they reload the patron catalog.

## 0.84.2

Updated the agent's LiveKit, OpenAI, Pydantic, and Ruff dependencies and the server's LiveKit SDK and jose dependencies.

Release steps: none.

## 0.84.1

Track the remaining game engine, selling and content work with runnable milestone measures. Reconcile previously shipped capabilities, phase totals and the design index.

Release steps: none.

## 0.84.0

Valdris judges. Turn Undead/Hollow is now a real spell in combat. Nearby undead and Hollow creatures save or flee, and from level 5 it destroys weakened creatures that fail. Valdris clerics and oracles turn at DC +1.

A player or companion can yield in combat. Measured Reprisal gives a Valdris warrior +1 damage against any foe that attacks a yielded ally.

Temple Row and the Accord guild hall are sanctuaries. When enemies start a fight there, a Valdris marshal gets +1 initiative.

In Millhaven, Elder Yanna accuses the Cult Cell's leader and one cultist. While she is present, a Valdris guardian gets +1 AC against the accused.

The paladin Oath of Justice and Zhael's Promised Hour are designed and approved. They will be built next.

Release steps:
- After deploy, on the deployment host, run `bun run seed`. It writes the production database, costs nothing, and loads the changed locations, encounter templates, gods and spells content.

## 0.83.1

Seeding a remote database now requires `SEED_PRODUCTION=1` for production content or `SEED_PRODUCTION=0` to include fixtures. Local seeding still defaults to fixtures.

Release steps: none.

## 0.83.0

Syrath’s clerics gain +1 Religion when interpreting concealed devotional symbols. Syrath’s paladins gain +1 History when identifying oaths whose patron’s name was erased. Mortaen’s diplomats gain +1 Persuasion when negotiating the return of a body for burial, on both skill and social checks. Zhael’s artificers gain +1 to any skill check to repair a clock or timing mechanism. Zhael’s seekers gain +1 Investigation when comparing accounts of the same foretold event.

Veythar’s rogues and spies gain +1 Investigation when searching for hidden information, including when they investigate a Still illusion or reroll a discovery with Lorekeeper’s Insight.

Veythar’s paladins gain +1 Religion when interpreting an ancient oath. His oracles gain +1 Arcana when interpreting a remembered vision. Kaelen’s clerics gain +1 Religion when conducting a fallen soldier’s funeral rites. His oracles gain +1 History when interpreting a martial omen.

Release steps:

- Run `DEPLOY_ENV_FILE=/absolute/private/production.env bash scripts/deploy-up.sh` from the release checkout on the production deployment host. The migrate job reseeds production gods content before the server, agent and worker are recreated, and the restart refreshes the check schema's tag list. This writes to production and makes no paid provider calls.

## 0.82.1

Seven Valdris archetypes gain +1 on skill checks when the DM names a matching situation. Rogues and spies also gain the bonus on social Deception for a just cause. The patron query shows each follower’s available context, and the check result names the clause it applied.

Release steps:
- After deploying the updated code and content, run `SEED_PRODUCTION=1 bun run seed` from the deployed repository root with the production database and cache configured. The command is unpaid and writes to production. Complete the seed before starting gameplay services with this release.
- If a gameplay agent is already running the deployed release, restart it after the seed to reload patron content and the check context enum. On the production Compose host, run `DEPLOY_ENV_FILE=/absolute/private/production.env DEPLOY_HTTP_PORT=3001 COMPOSE_PROJECT_NAME=divineruin docker compose -f deploy/compose.yml restart agent` from the deployed repository root with the actual deployment settings. The command is unpaid and restarts the production agent.

## 0.82.0

Aelora's clerics gain +1 Religion when blessing a shared meal. Her paladins gain +1 Persuasion when negotiating a community's shared duties. The DM can discover both bonuses through the patron query and see them on settled rolls.

Aelora’s oracles gain +1 Insight when interpreting a household omen, stacking with Hearthkeeper’s Bond when an ally is present. Aelora’s rogues gain +1 Persuasion on commerce checks, including negotiations with merchants. Thyra’s paladins gain +1 Religion when honoring a sacred grove, and her oracles gain +1 Nature when interpreting a seasonal omen.

Nythera’s wardens gain +1 Survival to find shelter on unfamiliar coasts. Her diplomats gain +1 Persuasion to seek peaceful passage through unfamiliar ports, and her artificers gain +1 on any check to repair a vessel during a journey.

Orenthel’s artificers gain +1 on any check to repair equipment for a damaged sanctuary. His wardens gain +1 Nature to restore a blighted grove, and his diplomats gain +1 Persuasion to negotiate care for wounded enemies.

The DM passes a `synergy_context` tag on a skill or social check when the narrated moment matches a clause the player holds, and finds the player's tags through the patron query. A tag the player does not hold grants nothing and is reported as not applying.

Release steps:

- Run `DEPLOY_ENV_FILE=/absolute/private/production.env bash scripts/deploy-up.sh` from the release checkout on the production deployment host. The migrate job reseeds production gods content before the server, agent and worker are recreated. This writes to production and makes no paid provider calls.

## 0.81.5

Commit hooks generate Proof declarations faster and check the environment templates directly. Cross-language server purification and inventory-taint tests run at story land.

Release steps: none.

## 0.81.4

Require combat mirrors to rewind with their database rows or block the rewind, with both stores exercised in Verify. Require negative-control evidence to apply the real effect at the excluded site and change the asserted outcome.

Release steps: none.

## 0.81.3

Acceptance tests can rebuild database and Redis clients left bound to an earlier test's event loop. The speaker recap test isolates Redis outcome completion.

Release steps: none.

## 0.81.2

Combat action economy (Phase 4) and Hollow creatures (Phase 7 M7.3) are recorded as met goals.

Release steps: none.

## 0.81.1

Reviewers now require a fault injection's red to come from the game's own output (a receipt, row, packet or event), never from a count the test builds for itself. The sprint hollow-finish retro found the Architect benchmark's rider probe checking its own report.

Release steps: none.

## 0.81.0

The Hollowing now gets worse if it goes untreated, and it can be cured:
- An untreated Hollowed character worsens from Stage 1 to Stage 2 at a long rest. At Stage 2 the DM starts describing sounds and sights only that character notices. Each one is woven in once, at a quiet moment.
- At Stage 3, every untreated long rest drains a point of Wisdom, never below 1. Focus and Stamina limits follow the new Wisdom.
- Greater Restoration lifts the Hollowing at any stage and gives back the Wisdom it took, up to 20. Death clears it the same way. With no Hollowing on the target, it removes Charmed or Petrified instead, including the Still's charm.

Magic weapons now count against the Hollowed Knight. An equipped magical weapon gets past its resistance to nonmagical damage on basic attacks, martial techniques and opportunity strikes, even after a reload.

The artificer's Infuse Item makes its equipped plain weapon magical, with +1 to attack and damage, until the next long rest. At level 10 the bonus is +2 and Arcane Armory keeps up to three weapons infused, so a fourth replaces the oldest.

The Choir now waits in its own corner of the deep Ashmark, where a party of the right level can find it, and fights there to the end with its whole kit. Silence stops its abilities for exactly one of its turns.

The Architect now has 205 HP, up from 175 (the spec is 300). The reference party takes its strongest electives, and at 205 HP it beats the Architect 12 times in 20.

Release steps: `bun run migrate` then `bun run seed`, after deploy, on the target stack, not paid. Migration 068 adds the Hollowed hallucinations catalog, and content/hollowed_hallucinations.json, creatures.json, archetype_abilities.json, encounter_templates.json, locations.json and scenes.json changed.

## 0.80.2

Native iOS verification now removes Xcode build data when it deletes a temporary checkout and clears build data from earlier runs whose workspaces are gone.

Release steps: none.

## 0.80.1

Proof now rejects undeclared tests in whole-directory Bun tasks and keys the five previously omitted tests, so edits invalidate stale passes.

Release steps: none.

## 0.80.0

Healers and skirmishers get more from their gods.

- A bard's Song of Rest now really heals: on a short rest, the bard sings and every resting ally who can hear regains an extra 1d8 HP. The bard pays their technique's Focus cost.
- Orenthel's bards heal 1d6 more with Song of Rest, and can turn Inspire into an instant heal (`orenthel_inspire_heal`) instead of a bonus die.
- Orenthel's druids and beastcallers draw 1 Resonance out of the player their Healing Touch heals.
- Once per fight, a Nythera skirmisher or rogue can make one move that provokes no opportunity attacks.
- Veythar's clerics are trained in Arcana.
- Mortaen's Threshold Shield now says what it does: +1 AC while another party member is down at 0 HP.

Release steps: none.

## 0.79.0

Three patron synergies now work in combat. Sheltering Light gives a standing Orenthel guardian +1 AC against attacks while a standing ally below half HP is within 5 feet. Dawnward Strike gives an Orenthel warrior's hits 1 extra damage against Hollow and undead foes while another standing ally in the fight is below half HP. Saltwind Casting gives a Nythera mage +1 on spell attack rolls during their first stay at any Sunward Coast location. Attack receipts name each bonus when it applies.

Release steps:

- After deploy, run `SEED_PRODUCTION=1 bun run seed` from the deployed checkout with its production environment configured. This writes production content and uses no paid providers.

## 0.78.1

Proof uses measured agent acceptance coverage to pick the tests that check shared Python changes.

Release steps: After merging, run `bash scripts/super-test-install.sh` from updated develop on the Mac Mini as the scheduler owner. The command is unpaid and writes no production data. The owner needs existing GitHub CLI authentication for weekly map PRs.

The measured representatives would have missed #757. On merge `98ffe31a`, the selected concealed-target reader `test_architect_balance` passed. `test_vanish` and `test_martial_core_resume` failed.

## 0.78.0

Enemies now carry their rolled loot from the start of a fight and keep it across saves; victory awards what defeated enemies still carry. Rogues who learn Quick Fingers can steal, plant or swap a real item just before a melee strike. A failed attempt leaves the foe wary until the round ends, so a second attempt fails and its first attack on that rogue has advantage. Unravel Fate refuses a rewind that would split a Quick Fingers transfer between a fighter's inventory and an enemy's pocket.

Release steps:

- After deploy, run `SEED_PRODUCTION=1 bun run seed` from the deployed checkout with its production environment configured. This writes production content and uses no paid providers.

## 0.77.0

The Marshal's five orders now work as rules, not just narration. Direct Strike gives an ally advantage and an extra 1d4 on their next attack against the named foe. Coordinated Assault gives two allies advantage, and if both hit the same foe, each adds 1d6. Sacrifice Play costs the ally 2d6 at once, and their next attack automatically hits and crits. Reposition moves an ally up to 15 feet at once, without provoking reactions. Field Medic Order lets a player ally attack and drink or apply a healing item in the same phase. An unused order lasts through the end of the following round and never carries into the next fight.

Fixes: an ally who does not declare an action still makes their Corruption Field and Choir aura saves at the start of their turn. Acceptance test teardown now reports LiveKit cleanup errors instead of hiding them, and still runs every cleanup step.

Release steps: none.

## 0.76.0

Every warrior and rogue technique except Quick Fingers now works in a fight:
- Iron Stance plants the warrior until its next turn. It cannot be pushed, it saves with advantage (death saves too), and it takes half damage from everything. Petrified now halves damage the same way.
- Vanish hides a rogue on the spot, with no Stealth check.
- Hidden players can no longer be targeted. No foe can pick a concealed player for an attack, an automatic hit or a single-target save, whether they hid with Hide, the Shadow Veil or Vanish. A strike already aimed at them is lost, unless its die was already rolled. Areas and auras still reach them. Making an attack, spell attacks included, reveals them.
- Smoke Bomb leaves a 10-foot cloud where it was thrown. Until the rogue's next turn, any attack into or out of the cloud has disadvantage.
- Shadow Step slips the rogue, unseen and drawing no opportunity attacks, to a spot beside a wall, a structure or smoke, and leaves it hidden.

The Marshal's War Cry frightens foes within 30 feet that fail a Wisdom save. It also gives every other ally who can hear it +1 to attacks until the marshal's next turn, even with no foe in range.

The Architect now has 175 HP, up from 154 (the spec is 300). At 175 HP the reference party still beats it 13 times in 20.

Release steps: `bun run seed` after deploy (content/archetype_abilities.json, content/mentor_variants.json and content/creatures.json changed).

## 0.75.0

Every catalog weapon now has a category, range and kind, and both catalog loaders validate weapon profiles and archetype proficiency. A character can equip a weapon they are not trained with, and the DM warns them when they do. Their attacks with it roll at disadvantage, which cancels with advantage as usual. The proficiency bonus still applies. Artificers, spies and bards are now proficient with their starting Warhammer, Rapier and Lute, so every starting kit is proficient.

Release steps:

- Set `SEED_PRODUCTION=1` in the deployment seed environment and run `bun run seed` from the repository root after deploying the updated seed code and before restarting the catalog consumers. This unpaid command writes the production catalog.

## 0.74.0

Aelora's Exalted followers can light Hearthfire once a session in a fight. It is a fixed 15 ft hearth that lasts 3 rounds. At each round's end it heals every ally inside by 1d6 before the round's outcome is decided, so fallen allies inside rise. Allies inside roll their ability saves with advantage (not death saves), including the condition saves at the end of the third round. A foe moving in must pass a Wisdom save or stop at the edge, and Zhael's Fate's Thread can reroll that save. Every patron tier ability now works in play.

Release steps: after deploying the compatible code, run `bun run seed` from the deployed repository root against the target database (gods.json changed). This is an unpaid production write.

## 0.73.0

An Exalted Zhael follower can unravel fate once per session. At the start of a combat round, before anyone has acted, they can ask the DM to undo the round that just ended. Everyone's health, Focus, Stamina, Resonance, concentration, items, positions and patron gifts return to how they stood when that round began, and the party declares again. Unravel Fate's own use is the exception: it stays spent. The follower takes 8 Resonance for bending time, whether or not they cast spells. Each combat round now starts with a saved checkpoint of the fight and the party, which makes this possible.

Release steps: none.

## 0.72.0

Water and mud now slow a fight. Mud on the bandits' slope and shallow water at the mawling crossing cost twice the movement for anyone crossing them. Nythera's Acknowledged followers (Tidewalker) stride through water, mud and the Architect's shifting ground at full speed, while every other kind of slowing ground still costs them as usual.

Release steps: after deploying the compatible code, run `bun run seed` from the deployed repository root against the target database (encounter templates and gods.json changed). This is an unpaid production write.

## 0.71.1

Refresh the app, agent, and browser test dependencies. LiveKit now registers voice event callbacks without triggering Python's asyncio deprecation warning.

Release steps: none.

## 0.71.0

Marshals can now give orders in a fight. Direct Strike, Reposition, Coordinated Assault, Field Medic Order and Sacrifice Play can be declared in combat. The engine checks each order's targets and charges its cost, and the DM narrates what the order does.

A Zhael marshal's order steadies the ally it names (Moment to Rally). Once per encounter, the first ally a Zhael marshal orders, by Interceding Order or any of the five commands, gains +1 on their next saving throw of any kind, death saves included. An unused +1 fades when the fight ends.

Zhael bards and diplomats hear the threads before they speak (Foretold Words). Once per NPC each session, they learn the exact DC of their next social check against that NPC, and that DC holds even if the NPC's mood shifts before they try.

Release steps:
- Apply migration 067_zhael_foretold_words.sql (adds the zhael_foretold_words table) with the normal migrate step, before deploying the agent and server. It is free and writes the production schema.

## 0.70.0

Warriors and rogues can now use ten more of their chosen techniques in a fight:
- Precision Strike and Reckless Assault ride an attack.
- Dirty Trick spoils a foe's next swing.
- Taunt draws a foe's next attack.
- War Cry frightens every foe in earshot that fails its save.
- Crippling Strike halves a foe's speed.
- Exploit Weakness studies a foe for a maximum Sneak Attack.
- Cleaving Blow and Whirlwind strike every foe in reach.
- Blade Flurry strikes three times, and each hit can Sneak Attack.

Retreat now moves the player away from the fight. Foes it leaves get an opportunity attack, unless a rogue Disengages with Cunning Action.

Release steps: `bun run seed` (content/archetype_abilities.json and content/mentor_variants.json changed).

## 0.69.0

Three more patron gifts work in play. An Exalted follower of Veythar can arm Wellspring Echo: their next spell that costs Focus is free, but it stirs the Veil twice as much. Cantrips leave the echo armed. Aelora's Acknowledged followers craft a quarter faster, and a plain success has a one-in-four chance of a blessed bonus property, by voice or through the app. The world now has a season, starting in spring, and Thyra's Acknowledged followers feel it: extra healing in spring (Dawn's Embrace included), extra fire and lightning damage in summer, sharper Insight in autumn, and quieter Stealth in winter.

Release steps:
- After deploy, run `bun run migrate` from the deployed repository root against the production database. It applies 066_world_season, which seeds the world season as spring and is idempotent. This is an unpaid production write.
- Then run `bun run seed` there, so gods.json carries the three active gift rows. This is an unpaid production write.

## 0.68.2

Proof now reruns the relevant acceptance tests when a content catalog they read through a test helper changes.

Release steps: none.

## 0.68.1

Devoted followers of Thyra can raise a Thornwall in combat. The barrier stops movement and melee attacks, tears enemies that run into it, and lets arrows and spells pass through. Foes can hack it apart.

Release steps: After deploy, run `bun run seed` from the deployed repository root against the production database. This is an unpaid production write.

## 0.68.0

Moving in a fight now matters. Walk out of an enemy's reach and it gets a free swing at you as you go. A rogue can avoid that with Cunning Action's Disengage, for 2 stamina. A warrior with Opportunity Strike gets the same chance when an enemy walks away. Either way, the mover stops at the edge of reach and the blow lands there. If it survives, it carries on where it was going.

Winged creatures (the Hollowmoth, the Steppe Razorwing and the Thunderbird) now fly when they close in. A low ceiling forces them onto the ground. Razorwings and Thunderbirds don't provoke when they fly away. A rogue or spy's Slippery now escapes the Architect's Entomb as well as a grapple. A Bandit Captain's Rally heals only the bandits within 30 ft of it. To keep the Architect beatable with opportunity attacks in play, its Construct Slam hits for one point less.

Release steps:
- `bun run seed`, against the deployed database after deploy, to load the changed creature catalog (Rally range, fly speeds, Flyby, Architect Slam damage). It writes production data; it is not paid.

## 0.67.0

Syrath's shadow archetypes and Zhael's oracles gain their patron synergies:

- A Syrath rogue's, spy's or whisper's Shadow Veil now lasts two rounds instead of one. Attacking, casting or the end of combat still ends it early.
- The first strike from Shadow Veil hits harder. A Syrath rogue's Sneak Attack rolls one more d6, and a Syrath spy's or whisper's weapon hit deals +1d6. The die doubles on a critical hit.
- A Zhael oracle can use Fate's Thread twice between long rests. The DM hears how many uses remain.

Release steps: none.

Repair the Choir re-entry regression test so it verifies that old silence exposure is cleared and suppression keeps its original expiry.

Release steps: none.

## 0.66.1

Sprint close now runs the fast lane on the final sprint tree before the acceptance and browser tests. A commit made after the last story landed can no longer reach develop untested (#730).

Release steps: none.

## 0.66.0

The Still and the Architect remember whom their attacks targeted when the party flees and returns. Combat now keeps that history for misses and resisted offensive actions too.

Release steps: none.

Exalted followers of Valdris can call down The Scale's Verdict once per session in combat. Name a foe, and Valdris judges it by what it did this fight. A foe that attacked anyone in the party, even if it missed, takes 4d8 radiant damage and is stunned for a round. Judge an innocent foe and you take 2d8 radiant yourself. Fights now remember who attacked whom, even if you retreat from the Still, the Architect or the Choir and come back.

Release steps: none.

## 0.65.1

The Python test run no longer prints pytest-asyncio's fixture loop-scope deprecation warning. Behaviour is unchanged.

Release steps: none.

## 0.65.0

Three more patron synergies now work in combat. A Mortaen guardian gains +1 AC while another ally lies at 0 HP. A standing Mortaen marshal gives fallen allies, companions included, +1 on death saves; it adds to a Mortaen roller's own +2 and holds through Fate rerolls and flips. A Kaelen bard's Inspire and Mass Inspire give a d6 instead of a d4 on attack rolls. The DM reads each bonus by name in the roll result.

Fixed: a destroyed Hollowed echo was offered a death save, and a natural 20 could bring it back as a living hostile that kept the fight from ending (#719).

Release steps: none.

## 0.64.4

The out-of-combat lock-order concurrency check passes again with player data in its production shape.

Release steps: none.

## 0.64.3

Patron healing effects now resolve for Valdris, Mortaen, and Nythera followers. Nythera followers also get their first-visit bonuses on eligible skill checks.

Release steps: none.

## 0.64.2

The scheduled native checks now open the Iron Resolve HUD with an authenticated character and verify its temporary hit point display.

Release steps: none.

## 0.64.1

The xp config opts into GitHub issues, so bug and debt records keep filing as issues after the xp-plugin 1.7 upgrade.

Release steps: none.

## 0.64.0

The Architect fights with its own architecture. Walls rise and block every line between combatants. The floor opens into pits, the ceiling drops, and the Architect can seal a hero inside a stone chamber (Entomb). It raises a cathedral that turns the room into its domain, and summons constructs. Between turns it takes legendary actions, and it can shrug off a costly save three times a fight. It is tuned against a full level-20 party of four, which beats it in about 12 of 20 fights, typically in 11 rounds.

Warriors and rogues can use their core kit in a fight: Second Wind, Rallying Shout, Devastating Strike, Shield Bash, and Cunning Action to Dash or Hide. Disengage waits for opportunity attacks.

Players can equip the weapons and armour they win, outside combat. Starting gear goes back into the pack instead of vanishing. Characters with elective techniques choose one at level 4 and level 8. Most martial techniques are owned but not yet usable in a fight.

Release steps: after deploy, reseed content on each environment so the four new starting-gear items (mace_common, lute_common, robes_common, shield_wooden) and the Architect's tuned stats are loaded (`bun run seed` from the repo root on a host with that environment's DATABASE_URL; free; writes content rows only).

## 0.63.0

Temporary HP arrives. A player's temporary HP takes damage before their real HP. It lasts until it's used up or they take a long rest, and healing never restores it. A new grant replaces the pool only if it's larger. The HUD shows it beside HP, and the DM hears how much a hit was absorbed.

Aelora's Devoted followers can now cast Community Shield: once per long rest, they grant another present party member temporary HP equal to their level plus their Charisma modifier, in or out of a fight. It's refused, and stays unspent, on themselves, on companions, on a fallen or absent ally, and on an ally who already has as much temporary HP or more.

Fixed: a guest whose Hollowed echo was destroyed in a fight now sees their revived HP on the HUD.

Release steps: reseed content (bun run seed) so gods.json carries the active Community Shield row.

## 0.62.1

Only Diplomats can use De-escalate to talk enemies down in combat.

Release steps: none.

## 0.62.0

Combat now remembers what happens in a fight, and seven patron synergies act on it:

- Mortaen warriors deal 1 extra damage to whatever downed an ally this fight.
- Zhael warriors deal 1 extra damage, once per fight, on a melee hit against a foe they missed earlier.
- Kaelen paladins add 1d6 radiant to weapon hits while living enemies outnumber the living party (2d6 on a critical).
- Zhael guardians gain +1 AC against the first attack aimed at them each fight.
- Zhael clerics heal 1 more HP to an ally who won a death save this round.
- Mortaen druids and wardens regain 2 Focus whenever a creature dies in the fight, up to their maximum. A stabilized companion is not a death, and an ally saved by Death Ward or Dawn's Embrace is not one either.

The DM hears each bonus by name in the attack, heal or phase result. A rolled-back round leaves no record behind.

Release steps: none.

## 0.61.0

Thyra's Exalted followers can now call down Wildmother's Wrath: once per session, in a fight on natural ground, the land itself strikes every foe for 3d8 with no save. The terrain picks the damage: thorns and roots in forests (piercing), razor grass in grassland and farmland (slashing), stone in mountains and underground (bludgeoning), surf on the coast (cold), and miasma in wetlands (poison). Each foe's resistances, vulnerabilities and immunities apply. Allies are never hit. Foes a boss protects, such as the Still's owner and its hidden anchors or the Choir's unexposed core, are spared, and the DM says why. Wrath is refused in villages and cities, outside a fight, and while a reaction or Fate decision is open; a refused Wrath stays unspent.

Release steps: reseed content (bun run seed) so gods.json carries the active Wildmother's Wrath row.

## 0.60.0

Two patrons now keep their followers on their feet.

Mortaen's Death Ward (Acknowledged): the first time each long rest that a Mortaen follower would drop to 0 HP, they stay standing at 1 HP instead. It holds against instant death and a Hollowed rise too. The DM hears "Mortaen decides when you cross."

Orenthel's Dawn's Embrace (Exalted): once per session, the first time an ally of an Orenthel follower drops to 0 HP, at any distance, the ally is caught at half their max HP and stays standing. Companions count; the follower does not. If the ally has Death Ward ready, Death Ward holds first and Dawn's Embrace is kept. With two Orenthel followers present, one of them spends it.

A held enemy blow that one of these will stop no longer announces itself as a killing blow before it lands.

Release steps: reseed content (bun run seed) so gods.json carries the active Death Ward and Dawn's Embrace rows.

## 0.59.0

Mortaen followers at Exalted can use Threshold Walk once per session. In a fight they turn incorporeal until the end of the next round. Slashing, piercing and bludgeoning pass through them, magical or not. Attacks against them have disadvantage, and theirs have advantage. Their weapon strikes deal necrotic. No damage can take them below 1 HP while it lasts. When it ends they return Shaken, with disadvantage on their next attack. If the fight ends first, nothing carries over. Outside a fight the DM narrates it.

Fix: Veilstep and Threshold Walk are now refused, with nothing spent, while any Fate's Thread offer is pending. Before, activating Veilstep then settled the offer and returned the roll's result as if the gift had been used.

Release steps: reseed content (bun run seed) so gods.json carries the active Threshold Walk row.

## 0.58.0

Healing spells now carry patron synergies. Orenthel's clerics and paladins add the better of their Wisdom or Charisma modifier to every heal. Mortaen's clerics restore double to an ally at 0 HP, and Mortaen's paladins restore 1 more. Thyra's clerics heal 1d4 more on natural ground. Nythera's clerics heal 1 more on their first stay in a place. Healing items and Regenerate's later ticks are unchanged. The DM hears each bonus by name.

Release steps: none.

## 0.57.0

Two more patron gifts are live.

Syrath followers at Devoted can Veilstep once per long rest. In a fight they step through shadow to a point up to 60 ft away without using their move, even when restrained. If they had already declared a move that round, Veilstep drops it and the DM asks where they move from the new spot. Outside a fight the DM narrates it.

Nythera followers at Exalted can open Beyond the Horizon once per session. Outside a fight, the whole party steps through to a place the follower has visited before, and the follower gains 5 Resonance. Quest stages reached at the destination advance as they do on foot. It is refused, and nothing is spent, during a fight, for a place they haven't been, for where they already stand, or when the Still's charm holds a party member. The patron query lists the places the gateway can reach.

Release steps: reseed content (bun run seed) so gods.json carries the active Veilstep and Beyond the Horizon rows.

## 0.56.5

Pytest gives each Python test 630 seconds for fixture setup, the test body and teardown. A test that hangs in a sync call or an idle await fails with a timeout traceback, and the run goes on. A hang that keeps the asyncio loop busy can swallow that timeout. At twice the bound, a backstop dumps every thread's stack and ends the process. Under xdist only that worker ends, and the run reports the test as crashed. Collection and session startup run before the timer starts.

Release steps: none.

## 0.56.4

Still and terrain acceptance tests remove their temporary locations and cache entries so later tests can start the game server in the same run.

Release steps: none.

## 0.56.3

Voice acceptance failures now identify the LiveKit object and source location that created a handle the native runtime could not release.

Release steps: none.

## 0.56.2

Veythar gift acceptance checks rolled searches after the guaranteed scout clue at the Greyvale Ruins entrance.

Release steps: none.

## 0.56.1

Local Python test startup refreshes stale catalog rows in the development database while preserving gameplay state.

Release steps: none.

## 0.56.0

Valdris followers at Devoted can now use Mark of Justice. Once per long rest, a follower marks an enemy in the fight. For the rest of that fight, the marked creature takes −2 on saves against that follower's spells and abilities. That includes round-end saves to shake off a condition the follower landed. Saves against anyone else are unchanged, as are saves from the creature's own traits, such as Unholy Fortitude. Two followers can mark the same creature; each penalty counts only against its own follower. The mark ends with the fight. The gift and the mechanics doc now say "for the rest of the encounter" instead of 24 hours. The HUD shows the mark as a condition.

Release steps: reseed content (bun run seed) so gods.json carries the active Mark of Justice row.

## 0.55.1

The Proof key breadth goal check now reads all task keys in seconds and reports the same measurement.

Release steps: none.

## 0.55.0

Torin's missing scout can be found. Search the entrance to the Greyvale Ruins and you turn up Ressa Corrow's scout token, with her name on it. Deeper in, in the inner chamber, what is left of her waits. You can fight her or walk away; she will not follow. Once, in the fight, she says a name: Tam, the younger brother she left in Millhaven. Whatever you choose, tell Torin. He trained her himself, and what he says depends on what you did. She no longer turns up in random fights.

Release steps: none.

## 0.54.2

The scheduled super test now runs all nine native iOS Maestro journeys on the simulator. One journey sends real audio through the BlackHole loopback; the rest, Choir included, are driven by the probe. Native Maestro runs alone in Proof's solo lane, after every other super task.

Release steps: none. (The super host needs BlackHole 2ch installed; the mini already has it.)

## 0.54.1

Guardians now gain Extra Attack at level 10, alongside Shield Mastery: two attacks per round, plus the shield's +1 AC and Intercept. A Kaelen Guardian's two swings each carry Tempered Resolve's +1d4 weapon damage. Guardians already past level 10 keep their current flags; the game is pre-launch, so no data is migrated.

Release steps: none.

## 0.54.0

Healing works. Heal Wounds, Healing Touch, Mass Heal, Prayer of Healing and Regenerate now restore real HP, in combat and out, and the DM is told exactly how much each target regained. Before, a cleric's heal spent Focus and healed nothing. Mass Heal reaches every ally in the fight, or every party member where you stand. Prayer of Healing is for between fights, up to six people. A healed ally who was dying gets back up.

Healing potions, salves and poultices heal when you drink or apply them, on yourself or on an ally. In a fight that takes your turn. Before, using one spent it for nothing. Goodberry fills your pack with five berries that heal 1 HP each.

Regenerate keeps working after its first surge: 1 HP at the start of each of the target's turns. When the fight ends, the rest of the hour's healing lands at once. A character Regenerate is still healing survives a retreat or defeat that would otherwise kill them.

Orenthel's followers mend as they mend others. Dawn's Resilience gives the healer 2 HP for each other creature they heal, with a spell or an item.

Release steps: none.

## 0.53.0

The Still waits in the deep Ashmark, beyond the Corrupted Front. It does not fight until someone harms what holds it there. Six hidden anchors bind it, and a Perception or Arcana check at DC 18 finds one. Strike an anchor, hit or miss, and the Still answers with Rejection, a burst from that anchor that divine, radiant, fire and thunder magic can break through. It falls when the last anchor breaks.

Walking into the Still charms you. A charmed traveller cannot leave, and a party that would take one out refuses to move until that member is free. Every in-zone hour brings another save to break the charm. Hours do not pass during combat. A day spent charmed starts to drain the traveller, and a drain that empties an attribute is a character's death, handled like any other.

Locations can now carry a recommended level. The DM warns a party heading somewhere well above its level: the Corrupted Front is recommended at 14 and the Still at 18.

Release steps: none.

Twelve patron synergies now apply in combat:
- A Zhael rogue or mage crits on a natural 19 as well as a 20, including when Fate's Thread rerolls the d20 to a 19.
- A critical hit from a Thyra warrior or skirmisher adds 1d4 lightning.
- Kaelen warriors, guardians and skirmishers who have Extra Attack add 1d4 to every weapon hit.
- A Veythar mage, artificer or seeker's arcane cantrips roll two extra damage dice in any Resonance state, and four in Overreach.
- A Mortaen mage gains +1 on spell attacks against undead. No current creature is undead, so this waits for undead content.
- A Mortaen cleric's Sacred Flame deals necrotic damage instead of radiant. A Veilrender absorbs it like any other non-radiant spell.

In multiplayer, each player's own patron and archetype decide their bonuses. Fixed: a resisted hit can no longer heal its target.

Release steps: none.

## 0.52.0

Damage spells now hurt what they hit: outside the Choir, a mage's spells used to report damage that never landed. Area spells such as Fireball and the cone of Corruption Wave hit everyone in their shape, and a save spell asks each target for its own save.

Hollow creatures fight by their bestiary rules. They resist, ignore or take extra damage by type, and poison does nothing to any of them. Every Tier 1-2 Hollow creature has an encounter the DM can start. Adult mawlings hunt in packs. The Hollowed Knight gets back up at 1 HP, attacks with two corrupted blades, commands its mawlings, and a critical hit from it can leave a hero Hollowed. The Veilrender regenerates unless radiant light or a Veil Ward stops it, corrodes everything living that stands in its field, and feeds on any spell that is not radiant. The Ashmark's Corrupted Front, northwest of the Greyvale wilds, is where the Veilrender waits.

New characters start with their archetype's standard attribute spread. Levelling up raises attributes along the archetype's recommended path, and the player can ask the DM to move those points until their next long rest. Rogues land Sneak Attack once a turn when they have advantage or an ally beside the target. Melee attackers close the distance before they swing.

Zhael's Fate's Thread can now reroll the new saves too: the Knight's critical-hit save, Unholy Fortitude, save spells, and the Veilrender's field. A Worthy Foe pays its Stamina only when it truly falls, not when Unholy Fortitude stands it back up.

Release steps: none.

## 0.51.2

Scheduled super tests now check develop in a dedicated clone on the test host, with their own Docker project and port offset. Each run tears its Docker stack down when it ends, pass or fail, so an idle super stack no longer holds host ports between runs.

Release steps:

- After merge, stop any running old super job on each former host. In `$HOME/.xp/super/divineruin`, run `bash scripts/teardown-worktree.sh`. Then run `git worktree remove "$HOME/.xp/super/divineruin"` from the host repository that registered it. Both commands are unpaid and write no production data. Leave a dirty worktree in place for inspection.
- After merge, run `bash scripts/super-test-install.sh` from the checkout on the mini. This is unpaid and writes no production data. The runner defaults to `$HOME/.xp/super/divineruin-super` and port offset 9000.

## 0.51.1

The XP workflow's sprint-wide reviewer (angle-reviewer) now runs on Claude Opus 5.5. The Haiku security triage still decides whether the security angle runs.

Release steps: none.

## 0.51.0

Four more god abilities now work in play. Kaelen's Battle Cry gives every ally in the fight +1d4 to attack rolls for two rounds. Kaelen's Judgment names a Worthy Foe: every attack on it has advantage for the fight, and defeating it restores half the follower's Stamina. Orenthel's Beacon gives each Hollow creature disadvantage on its first attack against the follower in a fight. Orenthel's Restoration Surge removes Poisoned, Blinded, Frightened or stage-1 Hollowed from an ally, at no Focus cost. Stamina restored earlier in a combat round is no longer lost when a later ability's cost is paid.

Release steps: none.

## 0.50.5

Fixes a creation test left expecting the old 12/17 starting HP for a Kaelen warrior.

Release steps: none.

## 0.50.4

A new Kaelen follower now starts at full HP, including Warrior's Endurance (17/17 instead of 12/17).

Release steps: none.

## 0.50.3

Proof's agent test sandboxes now reuse the checkout's agent virtualenv when it already matches the tree's lock, instead of building a cold one per sandbox; a tree with a different lock still gets its own fresh venv, and the shared one is never modified. A full sprint run on the Intel Mac dropped from 63 to 19 minutes. Two test races that the faster run exposed are fixed: the Choir refusal guard no longer counts the startup `session_init` as a gameplay effect, and the Leave summary spec pauses the browser clock at the browser's own time.

Release steps: run `uv sync --project apps/agent --frozen` in each checkout so its venv matches the lock and can be shared.

## 0.50.2

The XP workflow's fixer and slate-reviewer now run on GPT-6.2 Sol, as a trial.

Release steps: none.

Fixes a broken comment line in the XP workflow config.

Release steps: none.

## 0.50.1

The XP workflow's code-writing agent (executor) now defaults to GPT-6.2 Sol.

Release steps: none.

## 0.50.0

Zhael's followers can bend fate. Fate's Thread lets a follower force a reroll after any check, attack, saving throw or death save they or an ally makes, then choose which result stands; the outcome waits until they decide. Lucky turns a follower's own natural 1 into a 20, or a 20 into a 1. Initiative, shoves and grapples, reaction contests, crafting experiments, Echo rolls and free-form dice are outside fate's reach.

Mortaen's followers sense the dying: Death's Awareness names the creatures and party members nearby at a quarter health or less. Nythera's followers keep their bearings: Horizon Sense reports the hours traveled since their last long rest and the nearest place they have never visited, counted in travel legs.

Veythar's followers roll saves against the Hollowed condition with advantage (Scholar's Ward), and Kaelen's followers have 5 more maximum HP (Warrior's Endurance).

Release steps: none.

## 0.49.3

Housekeeping: the shared patron validator test fixture now carries Veythar's current Natural cantrip synergy text, matching the game content. No gameplay change.

Release steps: none.

## 0.49.2

Thyra's Natural synergy for Druids, Beastcallers and Wardens now works away from the wild. Outside natural terrain, Nature's Pulse gives them +2 on Perception and Survival checks. In natural terrain it still gives advantage, and the two never stack.

Release steps: none.

## 0.49.1

Fixed: an Unbound player whose patron was stored as empty, rather than "none", made the twenty-minute deed judgment fail, which stopped that session's background loop. Such players are now judged as Unbound and earn autonomy normally. A patron id that names no god still fails loudly.

Release steps: none.

## 0.49.0

The Unbound Path now has its own progression. An Unbound player builds autonomy by acting alone:
- winning a fight with no ally present (+4);
- succeeding on a check alone (+1);
- choosing to push their own Resonance with Raw Channeling (+2).

Every twenty minutes of play the DM judges these deeds, each counted once, and tells the player when they reach a new tier. Tiers are milestones and are never lost.

- **Self-Reliant** (from the start): choose one saving throw to become proficient in. It applies at once, even mid-fight.
- **Self-Forged** (40 autonomy): Divine Immunity. Once per long rest, the player can shrug off a divine ability, narrated by the DM.
- **Sovereign** (75 autonomy): Veil Mastery. Once per session, a Hollow Echo becomes "Nothing stirs".

Rule change: Veil Mastery used to be every Unbound player's starting gift. Now it is the Sovereign reward, as the design intends.

Asking the DM about your patron as an Unbound player now reports your autonomy, your tier and which rewards are ready.

Release steps: none.

## 0.48.2

The agent test tooling moves to pytest 9.2.0 and pytest-bdd 9.0.1. One pytest run that mixes acceptance and regular test files no longer loses the acceptance fixtures. Nothing players see changes.

Release steps: none. After pulling, run `uv sync --project apps/agent --frozen` in each local checkout.

## 0.48.1

Move the patron query into a dedicated module to make future patron updates easier to maintain.

Release steps: none.

## 0.48.0

Every archetype now has a synergy with every patron: 180 pairings, each Natural, Divine or Unexpected. Natural pairings fit the god's domain and give the largest mechanical bonus. Divine pairings give a moderate one. Unexpected pairings give a small, unusual edge, often something only that character notices. A player can ask the DM about their synergy, and the DM can look it up.

Twelve synergy effects now work in play:
- Kaelen's Iron Resolve triggers below 40% health, instead of 25%, for Warriors, Guardians and Skirmishers.
- Aelora's Artificers get +2 Bond with two allies near.
- Syrath's followers cast hidden for one less Resonance.
- Nythera's Seekers and Spies get +3 to Investigation and Perception at a place they haven't stayed before, including when searching for the Choir's sound.
- Nythera's Druids and Beastcallers get +1 to Animal Handling.

Synergies that change combat rolls, or that depend on what a check is for, are described by the DM but don't change the numbers yet.

Unbound players get +1 on every skill check when no companion or other player is with them.

Some design-doc synergy numbers were rebalanced so Natural is always the largest bonus. Valdris's Paladin bonus rises to +2. Several Unexpected and Divine bonuses drop to +1, and Thyra's Unexpected critical bonus drops to +1d4.

Release steps: none.

## 0.47.2

Native backend acceptance on iOS owns its API server, Metro and temporary sign-in enrollment, cleaning up after each run.

Release steps: none.

## 0.47.1

A test now covers the HUD inventory showing tainted and clean stacks of the same material as separate rows, each with its own quantity, in the phone-sized web build. Nothing players see changes.

Release steps: none.

## 0.47.0

Patron tier abilities are in play. A follower at Acknowledged, Devoted or Exalted favor can now ask the DM to use the seven abilities the DM resolves by narration: Veythar's Lorekeeper's Library, Syrath's Whisper Network and Veilwatcher's Eye, Mortaen's Speak with Dead, Nythera's Charted Course, Valdris's Discern Lies and Zhael's Prophecy Fragment. Valdris's Layer 1 gift, Weight of Truth, works the same way. Each use is spent and comes back on its authored rest or, for once-per-session abilities, at the next session. Abilities lock when favor drops below their tier and come back, with the same spent state, when it climbs again. The other 23 tier abilities are listed as not yet in play.

Rule change: a long rest now also restores abilities and gifts that recharge on a short rest. This includes Veythar's Lorekeeper's Insight and Syrath's Shadow Veil, which before came back only on a short rest.

The character sheet lists the follower's patron abilities as ready, spent or locked, and the favor bar stays current. A player who joins someone else's session now gets their own sheet and favor bar right away, and a reconnect refreshes them. Session start data is sent only to its own player.

Under the hood, spell_casting.py is split into smaller modules with no behavior change.

Release steps:
- Apply migration 065_patron_revision.sql (adds players.patron_revision and its update trigger) with the normal migrate step before deploying the agent and server. Free; it writes the production schema.

## 0.46.0

In multiplayer, every player now hears their own god. When a guest's favor crosses a tier, the guest's patron whispers to them by name, and a guest whose favor drops hears that god's displeasure once a session, as the host always has. When two players cross at once, both whispers play in turn. A player who leaves before their whisper plays hears nothing, and their whisper is not counted as delivered.

Release steps: none.

## 0.45.2

The test runner is pinned to proof v0.34.1. Before the fix, staged runs (every free patch's acceptance and every commit hook) read every input file through git for every task, so setup on a staged sprint run took 25 minutes or more. Setup now takes about 24 seconds. There is no player-facing change.

Release steps: none.

## 0.45.1

Split spell casting into smaller modules while preserving casting behavior.

Release steps: none.

## 0.45.0

Crafting now counts toward your patron's favor. When a craft finishes, even with a flaw, the crafter records a crafted-item deed. Aelora, the Hearthkeeper, values that deed, so her followers gain favor at their next twenty-minute judgment in play. A failed craft records nothing.

Release steps: none.

## 0.44.0

Your patron now notices what you do in play. Winning a fight with every enemy down, fleeing, talking a fight down, slipping past on a stealth check and uncovering lore on a knowledge check are recorded as deeds. Every twenty minutes of play, your patron judges them. A deed your god values raises favor, a deed against its values lowers it, and another god's deed is ignored. Each kind of deed counts once per twenty minutes, so repeating it earns nothing more, and a deed the DM has already rewarded is not paid again. Deeds left unjudged when a session ends are judged early in the next one. When favor moves, the DM hears about it and your favor bar updates.

Release steps: none.

## 0.43.0 — 2026-11-17

- The Greyvale arc plays to its end. Finding the journal fragment puts it in the inventory, even when the item was found before its stage came up.
- The ruins have a fight tuned for a level-2 player: a pair of young mawlings, a new tier-1 Hollow creature. Winning it opens the way on.
- The Veil fragment from session 1 opens the sealed inner door. Any party member holding it lets the party through, so a warrior is no longer locked out by an Arcana check.
- Walking into the inner chamber reveals the sealed artifact, with no roll to miss.
- Keeping the artifact secret or showing the companion is a decision the DM records once. Its effects apply in the same transaction and are remembered. Millhaven's defence choice uses the same path, and an option effect that does not parse is refused.
- Bringing the find to Emris closes the arc. The closing beat is spoken, and the player's own patron whispers; an Unbound player hears none. Effects that nothing consumed were removed.
- Veythar followers can reroll a failed knowledge check once, and Syrath followers can vanish for a round in combat. Each gift returns after a short rest.

## 0.42.1 — 2026-11-17

- Proof generation no longer fails in a checkout that holds a Git-ignored virtualenv (such as `scripts/audio/.venv-sa3`). In a Git checkout the import graph lists only tracked and unignored files; Proof's sandbox keeps scanning its tracked tree.

## 0.42.0 — 2026-11-16

- An edit anywhere reruns at most a handful of expensive tests. Across every tracked file outside the lockfiles, manifests, toolchain versions and acceptance-stack scripts, the files whose edit reruns more than 20 acceptance or e2e tasks fell from 829 to 11, and the mean per file fell from 19.5 to 4.7. `python3 scripts/proof_key_breadth.py` reads it in about 20 seconds without running a test, and `--limit <glob> <n>` fails naming any file over a limit. It replaces `scripts/proof_selection_probe.py`.
- Test harness modules, conftests and provider helpers key one representative test per family. A feature file, fixture or WAV keys the tests that name it.
- An agent module keys its direct importers when there are at most 10, otherwise one representative per reaching family; below the threshold every reaching test is keyed, its own family included.
- Content keys the tests whose behavior loads it, including a test's own SQL reads of a seeded table, or representatives. Migrations and the seed script stay within 20.
- Acceptance tests that launch subprocesses key what they actually launch (Proof-resolved TypeScript closures and named scripts) instead of whole directories, and media keys the tests that read it. An unclassified subprocess launch or a named reader that reaches no test fails generation.

## 0.41.0 — 2026-11-16

- Sign-in is invite-only. An email must be on the allowlist (`bun run allow <email>`, `--remove` to revoke) to receive or use a code; anyone else is told the playtest is invite-only, and no account is created. The script prints which database it wrote to.
- One DM per player. Starting a session while another is live closes the old room first, so its DM saves the summary; nobody can join or invite into a room they don't own. A DM that fails to join returns an error with a retry instead of an empty room.
- Re-entering never speaks a stale recap. A new session waits up to 15 s for the previous one's summary; if it failed or never arrived, the DM greets the player without a recap. A dispatch superseded while waiting steps aside quietly.
- Leave shows the session summary. A solo player's Leave ends the session and the summary screen appears; in a party, the leaver departs with their own summary and a guest becomes host if needed. Leave during creation or onboarding returns home at once. If no summary arrives within 15 s, the app goes home anyway.
- A session is capped at 60 minutes, with a steer toward a resting point at 55. After 5 minutes of player silence, companion chatter and hints stop and the DM checks in once; at 10 minutes the session ends with its summary saved.
- Rate limits live in Valkey and hold across server instances. Signed-in requests count per player; others count per client IP, read from `X-Forwarded-For` behind the HTTPS proxy when `TRUSTED_PROXY_HOPS` is set. A broken limit store fails the request rather than letting it through.
- The native iOS check picks a general iOS runtime and a phone with a Home gesture, not Xcode 27.2's foldable-only runtime.

## 0.40.0 — 2026-11-16

- PR CI runs only the two lint jobs. Tests are proven locally by Proof: a free patch's land runs `scripts/free-acceptance.sh`, which runs Proof's `land` set and then its `sprint` set on the trial-merged tree with the sprint hook's environment.
- A fresh, cache-free `super` run of every declared task runs on this Mac at 02:00 on Tuesday, Thursday and Saturday (`scripts/super-test.sh`, installed by `scripts/super-test-install.sh`). It tests `origin/main` in its own worktree and raises a macOS notification on any red.
- Edits select fewer tests. Docs key no task. A widely imported agent module keys about two representative acceptance tests per family instead of every importer, and a content file keys the tests that declare they read it (`scripts/proof-families.json`). The seed script and migrations also key the tests that name them. Across five probe edits the changed task keys fell from 468 to 117 (`scripts/proof_selection_probe.py`).
- The unused CI service-database mode is gone from the DB lifecycle helpers.

## 0.39.0 — 2026-11-16

- The game runs as containers. `deploy/compose.yml` runs the server, the DM agent and the async worker, plus a one-shot migrate-and-seed job, from three images (`deploy/*.Dockerfile`). The images run as a non-root user and carry no `.env`, tests or mobile sources. `scripts/deploy-up.sh` is the operator's entry point, and `scripts/deploy-smoke.sh` checks the built images locally before a deploy. Nothing in this release creates a cloud resource.
- `GET /api/health` returns 200 when Postgres and Valkey both answer, and 503 naming whichever did not, within a bounded deadline.
- Every deploy migrates and seeds before any serving container is replaced. A failed migration or malformed content stops the deploy with the old containers untouched. Production seeding skips the `player_1` fixture, refuses if fixture rows already exist, validates rows with both the Python and TypeScript catalog parsers before committing, and clears the content caches so the new content is served without restarting the server.
- Narration audio and portraits live under one generated-media directory, set by one variable that all three processes read and backed by one named volume. They survive a container restart and are served by the server whichever container wrote them. The bundled prologue and tracked images still load on a fresh volume.
- A production server, agent or worker refuses to start half-configured and names every missing variable. The mock email transport is refused in production, so `RESEND_API_KEY` is required. `deploy/env.production.example` lists what each service needs, and `.env.example` is complete.
- An unhandled error in the server, agent or worker leaves one JSON line on stderr with the service, time, message and stack, and no tokens, emails or player speech. Compose keeps bounded, rotated logs per service.
- The iOS app can be built for TestFlight against a named server with an EAS profile.

## 0.38.1 — 2026-11-16

- The fast Python lane seeds its dev database after migrating it, so a change to `content/*.json` is tested against matching data at story land instead of the previous seed. The fixture players in `content/players.json` are reset on each run.
- `scripts/teardown-worktree.sh --sweep` works on a machine that also runs unrelated Docker Compose projects. It skips a project with no divineruin ownership labels and still refuses on partial, mixed or malformed ownership.

## 0.38.0 — 2026-11-16

- Session one is a complete episode. A new player answers two questions, meets a companion, fights once, is handed a mystery and a reason to go north, and finds a message from their god waiting afterward.
- Character creation asks for a calling and a name. The first-share roster is four archetypes (warrior, mage, rogue, cleric), three races (human, elari, vaelti) and four patrons (Kaelen, Veythar, Syrath, Aelora). Race defaults to human and the patron follows the archetype; a player who names a race or patron from the roster gets it. The full catalogs are untouched, so the roster widens by editing one list.
- Onboarding is three beats in the market square and ends when the companion has been met. The DM can no longer move the player during onboarding, so play always begins in the square. The companions' `onboarding_suggestion` field is removed from the content and from the Python and TypeScript loaders.
- The wounded rider now arrives for every new player, once, when play begins. He is carrying a wrapped stone shard out of the Greyvale; in the new guild infirmary the sound thins around it and one shadeling condenses. The scene could not fire before: it required a player with no companion, and it listened for a location change that the onboarding handoff never makes.
- When that fight ends, by victory, defeat, flight or de-escalation, the engine gives the player the Veil Fragment and starts "The Greyvale Anomaly". The DM no longer has to decide to start the quest. It happens once, inside the combat-end transaction, and two sessions ending the same fight cannot grant it twice.
- The first fight is one shadeling. Across 20 fixed seeds a level-1 warrior, mage, rogue and cleric with their companion win 20, 19, 19 and 20 fights. Session one pays 25 XP, so the player reaches Millhaven at level 1.
- A patron whisper is generated for the catch-up feed after the first episode, even at zero favor, and only once. This spends one background narration and one voice render per new player. The favor-25 whisper trigger is unchanged.
- Companion hints during the rider scene reach a silent player before any quest is active.
- Fixed: a reconnect could fail its cleanup because a speech handle was scheduled as a task (#625), and proactive speech during a combat handoff could stop all later background hints (#626).
- Three unread entries are removed from `content/events.json` (`market_disruption`, `normalcy_market_task`, `companion_introduction`).
- `docs/milestones/13_first_share.md` lists every step to a friends playtest and `docs/milestones/audit/first-share.md` records the evidence behind them.

## 0.37.0 — 2026-11-15

- The Millhaven leg of the Greyvale arc no longer depends on the DM deciding to advance the quest. Arriving in Millhaven, by walking or by travel, completes "The Road North"; winning the Hollow patrol fight completes "First Blood", whether combat ends through the DM's tool or automatically. Rewards are paid once and roll back with the combat end if anything fails.
- The DM's prompt states what finishes each active quest stage: the encounter to start for a fight, the facts and sources for an investigation, and the exact `update_quest` call for stages the engine does not advance. The unread stage `hints` arrays are removed from `content/quests.json` and the shared TypeScript quest entity; scene-beat companion hints are unchanged.
- The Millhaven patrol is retuned for a level-1 character with a companion: one shadeling and one minion shadeling, no mawling. Across 20 fixed seeds a warrior, mage, rogue and cleric win 20, 17, 17 and 20 fights using only basic attacks. The mawling waits for the ruins.
- Every authored location can be walked to from the Accord market square and every exit has a way back. Five exits were missing, including the ones into Emris's study and Yanna's farmhouse and the road north out of the square. A content check fails if either property breaks.
- Players can rest. The DM's new `rest` tool restores Stamina fully and Focus to half on a short rest, and HP, Stamina and Focus on a long rest, which also records the settlement as the player's anchor. Either rest resets Resonance. It refuses in combat and where the location is not safe, and restores each co-located party member from their own pools.
- A lost fight no longer crashes resurrection with a missing player id.
- New characters are created with their archetype's Focus and Stamina pools. Creation had written neither, so every spell or ability with a cost was refused; migration 063 backfills existing characters without touching pools already spent.
- A long rest restores HP only up to the ceiling left by permanent death penalties.
- The per-player character snapshot sent after a rest goes only to that player, not to everyone in the room.

## 0.36.1 — 2026-11-06

- CI's Python lanes install ffmpeg from a pinned, sha256-checked static build (BtbN month-end 2026-10-31, LGPL 8.1) that is cached between runs, instead of through apt. The Azure apt mirror had stalled that step to the 20-minute job timeout twice in one day. The step is capped at 5 minutes.

## 0.36.0 — 2026-11-06

- Every patron now has its Layer 2 Resonance modifier and its three favor tiers (Acknowledged, Devoted, Exalted) in `content/gods.json`. The Python loader and a new shared TypeScript god entity validate them against one fixture corpus and fail loudly on a bad profile.
- A caster's patron changes their magic. Kaelen's combat spells generate 1 less Resonance. Thyra's generate less on natural ground. Syrath's generate 2 less while hidden. Orenthel's healing generates none. Valdris's are halved against a creature that wronged the party. Mortaen's generate none on a target at 0 HP. Nythera's generate 1 less in a place the caster has never been. No reduction goes below 0. Veythar's arcane casters roll 2 Flickering bonus dice instead of 1. Aelora's spells ignore Veil Ward penalties. At Resonance 9+, a Zhael follower hears two Hollow Echo results and picks one aloud.
- Hiding and grievances are real state. A successful Stealth check hides the player until they cast, attack or fail a Stealth check the DM calls when a watcher might notice. Combat records who struck first, and the DM can mark a broken promise or an injustice with `update_npc_disposition`.
- Thyra's Nature's Pulse is live: advantage on Perception and Survival in natural terrain for every check, discovery, gathering, travel and Choir-search roll. The DM is also cued to narrate ecosystem health without a check.
- A favor loss now whispers only when it drops the player's tier; smaller losses stay silent. Neglect decay is still narrated at session start and on join.
- The Unbound Path works. The DM can tell an Unbound player their exact Resonance. Once per encounter they can push it up by 3 through `activate`, and once per session Veil Mastery turns a Hollow Echo into "Nothing stirs".
- Phase 8 M8.1: 3 open acceptance criteria (was 9). The alignment heartbeat is deferred to its own sprint.

## 0.35.0 — 2026-11-06

- Harvesting follows the bestiary's skill table. Every gated drop names one material kind, and each kind needs exactly one skill and tier (pelts and meat Survival: Trained; glands, venom and rare gems Survival: Expert; construct parts Crafting: Trained; Hollow residue Crafting: Expert; magical components Arcana: Trained; Named fragments and Veil shards Arcana: Expert). A catalog test fails on any drop whose gate disagrees with its kind. cave_gemstone moves to Survival: Expert, named_fragment to Arcana: Expert, and woven_void_fragment to tier 2. Migration 062 turns salvageable_weapon into equipment.
- Every loot drop either appears in a recipe or is marked `crafting_use: "trade"` for later sell values; no drop is both.
- Dispel Corruption purifies a whole tainted stack. The caster names the owner and the item, Focus is spent as for any cast, and the units move to the clean stack in one transaction. Corruption-saturated stone refuses before Focus is spent.
- Artificers can purify tainted units as a timed activity: `begin_activity(kind="purification")` takes the units into escrow at once, and after three skill-practice cycles the worker returns them clean, exactly once even if resolution replays.
- Every creature names its habitat in a required `terrains` list, in Python and TypeScript. Hollow creatures list every terrain for now.
- `build_encounter` composes encounters from the creature catalog by tier, region and terrain. The budget scales with party size and each companion's own HP factor (Sable 0.50, the others 0.75). A mixed-level party uses its mean level. Expected damage per round follows each player's level, so fights fit their difficulty's round window: standard 3–5, tough 4–6, boss 5–7. A request that cannot fit raises a named error. Known gap: player spell and ability damage is not yet applied by the combat engine (debt 6d3b1d6a), so generated fights run longer than certified until it is.
- The DM can start a generated encounter with `enter_mode(mode="combat")` and a difficulty instead of an encounter id, and can look creatures up with `query_info(kind="creature")`. GPT-6 Luna accepted all five changed tool sets in strict mode.
- Phase 7 M7.4 is complete: 0 open acceptance criteria (was 8).

## 0.34.0 — 2026-11-04

- Every location now appears on the HUD map. Seven locations had no map node (Training Hall, Grimjaw's Forge, Grimjaw's Quarters, the Old-Growth Grove, Keldaran Southern Pass, the Tidal Shore and the Reed Marsh), so the map panel silently left them and their routes off. A test now fails when a location has no node, and the location-authoring guide lists it.
- Combat loot honours skill gates. `generate_loot` replaces `derive_role_loot`. A drop whose `requires` the party cannot meet never appears; it is not a failed roll. The gate uses the best tier per skill among the players who fought, so one player's Crafting and another's Arcana can unlock a drop together. A drop authored at chance 1 always drops, even from a Minion, and dice quantities still roll.
- Hollow loot is tainted. Migration 061 keys `player_inventory` by `(player_id, item_id, tainted)`, so tainted and clean units of an item are separate stacks. Drops from a `hollow_residue` loot table land tainted, and other drops land clean. A craft whose recipe does not allow tainted materials never spends tainted units; one that does spends them first. The Python and HTTP inventory snapshots and the mobile inventory panel keep the two stacks apart. Native HUD verification is deferred: Xcode 26.3 cannot build Expo 57 on the Intel Mac.
- The `agent-db` proof provider applies pending migrations to the checkout's dev database, so a story that adds a migration no longer fails land.
- Phase 7 M7.4: 8 open acceptance criteria (was 11).

## 0.33.0 — 2026-11-03

- Playwright runs as proof tasks in the sprint set: `e2e:chromium`, `e2e:web`, `e2e:web-lighthouse` and `e2e:home-character`, which is the representative for `packages/shared` edits. A web-only edit skips the mobile app tests and a mobile-only edit skips the web tests; editing a spec runs only its task. The e2e tasks share one lane because they bind fixed ports. Each keeps Playwright's 4 workers and runs beside acceptance at every core.
- The sprint hook calls only `proof run --set sprint`. A fresh run of all 100 tasks (636 acceptance cases, 88 Playwright tests) took 354 s, about the time acceptance alone took before, against 347 s plus a separate 133 s Playwright run. A red e2e task keeps its log, screenshot, video and trace.
- The four acceptance tests proof could not trace (dynamic imports) no longer run on every change: they key on the agent sources, including the `*_agent.py` modules the verb registry discovers.
- Proof v0.33.2. The milestone "Run only the tests an edit could break" reaches distance 0.

## 0.32.0 — 2026-11-03

- The hooks run proof's selection, not whole lanes. Commit runs staged lint, `proof lint`, then only the commit-set tasks the staged files can break; a repeat commit finds them PROVEN, and a Markdown-only commit runs none. Story land runs the commit and land sets on the merged tree, reusing what the branch proved: a repeat land took 3 s instead of 171 s. Sprint close runs the selected acceptance tasks next to Playwright. `bun run test:all`, `test:python` and `test:acceptance` stay as manual full lanes, and PR CI still runs everything.
- Proof v0.33.0 runs every core; no hook passes `--jobs`. The DB-backed Bun tasks clone a seeded template from one provider Postgres and Valkey.
- The two slowest acceptance files run as several tasks (choir capstone in 3, terrain commands in 3), so a fresh full acceptance run took 347 s, down from 456 s. The generator refuses splits that would leave a test in no part.
- The milestone Measure also counts the hooks that call proof.

## 0.31.2 — 2026-11-03

- `proof` (v0.32.0) also declares the Python tests: `agent-pytest` (the unit lane, in `land`) and one `agent-acceptance:<file>` task per deterministic acceptance file (in `sprint`), generated by `scripts/generate-proof-declarations.py`. An edit reruns the tests that import the changed file directly. A shared module reruns at most three representative tests that import it, and lint and the unit lane cover the rest. An edit to migrations, the seed or the provider reruns everything.
- Proof runs tasks on every core by default; nothing passes `--jobs`. The full acceptance set (92 tasks, 636 cases) took about 6.5 min at 16 jobs on a loaded host, against 618 s for the old serial lane and 1315 s for one-at-a-time proof tasks. The slowest file, `test_choir_capstone` at about 4 min, sets the floor.
- One proof run starts one Postgres (seeded template, cloned per task) and one Valkey (a database per task), and reuses the checkout's LiveKit. Plain `pytest` keeps its own containers.
- The provider refuses to start when the seed imports a module missing from `proof.yaml`'s `seeded-data`, so the shared template cannot change without rerunning every task.

## 0.31.1 — 2026-11-02

- `proof` (v0.27.0) declares the ten Bun test targets: the six packages plus the four DB and Redis server tests as their own tasks. `bunx proof run --set commit` runs only the tasks whose test imports or declared reads changed, and `proof plan` shows the rest PROVEN. Hooks keep their current tiers for now.
- The shared portrait checks test that the files exist instead of asking Git, so they pass in a sandbox without a repository.

## 0.31.0 — 2026-10-13

- Each check runs once, in the cheapest tier that catches it, with measured costs in `.xp/system.md`. Push now only scans outgoing commits for secrets (about 0.1 s, no services). Story land keeps the fast lane, and sprint close runs acceptance and Playwright. PR CI owns full lint and all suites, so free patches lose no coverage; Python and acceptance run as parallel jobs, and acceptance refuses to skip when Docker is missing.
- Acceptance cases that need a fresh database share one Postgres server, each with its own unseeded database: Postgres now starts 3 times per full run instead of 11.
- The nightly test tier is gone; constraints 2 and 13 name commit, story land, push, sprint close and PR CI.
- Meta-tests left the regular runs (tests of hooks, gates, dev tools and the doc indexer). Test code is now 1.87x source, under the 2x bar. Floors that prove a product guard inspected something stay.
- `REMAINING.md` matches the phase docs (331/538) and the content and code it describes.

## 0.30.0 — 2026-10-11

- Elite and Boss Mawlings attack Claw, Dissolution Maw, Claw. The per-role sequence is authored on the catalog row, and both validators reject unknown role keys and unresolvable attack references. Standard Mawlings keep Claw then Dissolution Maw.
- A melee hit from within 5 ft on a Fallen character adds two death-save failures. Ranged hits, save damage and the Dissolution Field tick still add one. A queued strike continues onto a target who fell earlier in the same phase; only damage reaches a Fallen ally, so a hostile mark aimed at one is wasted.
- Story land runs the fast lane (`bun run test:all`) on the merged tree before the merge commits, and keeps the full output in `flake-artifacts/last-pre-merge-commit.log`. Acceptance stays at sprint close.
- `probe_strict_limits.py --provider openai-luna --agent <name>` sends one strict-compile request for one agent with retries off. The combat agent's 9 tools were accepted strict.
- Split `combat_turn.py` into the tool shells and `combat_resolve_phase.py`, and move the down-target rules into `combat_down.py`, which breaks an import cycle through `combat_ability`.
- Source walks in the strict-budget and line-cap tests read tracked files only, ending an intermittent fast-lane failure under parallel runs. Meta-tests of test helpers were deleted; constraint 3 now keeps tests of tests, hooks and tools out of regular runs, and new constraint 13 makes wall clock a quality budget.

## 0.29.0 — 2026-10-11

- Every location carries a physical terrain from one closed ten-value list (Decisions 129–132), mirrored in Python and TypeScript. Seeding and server startup refuse a missing or unknown terrain, or one that does not fit the location's region type. The travel-difficulty field formerly named `terrain` is now `navigation`.
- Primal magic draws on the land: a cast generates its catalog Resonance scaled by the terrain's base (healthy wilds are the baseline), so ancient forest is gentler than a city. Per-spell terrain overrides and the stale "normal" default are gone.
- Korath's earth-anchored −1 primal Resonance applies only on earth or stone, not coast or wetland. The Druid's Veil Ward is refused off natural terrain and costs 3 Focus instead of 5 in ancient forest.
- Combat resolves its terrain once at the start and keeps it with the fight; casts and wards mid-combat never look the location up again. A combat at a location without terrain refuses to start.
- Four new wilderness locations give every terrain a real place: the Old-Growth Grove (Thornveld), Keldaran Southern Pass, the Tidal Shore and the Reed Marsh (Sunward Coast). `world_data_simulation.md` gains an "Authoring a Location" guide.
- Free test lanes can no longer bill a paid provider: an unapproved request to Anthropic, OpenAI, Deepgram or Inworld is refused and fails the test, even when the calling code swallows the error.
- The agent dev-command boot check allows a loaded four-core machine time to start.

## 0.28.0 — 2026-10-08

- Mawlings declare their authored Claw then Dissolution Maw multiattack as one declaration with per-strike targets. Each strike keeps its own held reaction window across pauses and reloads; an unavailable strike drains unresolved, with no retargeting. Minion Mawlings keep a single attack.
- Dissolution Maw applies its CON DC 13 held-item durability rider to a DM-selected, equipped player item, chosen from target-scoped inventory facts that include guests. Role DC modifiers apply, and companions are excluded. Both validators reject riders on save- or condition-resolved attacks.
- A living ally grappled by a living, able Mawling takes 1d6 necrotic Dissolution Field damage at its turn start, even when stunned, Fallen or omitted from declarations. Damage to a Fallen character now adds one automatic death-save failure.
- Reaction spends checkpoint in the same transaction as their resource debit, so a reload cannot re-spend them. The checkpoint save refuses to run without the combat-state lock.
- Split XP roles across model families: codex plans and executes, and Claude reviews plans and diffs.

## 0.27.0 — 2026-10-04

- Adopt the v1 development constraints: test production behavior once at the outermost useful boundary, retire duplicate unit coverage, and remove documentation wording checks and test meta-checks.
- Keep pushes service-free with local lint and Bun tests. Run the full suite at sprint close; free patches use focused acceptance and normal PR CI.
- Reduce tracked test lines from 177,625 to 160,505 and the test/source ratio from 2.2106× to 1.9991×. Preserve unique behavior checks while removing redundant tests, setup, and commentary.
- Make the live material-inventory acceptance check independent of Bun's compact diagnostic output.
