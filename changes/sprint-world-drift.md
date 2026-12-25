Bump: minor

The world changes while you are away.

- Outdoors, the DM now knows what the sky is doing. Each surface region has its own weather for each season, everyone in a region shares it, and it changes when the time of day does. The DM no longer rolls or invents it. The Still keeps its own false spring. Weather has no effect on checks, prices or sound, and a forecast from Druidcraft or expert Nature is still made up.
- What an NPC feels about you fades back toward their usual manner when nothing renews it: one step every 28 real days for a major character, every 14 for a minor one. Grudges fade at the same rate. Any deed that earns a standing starts the clock again. Prices, secrets, mentors and social checks all follow the faded standing. Companions do not fade.
- The Hollow's hold on each region creeps over months, and world news can report when it passes a threshold. Greyvale reaches its first in about two months. Nothing in play reads the level yet, so combat, gear wear and resonance are unchanged.
- The world worker runs a third job, `corruption`. A month of missed ticks gives exactly the same level and reports as a month of running.

Release steps:

1. On a local stack, run `bun run seed` from the repository root, then restart the agent and the world worker. It writes the local database and makes no paid calls. This release adds no migration of its own.
2. In production, run the standard `deploy-up.sh` from the release checkout. It writes production and makes no paid provider calls. Afterwards, check that the `world` service logs `loop_running` with `gathering_respawn`, `market_events` and `corruption`. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.
