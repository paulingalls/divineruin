from pathlib import Path

import pytest

pytestmark = pytest.mark.shipped_pack_pending

_REPO_ROOT = Path(__file__).parent.parent.parent.parent

_MIGRATION_055 = _REPO_ROOT / "scripts" / "migrations" / "055_travel_state.sql"


def test_migration_055_exists():
    assert _MIGRATION_055.exists(), "scripts/migrations/055_travel_state.sql is missing"


def test_migration_055_seeds_travel_state_null_idempotently():
    sql = _MIGRATION_055.read_text()
    assert "jsonb_set(data, '{travel_state}', 'null'::jsonb)" in sql, (
        "055 should seed players.data.travel_state to null via jsonb_set"
    )
    assert "where not (data ? 'travel_state')" in sql.lower(), (
        "055 should be idempotent: guard with WHERE NOT (data ? 'travel_state')"
    )
