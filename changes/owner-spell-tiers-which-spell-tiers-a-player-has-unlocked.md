Bump: minor

Spell training choices now use the same unlock rules as the Dungeon Master. Newly unlocked spells appear when a character levels up.

Release steps:

- From the repository root, after installing the new Python code, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`. This unpaid command writes production data and refreshes existing player spell tiers. Complete it before the new REST readers serve traffic and before starting agent workers. Restart any workers that started before the reseed.
