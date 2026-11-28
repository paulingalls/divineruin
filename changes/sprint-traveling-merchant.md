Bump: minor

Neris Cartwright, a traveling merchant, now visits Millhaven twice a week. She trades in the square from 06:00 to 20:00 Aethos time on visit days, and at least one day passes between her visits. Her cart is rolled fresh on each visit: the everyday basics, a half load of the general goods a town shop carries, and one or two exotic goods. Anything that sells out stays gone until her next visit. She charges 10% over the usual price and pays 10% less when she buys, she takes no consignments, and she always says when she's leaving.

Each visit brings one rare piece from her rotation, with a short story about where she found it, and no two visits in a row bring the same piece. City shops keep their own rare pieces. Players gathering intel on the Greyvale Anomaly or assessing Millhaven's defenses hear her road rumors and can buy her notes. Buying them doesn't advance the quest.

Merchant tests now cover every settlement size and personality cell, the buyback-limit edges and every consignment expiry path.

Release steps:
- After deploy and before the agent starts, reseed content (`SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py`, from the deployed release checkout) against the production database. It writes production and isn't paid. The reseed loads Neris, her itinerary with its feature rotation and rumors, and the new rumor items. No migration.
