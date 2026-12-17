Bump: patch

The agent, the app, the REST server and content validation now share one list for each of these: Resonance states, Hollow Echo bands, music states, condition names and NPC dispositions. Character creation can play every music state the app supports. The combat HUD shows Temporary Hollowed with its own label and icon. Content naming an unknown condition or disposition is refused at the offending field. Spell training lists and admits the same spell sources by voice and through REST, because Python now stamps each player's admitted sources.

Release steps: run these in order on the deployment host, before the new server, agent and worker take traffic. This release has no migrations. None of these steps is paid, and the reseed writes production.

1. Stop the REST server, the agent workers and the async worker.
2. With the new Python code installed and the production database and Valkey environment loaded, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This stamps every existing player's admitted spell sources.
3. Restart the readers once the reseed succeeds.

The story notes list the same steps for each change. This order covers all of them.
