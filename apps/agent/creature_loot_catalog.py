"""Loot table identities used to validate runtime creature rows."""

from collections.abc import Collection

CATALOG_TABLE = "loot_tables"
_ids: frozenset[str] = frozenset()


def is_loaded() -> bool:
    return bool(_ids)


def install_loot_ids(ids: Collection[str]) -> None:
    if not ids:
        raise ValueError("loot_tables catalog produced no rows")
    global _ids
    _ids = frozenset(ids)


async def load_loot_ids() -> None:
    import db

    pool = await db.get_pool()
    rows = await pool.fetch("SELECT id FROM loot_tables")
    install_loot_ids([row["id"] for row in rows])


def loot_ids() -> frozenset[str]:
    if not is_loaded():
        raise RuntimeError("loot_tables catalog is not loaded")
    return _ids
