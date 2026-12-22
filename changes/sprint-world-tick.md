Bump: minor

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
