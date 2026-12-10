Bump: patch

Craft Blessing uses the same favor tier and whole-second duration bounds whether you start crafting by voice or through the app.

Release steps:

Run from the release checkout on the production host, using the private production environment file. Stop the current readers, then apply migrations and run the full production reseed. The reseed writes the projected tier for existing pledged characters. Start the new readers only after the migration and reseed succeed. These commands change production and make no paid provider calls.

```sh
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml stop server agent worker
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml up --build --exit-code-from migrate migrate
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml up -d --build server agent worker
```
