Bump: patch

Python stamps each classed player's assigned companion. Voice, the worker, and REST use that stored identity.
Reassigning existing players after a companion catalog change requires a migration.

Release steps: on the deployment host, stop the REST server and async worker. With the new Python code and the production database and Valkey environment, run `SEED_PRODUCTION=1 bun run seed`. Restart the readers after the reseed succeeds.
