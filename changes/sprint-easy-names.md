Bump: minor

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
