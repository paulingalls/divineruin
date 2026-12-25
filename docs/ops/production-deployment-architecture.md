# Production Deployment Architecture

Status: **Decided** (2026-05-29). This is the canonical target for how Divine Ruin rolls out in production. Local infra (`docker-compose.yml`, `.env`, CI, e2e) is mapped to this target — see [Local → production mapping](#local--production-mapping).

## Summary

Divine Ruin deploys to **DigitalOcean, all-managed**: the two stateful backends (Postgres, Valkey) and the voice transport (LiveKit) are **managed services**, not containers we operate. The Bun/TS REST API and the Python voice agent, activity worker and world scheduler deploy as **containers**. Binary assets live in **DigitalOcean Spaces** (see [Asset storage](#asset-storage)).

The guiding principle is the Golden Rule **cost-conscious, low-ops**: for an MVP with 10–15 testers, managed Postgres/Valkey and LiveKit Cloud remove operational burden at a cost that the [cost model](../cost_model.md) absorbs. Self-hosting is a later optimization, not an MVP concern.

## Target architecture

```
        Mobile clients (Expo) ──WebRTC──► LiveKit Cloud ──► DM Agent container (Python)
                  │                                              │
                  └────────────HTTPS (REST)──► Server container (Bun/TS)
                                                   │             │
                              ┌────────────────────┴─────────────┴───────────┐
                              ▼                    ▼                          ▼
                     DO Managed Postgres   DO Managed Valkey          DO Spaces (assets)
```

| Component | Production form | Hosting | Notes |
|---|---|---|---|
| Mobile client | Expo app (EAS build) | App Store / Play Store | Connects to LiveKit Cloud (voice) + the server (REST). |
| Voice transport | **LiveKit Cloud** (managed) | LiveKit Cloud | Room mgmt, SFU, agent dispatch. Self-hosted `livekit-server` is used **only** for local acceptance tests, never prod. |
| DM agent | **Container** (Python, LiveKit Agents SDK) | DO App Platform / droplet | Scales with concurrent sessions. |
| REST API | **Container** (Bun/TS) | DO App Platform / droplet | Auth, async activities, push, settings. Stateless; horizontally scalable. |
| Activity worker | **Container** (Python, agent image) | Same stack as the agent | Resolves asynchronous activities. |
| World scheduler | **Container** (Python, agent image) | Same stack as the agent | Runs scheduled world jobs. A Postgres advisory lock admits one worker. |
| Postgres | **DO Managed Postgres** | DigitalOcean | Source of truth (JSONB entities + state). Daily backups + PITR via the managed offering. |
| Valkey | **DO Managed Valkey** | DigitalOcean | Session cache, voice registry, activity timers. |
| Binary assets | **DO Spaces** (S3-compatible) | DigitalOcean | Per the [object-storage migration](../ideas/object-storage-migration.md). |

## Local → production mapping

Local development mirrors this topology with **containerized stand-ins for the managed services** so no developer needs cloud credentials to work. Divine Ruin's local stack runs on **unique, project-dedicated ports** — Postgres `55432`, Valkey `56379` — so it never collides with a shared host Postgres/cache or other projects on the same machine. (story-017 reconciles `docker-compose.yml`, `.env.example`, CI, and e2e to these ports; the values below are the target this story delivers.)

| Concern | Local (dev) | Production |
|---|---|---|
| Postgres | `docker-compose` `dr-divineruin-postgres-1` on `127.0.0.1:55432` (offset per git worktree) | DO Managed Postgres (`DATABASE_URL` from the managed cluster). The world loop requires a direct Postgres connection because transaction-mode pooling cannot hold its session advisory lock. |
| Valkey | `docker-compose` `dr-divineruin-valkey-1` on `127.0.0.1:56379` (offset per git worktree) | DO Managed Valkey (`REDIS_URL` from the managed cluster) |
| LiveKit | self-hosted `livekit-server` container (acceptance tests only) | LiveKit Cloud (`LIVEKIT_URL=wss://<project>.livekit.cloud`) |
| Agent / Server / Workers | `bun` and `uv run` on the host, including `bun run dev:world` for the scheduler | containers on App Platform / droplet |
| Assets | rustfs container (per object-storage migration) | DO Spaces |
| Config | single root `.env` (Bun auto-loads; Python reads the same) | platform env/secrets (never a committed file) |

The only thing that changes between local and prod for the application code is **environment variables**. `apps/agent/db.py` and `apps/server/src/db.ts` read `DATABASE_URL` / `REDIS_URL` from the environment; the agent reads `LIVEKIT_*` in `apps/agent/agent.py`. Nothing hardcodes an endpoint, and there is no environment branching in app code.

## Environment & secrets

All runtime config flows through environment variables. `.env.example` covers local development; `deploy/env.production.example` lists migrate, server, agent, worker and world settings with consumers, requirements and defaults. Only operator-filled values have active blank assignments: optional and Compose-supplied variables stay commented because an empty env-file value overrides code defaults. Keep the filled file outside version control with restricted permissions, or use platform-managed secrets.

With `NODE_ENV=production`, the server validates configuration once before route imports or I/O. It reports every absent, empty or whitespace-only required value together: `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`, `INTERNAL_SECRET`, `CORS_ORIGIN`, `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `GEMINI_API_KEY`, `RESEND_API_KEY`, `MEDIA_DIR`, `MEDIA_BASE_URL`. It refuses `EMAIL_TRANSPORT=mock` even with a key. `MEDIA_DIR` must also be absolute and writable. `MEDIA_BASE_URL` must be an HTTP(S) prefix without credentials, a query or a fragment. The image start command forces production; development transport selection remains unchanged.

The agent validates voice/session dependencies eagerly; production agent and worker also validate their server, database, cache, internal secret, Anthropic and Inworld dependencies before registration or polling. World uses the same production environment and database/cache preflight, and validates the seeded world clock. All three Python services require a `content_releases` row. World introduces no new environment variable. `ANTHROPIC_API_KEY` remains required independently of `GAMEPLAY_LLM` for background work. The default gameplay provider is `openai-luna` (`OPENAI_API_KEY`); `anthropic` is the explicit rollback. Compose supplies `AGENT_ENV`, `SERVER_URL`, `MEDIA_DIR` and migrate's `SEED_PRODUCTION`. Mobile's `EXPO_PUBLIC_API_URL` is a separate build input.

## Deploy checklist

- Copy `deploy/env.production.example` to a private operator file, restrict it with `chmod 600`, and fill the active assignments. Leave optional/defaulted declarations commented unless intentionally overriding them.
- Provision the managed Postgres, Valkey and LiveKit services. Verify the Resend sender domain for `RESEND_FROM_EMAIL` (default `auth@divineruin.com`); provide a real `RESEND_API_KEY`.
- Set shell inputs and deploy: `DEPLOY_ENV_FILE=/absolute/private/production.env MEDIA_PUBLISH_ENV_FILE=/absolute/private/media-publish.env DEPLOY_HTTP_PORT=3001 COMPOSE_PROJECT_NAME=divineruin bash scripts/deploy-up.sh`. These four inputs control the deploy script/Compose interpolation. See [asset storage](#asset-storage) for the publisher file; putting them inside the operator env file has no effect. The port is loopback-bound. Expose it through the deployment's HTTPS proxy. The script stamps the migrate, server and agent images once with `git describe --tags --always --dirty` and passes the invoking `$(id -un)@$(hostname -s)` to migrate.
- Confirm server health and agent/worker startup. Check that world passes preflight, acquires the lock and logs `loop_running` with `gathering_respawn`, `market_events`, and `corruption`. See the [world tick runbook](world-tick.md). Build the mobile client with the public HTTPS `EXPO_PUBLIC_API_URL`.
- After migration, allow each friend with `bun --env-file=/absolute/private/production.env run allow 'Friend@Example.com'`; remove access to subsequent sign-ins with `bun --env-file=/absolute/private/production.env run allow --remove 'Friend@Example.com'`. The private operator file's `DATABASE_URL` selects production. Keep that file private.
- On the deployed stack, perform the first real sign-in: request a code, receive the actual Resend email, and successfully verify the code. Record the deployment date and result in the operator's deployment record. Local smoke uses placeholder keys and seeded verification codes; it does not send email or certify provider delivery.

## Migrations & seed on deploy

- **Schema:** `bun run scripts/migrate.ts` runs against the managed Postgres `DATABASE_URL` as a deploy step (before the new container takes traffic).
- **Build:** `RELEASE_VERSION=<version> uv run --project scripts python scripts/content_release.py build --out <file>` checks the selected pack and writes its version, hash, catalogs and remote media bytes. The migrate image builds `/app/content-release.json` with its image version.
- **Preview and apply.** Use the already deployed migrate image with the private environment file for the target world.

  ```sh
  export DEPLOY_ENV_FILE=/absolute/private/production.env MEDIA_PUBLISH_ENV_FILE=/absolute/private/media-publish.env COMPOSE_PROJECT_NAME=divineruin
  bash scripts/content-apply.sh --plan /absolute/private/candidate.json
  bash scripts/content-apply.sh /absolute/private/candidate.json
  ```

  The command refuses when the migrate image is missing or its engine version differs from a running service. It mounts the artifact read-only. Apply verifies every remote object before seeding. Both forms use the installed migrate image and leave serving containers running.

  The planner takes one read-only snapshot. `retired` marks a row that stays in the release with retirement rules. `removed` marks an eligible omission, and `refused` marks an omission blocked by retirement status, live DM sessions, player holdings or a foreign-key cascade. A cascade line counts the player rows PostgreSQL would remove if the entity were deleted. The seed separately prunes merchant shelves and stamps player projections.

  A complete report exits zero. Read the refusals before applying. The report includes refusals for blocked quest edits, calendar changes, fixture player ids and projected catalog validation errors. The quest section counts how many players will play or skip stages that now lie behind them. A refusal makes the printed changes conditional because the production seed would write nothing. Invalid artifacts, missing release records schema and failed reads exit nonzero.

  Player references come from durable fields with known writers. This includes resolved activities awaiting collection, unfinished training and unexpired rentals. Composed flag keys, nested option ids, session-scoped state, history rows, prose and copied names are outside the report.

- **Apply:** The seed uses a release selected by `CONTENT_RELEASE` if set. Otherwise an explicit `GAME_PACK_DIR` in the migrate container builds from that pack. A default deploy applies the checkout’s pack from the image artifact. See [content changes before redeploying](#roll-back-a-content-release). Outside the image, a seed with no artifact builds from the selected pack. Every production seed, including a manual `SEED_PRODUCTION=1 bun run seed`, requires `RELEASE_VERSION` and `CONTENT_APPLIED_BY`. Local seeds default to version `dev` and operator `local`.
- **Record:** After the last validation, the seed appends the applied artifact's version and hash, the operator and the database time to `content_releases` in the same transaction as the content. Applying the same release again leaves the content as it was and appends another receipt. Validation or a receipt write failure rolls back the apply. Cache invalidation runs after commit. A cache failure returns a failed command while the content and receipt stay committed.

- **Pickup.** The server checks at authenticated request admission and pins both catalogs and queries for the request. The worker checks before each polling pass. Both keep the previous release if a candidate fails to load and retry at the next boundary. The worker skips polling if it cannot restore the previous catalogs. New DM sessions take the latest release and reconnecting sessions keep their starting release. The world scheduler needs no pickup: it reads live node rows on every run, and the day length it loads at startup cannot change in production.

## Roll back a content release

Use a checkout of the deployed engine so composition checks the catalogs
against the same schemas as apply. Export `DATABASE_URL` for the target world
from the private operator environment. Find the target receipt's id with
`SELECT id, version, applied_at FROM content_releases ORDER BY id DESC;`.
Composition reads both receipts from PostgreSQL, including receipts whose
session snapshots have expired. Export `MEDIA_BASE_URL` so the composer can fetch
retained objects whose bytes differ from the checkout. It restores old remote
rows and their hashes, keeps bundled rows and delivery changes at the current
version, and keeps current media when a legacy receipt has no delivery field.
If an older location omits day or night ambience, composition fills that field
from the current receipt.

```sh
uv run --frozen --project scripts python scripts/content_release.py rollback \
  --to 42 --out /absolute/private/rollback.json \
  --successor new_place=old_place
bash scripts/content-apply.sh --plan /absolute/private/rollback.json
bash scripts/content-apply.sh /absolute/private/rollback.json
```

Use one `--successor` per added place that will be retired. The composer lists
missing mappings with the number of players currently there. A later session
moves those players to the live successor and explains the move. An existing
session continues on its pinned release. Optional mappings for added places
that stay live are reported as unnecessary.

The composer reports quests it keeps for player progress or live sessions and
the rows required by retained content. If a place must stay open, author a
release that removes the dependency and retires the place. If a retired
merchant still holds consigned goods, settle them before applying. If
composition refuses with content check errors, no artifact is written; author
a corrective release instead. Read any
preview refusals before applying. Recompose if a newer receipt was applied or
a player advanced onto a stage the artifact would remove. The calendar and
quest guards still run at apply. To reopen the retired additions, preview and
apply the original newer artifact through the same operator command.

A default run of `deploy-up.sh` applies the checkout’s pack again, even after
a rollback or a separate content apply. This can bring back the changes you
rolled back or overwrite the separately applied edits. Before redeploying,
bring the checkout’s pack in line with the content you intend to keep.
Preview the new image’s release artifact with `content-apply.sh --plan`.

## Stop writers for one-way releases

For any release step that stops writers before a one-way migration, reseed or
restore, keep the release's service list and also stop `world`. This applies to
previously published steps in [CHANGELOG.md](../../CHANGELOG.md). From the
deployment checkout, with the deployment's `DEPLOY_ENV_FILE` and
`COMPOSE_PROJECT_NAME` exported, the 0.125.0 and 0.126.0 backup procedures use
`docker compose -f deploy/compose.yml stop agent worker world`. The 0.125.0
restore uses `docker compose -f deploy/compose.yml stop agent worker server world`.
A first deploy may have no world container yet.

For an engine rollback, use the saved images and follow the release's restore procedure
without running migrate or `deploy-up.sh`. Keep `world` stopped when rolling
back to an image that predates `world_loop_worker.py`. For catalogs, see
[Roll back a content release](#roll-back-a-content-release).

## Asset storage

Set `MEDIA_BASE_URL` to the public media prefix in the shared deployment env
file. The authenticated `GET /api/media` response uses that prefix for the live
release. A client carrying a session release id uses `?release_id=<id>` to
request the pinned catalog. Give the S3-compatible bucket a public-read object policy. Export
`MEDIA_PUBLISH_ENV_FILE` in the operator shell with the path to a separate file
containing `MEDIA_S3_BUCKET`, `MEDIA_S3_ENDPOINT`, `MEDIA_S3_REGION`,
`MEDIA_S3_ACCESS_KEY_ID` and `MEDIA_S3_SECRET_ACCESS_KEY`. The operator submits
that file to the one-off migrate invocation. Grant the credentials bucket
listing, object reads and conditional object writes.

`deploy-up.sh` publishes before migration and seed. `content-apply.sh` publishes
before seed. Each checks the artifact bytes, skips existing object keys, and
verifies a public GET at each hash with its MIME type and one-year immutable
cache policy. Retain old keys for pinned sessions and rollback. Preview validates the artifact and
reads the database without requiring the publisher env file.

Before a manual production seed, publish the artifact with
`uv run --frozen --project scripts python scripts/content_release.py publish /absolute/private/release.json`
using the publisher settings in the command environment. Use the same artifact
for `CONTENT_RELEASE` when seeding.

In development with `MEDIA_BASE_URL` unset, the server serves the hashed remote
objects at `/media/<key>`. Run `bun run migrate` and `bun run seed` before
replacing pack files in an existing development checkout. Each local seed
keeps one copy of the validated bytes per object key in Postgres, so earlier
applied catalogs stay readable after an update. Production seeds store the
catalogs and leave object storage to the publisher.

The app packages effects, textures, the title track, three fallback soundscapes
and the loading picture. Remote soundscapes, music and location art use the
media base URL.
Generated portraits and narration use the serving media volume.

## Contradictions this doc resolves

This document is the canonical deployment reference; where older docs disagree, this one wins:

1. **Cloud provider.** `technical_architecture.md` (Cloud Platform) previously recommended *AWS or GCP*. **Resolved: DigitalOcean** — cheaper and lower-ops for the MVP, and consistent with the asset plan already targeting DO Spaces. `technical_architecture.md` now points here.
2. **LiveKit hosting.** **Resolved: LiveKit Cloud (managed)** for production. Self-hosted `livekit-server` exists only for local acceptance tests.
3. **Cost model assumption (open follow-up).** `cost_model.md` computes its per-session numbers assuming **self-hosted LiveKit**. With LiveKit Cloud chosen, those figures need recomputing — tracked as debt, **not** done in this story.

## Finding process errors

Requires `jq` on the operator's machine. Server request/startup failures, agent
exception-bearing tool/task logs and session error closes, and worker activity,
polling and startup failures emit a JSON object on one stderr line. World job
and lock connection failures use the same format. Its keys are
`service` (`server`, `agent`, `worker`, `world`), `time` (UTC ISO 8601), `message` (fixed
boundary or code logger name plus exception class), and `stack` (code frame
locations only, at most the innermost 50 frames). When an exception has no usable
origin stack, locations identify the reporting boundary instead. Exception prose,
player speech, headers and credentials are excluded from these structured lines.

```sh
DEPLOY_ENV_FILE=/absolute/private/production.env docker compose -f deploy/compose.yml logs --no-color --no-log-prefix server agent worker world 2>&1 | jq -R 'fromjson? | select((.service == "server" or .service == "agent" or .service == "worker" or .service == "world") and (.time | type == "string") and (.message | type == "string") and (.stack | type == "string"))'
```

Compose uses `json-file` rotation: three files of 10 MB per service, including
migrate. Retention is finite: copy relevant output before rotation removes it.
Existing runtime tracebacks and vendor logs remain unchanged and may contain
player content or secrets; the privacy promise applies only to the structured
lines above. Treat the complete retained logs as sensitive. Sentry is a possible
later external error service for the human to select; none is configured here.

## Open follow-ups

- Recompute `cost_model.md` for LiveKit Cloud participant-minute pricing (debt).
- Execution plan for the object-storage migration (DO Spaces) — separate story.
- Containerization artifacts (Dockerfiles for agent + server) are implied by "deploy as containers" but authored when the deploy pipeline is built — not in this doc's scope.
