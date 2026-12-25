"""Apply the corruption span using the scheduler's transaction."""

import json
from datetime import datetime, timedelta
from decimal import Decimal

import asyncpg

from corruption_drift import Threshold, drift_corruption
from db_mutations import log_world_event

CADENCE = timedelta(minutes=10)
EVENT_ID = "regional_corruption"


async def run_corruption(conn: asyncpg.Connection, since: datetime, until: datetime) -> None:
    ticks = -((since - until) // CADENCE)
    rows = await conn.fetch("""
        SELECT regions.id, regions.data->'corruption' AS config, state.data->'corruption' AS stored
        FROM public.regions
        LEFT JOIN public.region_state AS state ON state.region_id = regions.id
        WHERE regions.data ? 'corruption'
        ORDER BY regions.id
    """)
    reports: list[tuple[int, str, str]] = []
    for row in rows:
        region = row["id"]
        config = json.loads(row["config"], parse_float=Decimal, parse_int=Decimal)
        current = config["start"]
        if row["stored"] is not None:
            current = json.loads(row["stored"], parse_float=Decimal, parse_int=Decimal)
            if not isinstance(current, Decimal) or not 0 <= current <= 10:
                raise ValueError(f"{region}: stored corruption must be a number from 0 to 10")
        thresholds = tuple(Threshold(**threshold) for threshold in config["thresholds"])
        level, crossed = drift_corruption(current, ticks, config["base_drift"], thresholds)
        await conn.execute(
            """
            INSERT INTO public.region_state (region_id, data) VALUES ($1, jsonb_build_object('corruption', $2::numeric))
            ON CONFLICT (region_id) DO UPDATE SET data = region_state.data || EXCLUDED.data
            """,
            region,
            level,
        )
        reports.extend((offset, region, line) for offset, line in crossed)

    for offset, region, line in sorted(reports, key=lambda report: report[:2]):
        await log_world_event(
            EVENT_ID,
            {"type": "corruption", "region": region, "description": line},
            conn=conn,
            at=until - (ticks - offset) * CADENCE,
        )
