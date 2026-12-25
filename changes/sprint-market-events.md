Bump: minor

Trade in each region now reacts to what happens there. Bandits, sickness, a good harvest, a rich seam in the mines, a pilgrimage, a festival or a cut trade route can start at dawn, last for days and then ease off.

While one is live, the goods it touches cost more or less. A price never goes below half or above three times the usual, and that limit now includes a traveling merchant's surcharge. When there is a glut, merchants pay less for the same goods. A shortage does not raise what they pay. If a price moves while a player is deciding, the merchant makes a new offer and no money changes hands.

The Dungeon Master is given the cause, so a merchant can say why a price moved and a town can sound like it is in trouble. That has not been heard with the real voice model yet.

Shops refill at a merchant's first visit after dawn. That was already how the game worked, and it is now the recorded decision.

For authors, an economic event row carries its regions, chances, durations, price effects and spoken lines, and items carry economic tags.

Release steps:

1. On a local stack, run `bun run migrate && bun run seed` from the repository root before restarting anything. This applies migration 122, writes the local database and makes no paid calls.
2. In production, back up the database, then run the standard `deploy-up.sh` from the release checkout. It writes production and the media bucket, makes no paid provider calls, applies migration 122 and seeds before starting the services. Nothing is deployed today, so the first deploy also needs the 0.132.0 steps.
