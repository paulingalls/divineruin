"""Cache population from the shipped errand catalog."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from pack_files import pack_file

import db_content_queries

pytestmark = pytest.mark.pack_acceptance  # Reads the full shipped errand template catalog.


@pytest.mark.asyncio
async def test_list_errand_templates_queries_db_on_cache_miss():
    """list_errand_templates should query DB and cache the full list on miss."""
    authored = json.loads(pack_file("errand_templates.json").read_text())
    templates = sorted(authored, key=lambda row: row["id"])
    mock_pool = AsyncMock()
    mock_pool.fetch = AsyncMock(return_value=[{"id": row["id"], "data": json.dumps(row)} for row in templates])

    with patch("db._cache_get", new_callable=AsyncMock, return_value=None):
        with patch("db._cache_set", new_callable=AsyncMock) as mock_cache_set:
            with patch("db.get_pool", return_value=mock_pool):
                result = await db_content_queries.list_errand_templates()

    assert result == templates
    mock_pool.fetch.assert_awaited_once_with("SELECT id, data FROM errand_templates ORDER BY id")
    mock_cache_set.assert_awaited_once_with("errand_templates:all", json.dumps(templates))
