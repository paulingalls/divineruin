"""Mutate and restore persisted training rows for schema admission checks."""

import json

import pytest

import db
import db_training
from world_schema import ContentSchemaError

SAVE = "UPDATE training_activities SET data = $2 WHERE id = $1"


async def assert_refused(row: dict, changed: object, field: str) -> None:
    pool = await db.get_pool()
    activity_id = row["id"]
    await pool.execute(SAVE, activity_id, json.dumps(changed))
    try:
        pointer = f"/data/{field}" if field else "/data"
        with pytest.raises(ContentSchemaError, match=f"{activity_id}: {pointer}:"):
            await db_training.get_training_activity(activity_id)
    finally:
        await pool.execute(SAVE, activity_id, json.dumps(row["data"]))


async def assert_required(row: dict, *fields: str) -> None:
    for field in fields:
        changed = row["data"].copy()
        del changed[field]
        await assert_refused(row, changed, field)


async def assert_bad_types(row: dict, values: dict) -> None:
    for field, value in values.items():
        await assert_refused(row, {**row["data"], field: value}, field)
