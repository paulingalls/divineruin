"""Reseed-time repair of merchant shelves the new content no longer stocks."""

import asyncpg

from traveling_merchant import EXOTIC_POOL


async def drop_stale_merchant_stock(conn: asyncpg.Connection) -> None:
    """Prune removed items while preserving depletion for the active stock period."""
    await conn.execute(
        """
        UPDATE merchant_state m
        SET data = jsonb_set_lax(
            m.data,
            '{current_inventory}',
            COALESCE((
                SELECT jsonb_object_agg(held.item_id, held.quantity)
                FROM jsonb_each(m.data->'current_inventory') AS held(item_id, quantity)
                WHERE held.item_id = ANY(pool_stock.item_ids)
                   OR (n.data ? 'itinerary' AND held.item_id = m.data#>>'{feature_item,item_id}')
            ), CASE WHEN n.data ? 'itinerary' THEN '{}'::jsonb END),
            true,
            'delete_key'
        )
        FROM npcs n JOIN inventory_pools p ON p.id = n.data->>'inventory_pool'
        LEFT JOIN inventory_pools exotics ON exotics.id = $1 AND n.data ? 'itinerary'
        CROSS JOIN LATERAL (
            SELECT ARRAY(
                SELECT entry->>'item_id'
                FROM jsonb_array_elements(
                    (p.data->'tier_2_items') || CASE WHEN n.data ? 'itinerary'
                        THEN exotics.data->'tier_2_items'
                        ELSE p.data->'tier_3_items'
                    END
                ) entry
            ) AS item_ids
        ) pool_stock
        WHERE n.id = m.npc_id
          AND NOT (array_remove(
              ARRAY(SELECT jsonb_object_keys(m.data->'current_inventory')),
              CASE WHEN n.data ? 'itinerary' THEN m.data#>>'{feature_item,item_id}' END
          ) <@ pool_stock.item_ids)
        """,
        EXOTIC_POOL,
    )
