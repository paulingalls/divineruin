"""Admission and loading for immutable region and culture catalogs."""

import json
from collections.abc import Collection

from world_schema import validate_world_row


class WorldRowCatalog:
    def __init__(self, kind: str, table: str) -> None:
        self.kind = kind
        self.table = table
        self.rows: dict[str, dict] = {}

    def parse(self, identity: str, row: dict) -> dict:
        validate_world_row(self.kind, f"{self.table}.json", identity, row)
        return row

    def replace(self, rows: dict[str, dict]) -> None:
        if not rows:
            raise ValueError(f"{self.table} produced no rows")
        self.rows = {identity: self.parse(identity, row) for identity, row in rows.items()}

    def is_loaded(self) -> bool:
        return bool(self.rows)

    def ids(self) -> Collection[str]:
        if not self.rows:
            raise RuntimeError(f"{self.table} catalog is not loaded")
        return self.rows.keys()

    def require(self, identity: str) -> dict:
        if identity not in self.ids():
            raise ValueError(f"Unknown {self.kind}: {identity}")
        return self.rows[identity]

    async def load(self) -> None:
        import db

        pool = await db.get_pool()
        records = await pool.fetch(f"SELECT id, data FROM {self.table}")
        self.replace({record["id"]: json.loads(record["data"]) for record in records})
