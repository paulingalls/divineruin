# World tick operations

The `world` service runs the persistent world scheduler using the agent image.
Its `gathering_respawn` and `market_events` jobs run on a ten-minute UTC grid. The worker
holds a session advisory lock and needs a direct Postgres connection.

## Read startup and tick logs

On the deployment host, from the deployed repository root, select the private
operator env file and the Compose project used for deployment.

```sh
export DEPLOY_ENV_FILE=/absolute/private/production.env COMPOSE_PROJECT_NAME=divineruin
docker compose -f deploy/compose.yml logs --tail=200 --no-color world
```

Look for `preflight complete`, then `lock_acquired` and `loop_running`.
The latter lists registered jobs. Startup preflight refusals are plain log lines.
For structured errors during operation, use the
[deployment error filter](production-deployment-architecture.md#finding-process-errors).

A `job_run` record gives the `job`, `span_start`, `span_end`, `ticks_elapsed`,
`lag`, `duration`, `outcome` and `failure_count`. Both `lag` and `duration`
are in seconds. Lag measures how far after the latest scheduled boundary the
pass began. Use the span and tick count to see how much missed time a pass
covered. A `catch_up` event lists jobs given several ticks in one call.
`failure_count` counts failures for that job since the process started and
resets on restart. Save relevant logs promptly because Compose rotates them.

## Inspect job watermarks

Connect directly to the deployment's Postgres database using the private
`DATABASE_URL`. Compare each watermark's age to the cadence of the registered
job. A negative age and `future = true` indicate a timestamp ahead of Postgres
time. `updated_at` records when the watermark row was last written.

```sql
SELECT job_name, last_completed_at, updated_at,
       now() - last_completed_at AS age,
       last_completed_at > now() AS future
FROM public.world_tick_watermarks
ORDER BY job_name;
```

## Recover a lagging or failing job

For a lagging job, restore any unavailable dependency and restart `world` with
`docker compose -f deploy/compose.yml restart world`. Leave the watermark in
place. On restart the worker passes the entire uncommitted span to the due job
once. Verify the completed receipt and the advanced watermark.

For repeated failures, save the structured error and the failed job's span.
Fix the cause and restart. A failed transaction preserves the previous
watermark, so the job can retry that span. Verify that the next attempt completes
and advances the watermark.

## Correct a future watermark

1. Stop all `world` instances, using
   `docker compose -f deploy/compose.yml stop world` in each deployment.
   Correct the host clock and verify that the worker host and Postgres agree
   on the current UTC time. Run the inspection query again.
2. If the stored instant itself is wrong, delete only the affected job's row.
   Bind `$1` to the affected job name in the query below. Verify the returned row.

   ```sql
   DELETE FROM public.world_tick_watermarks
   WHERE job_name = $1
   RETURNING job_name, last_completed_at;
   ```

   Deleting the row skips the missed span. The first pass records the current
   boundary without running the job. The job runs at the next scheduled
   boundary. Never rewind a watermark. That applies committed effects twice.

3. With `world` still stopped and the clock corrected, remove gathering
   depletion timestamps that are still in the future. These stamps can make
   the job fail when it computes the elapsed wait. Review the returned node
   IDs. The next gathering pass stamps those nodes again and restarts their
   respawn wait.

   ```sql
   UPDATE public.gathering_nodes
   SET data = data - 'depleted_at'
   WHERE (data->>'depleted_at')::timestamptz > now()
   RETURNING id;
   ```

4. If `market_events` ran ahead of the corrected clock, remove future
   occurrences and future economic news. Get today's Aethos day from the
   deployed agent image on the corrected host while the scheduler is stopped.

   ```sh
   docker compose -f deploy/compose.yml run --rm --no-deps -T world \
     python -c 'import asyncio, aethos_clock as clock; asyncio.run(clock.load_world_clock()); print(clock.aethos_day(clock.now()))'
   ```

   Bind the printed day to `$1`. Review the returned rows before committing
   the repair. This preserves occurrences that have started by today, including
   those whose recovery or end was logged ahead of time.

   ```sql
   WITH future_occurrences AS (
       DELETE FROM public.market_events
       WHERE start_day > $1::integer
       RETURNING event_id
   ), future_news AS (
       DELETE FROM public.world_events_log
       WHERE data->>'type' = 'economic' AND timestamp > now()
       RETURNING event_id
   )
   SELECT 'occurrence' AS removed, event_id FROM future_occurrences
   UNION ALL
   SELECT 'news' AS removed, event_id FROM future_news;
   ```

5. Start the intended instance with
   `docker compose -f deploy/compose.yml up -d --no-build --no-deps world`.
   Without `--no-deps`, Compose starts `migrate` first, and its production seed
   refuses to run outside `deploy-up.sh`. Check the startup receipts, then the
   next scheduled job receipt and watermark.

## Identify a second instance

The lock holder logs `lock_acquired` and `loop_running`. A contender logs
`standing_by` and takes over if the holder releases the lock. Check each
deployment's logs, identify the intended instance and stop the extra one.
Leave the advisory lock to the owning session and leave the watermarks intact.
Stop every instance before running the repair SQL above.
