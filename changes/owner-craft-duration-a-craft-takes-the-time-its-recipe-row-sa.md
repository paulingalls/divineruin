Bump: patch

Craft waits now come from each recipe's authored bounds. Existing recipes keep their current wait times.

Release steps:

- Quiesce the server and agent readers. From the newly deployed checkout, with production `DATABASE_URL` and `REDIS_URL`, run `SEED_PRODUCTION=1 uv run --frozen --project scripts python scripts/seed_content.py` before starting the new readers. This unpaid command writes production content and invalidates its caches.
- Start the server and agent readers after the seed completes.
