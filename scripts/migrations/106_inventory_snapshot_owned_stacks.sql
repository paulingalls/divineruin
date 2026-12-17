-- The snapshot lists only stacks the player owns. Every writer deletes a stack when it reaches
-- zero, and the engine treats a stored zero-quantity stack as not owned, so the projection omits
-- one instead of publishing a stack the wire schema refuses.
CREATE OR REPLACE FUNCTION inventory_snapshot(player_id text) RETURNS jsonb
LANGUAGE plpgsql STABLE AS $$
DECLARE
    snapshot jsonb;
    missing_item_id text;
BEGIN
    SELECT
        jsonb_build_object(
            'player_id', p.player_id,
            'inventory_revision', p.inventory_revision::text,
            'inventory', COALESCE(
                jsonb_agg(
                    COALESCE(i.data, m.data || '{"type":"material"}'::jsonb)
                    || jsonb_build_object('slot_info', pi.data, 'tainted', pi.tainted, 'stolen_from', pi.stolen_from)
                    || CASE WHEN art.asset_id IS NOT NULL
                        THEN jsonb_build_object('image_url', '/api/assets/images/' || art.asset_id)
                        ELSE '{}'::jsonb
                    END
                    ORDER BY pi.item_id, pi.tainted, pi.stolen_from NULLS FIRST
                ) FILTER (WHERE pi.item_id IS NOT NULL),
                '[]'::jsonb
            )
        ),
        min(pi.item_id) FILTER (WHERE i.id IS NULL AND m.id IS NULL)
    INTO snapshot, missing_item_id
    FROM players p
    LEFT JOIN player_inventory pi
        ON pi.player_id = p.player_id
        AND CASE WHEN jsonb_typeof(pi.data->'quantity') = 'number'
                 THEN (pi.data->>'quantity')::numeric > 0
                 ELSE true
            END
    LEFT JOIN items i ON i.id = pi.item_id
    LEFT JOIN materials_catalog m ON m.id = pi.item_id
    CROSS JOIN LATERAL (
        SELECT NULLIF(COALESCE(i.data, m.data) #>> '{art_template,asset_id}', '') AS asset_id
    ) art
    WHERE p.player_id = $1
    GROUP BY p.player_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown inventory owner %', $1 USING ERRCODE = '22023';
    END IF;
    IF missing_item_id IS NOT NULL THEN
        RAISE EXCEPTION 'Inventory id % has no item or material catalog entry', missing_item_id
            USING ERRCODE = '22023';
    END IF;
    RETURN snapshot;
END;
$$;
