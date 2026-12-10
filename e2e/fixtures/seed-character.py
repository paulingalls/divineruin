"""Create the REST fixture through the player writer that owns its HP projection."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "agent"))

import db
from db_mutations import create_player


async def main() -> None:
    try:
        await create_player(sys.argv[1], None, json.loads(sys.argv[2]))
    finally:
        await db.close_all()


asyncio.run(main())
