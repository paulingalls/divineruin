Bump: minor

When a player goes quiet, the game steps in gently, using the quest they're on. After about 18 seconds the DM redescribes the scene with a hint in it. Then the companion suggests something. Then the DM offers clear options. Last, the DM offers to read the quest journal, nearest and main-quest objectives first. Each step fires once per silence, and any word from the player starts over. Without a companion, the companion step is skipped and the DM steps in sooner. Every stage of all four quests now carries three spoken hints, from a nudge to a direct pointer.

A player can now turn the companion away at the first meeting. "Not right now" means the companion heads north on their own business, and the player will keep crossing paths with them in Millhaven and at the Greyvale ruins. "Leave me alone" means they're gone, until the player asks after them at the Accord guild hall, where someone has been asking about the player too. Either way, the player can invite them back, and a companion the player sought out remembers that it was the player's choice. A player who refused gets no companion errands, chatter or "show your companion" choices, in the voice session and in the app alike.

Release steps:
- After deploy and before the agent starts, reseed content (`SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, from the deployed release checkout) against the production database. It writes production and isn't paid. The reseed loads the quest-stage hints and the guild-hall line about the refused companion. No migration.
