ALTER TABLE public.content_releases ADD COLUMN catalogs json;

CREATE FUNCTION public.content_release_schema(release_id bigint) RETURNS text
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT 'content_r' || release_id;
$$;

-- Reserve the two-integer advisory key space for releases, with zero as the apply gate.
CREATE FUNCTION public.content_release_gate(applying boolean) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF applying THEN
        PERFORM pg_advisory_xact_lock(0, 0);
    ELSE
        PERFORM pg_advisory_xact_lock_shared(0, 0);
    END IF;
END;
$$;

CREATE FUNCTION public.require_content_snapshot(release_id bigint) RETURNS text
LANGUAGE plpgsql STRICT AS $$
DECLARE
    snapshot_schema text := public.content_release_schema(release_id);
BEGIN
    IF to_regnamespace(snapshot_schema) IS NULL THEN
        RAISE EXCEPTION 'Content release % has no snapshot. Run bun run seed to apply a new release.', release_id;
    END IF;
    RETURN snapshot_schema;
END;
$$;

CREATE FUNCTION public.admit_content_release() RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    release_id bigint;
BEGIN
    SELECT id INTO release_id FROM public.content_releases ORDER BY id DESC LIMIT 1;
    PERFORM public.require_content_snapshot(release_id);
    RETURN release_id;
END;
$$;

CREATE FUNCTION public.hold_content_snapshot(release_id bigint) RETURNS text
LANGUAGE plpgsql STRICT AS $$
DECLARE
    snapshot_schema text := public.require_content_snapshot(release_id);
BEGIN
    PERFORM pg_advisory_lock_shared((release_id >> 32)::integer, release_id::bit(32)::integer);
    RETURN snapshot_schema;
END;
$$;

CREATE FUNCTION public.try_retire_content_snapshot(release_id bigint) RETURNS boolean
LANGUAGE sql STRICT AS $$
    SELECT pg_try_advisory_xact_lock((release_id >> 32)::integer, release_id::bit(32)::integer);
$$;

CREATE FUNCTION public.live_content_releases() RETURNS TABLE(id bigint, snapshot_schema text)
LANGUAGE sql AS $$
    SELECT DISTINCT r.id, public.content_release_schema(r.id)
    FROM pg_locks AS locks
    JOIN public.content_releases AS r ON r.id = (locks.classid::bigint << 32) | locks.objid::bigint
    WHERE locks.locktype = 'advisory'
      AND locks.database = (SELECT oid FROM pg_database WHERE datname = current_database())
      AND locks.objsubid = 2
      AND locks.mode = 'ShareLock'
      AND locks.granted;
$$;

CREATE OR REPLACE FUNCTION public.inventory_snapshot(player_id text) RETURNS jsonb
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
                    COALESCE(
                        i.data, m.data || '{"type":"material"}'::jsonb,
                        live_i.data, live_m.data || '{"type":"material"}'::jsonb
                    )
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
        min(pi.item_id) FILTER (WHERE COALESCE(i.id, m.id, live_i.id, live_m.id) IS NULL)
    INTO snapshot, missing_item_id
    FROM public.players p
    LEFT JOIN public.player_inventory pi
        ON pi.player_id = p.player_id
        AND CASE WHEN jsonb_typeof(pi.data->'quantity') = 'number'
                 THEN (pi.data->>'quantity')::numeric > 0
                 ELSE true
            END
    LEFT JOIN items i ON i.id = pi.item_id
    LEFT JOIN materials_catalog m ON m.id = pi.item_id
    LEFT JOIN public.items live_i ON live_i.id = pi.item_id AND i.id IS NULL AND m.id IS NULL
    LEFT JOIN public.materials_catalog live_m ON live_m.id = pi.item_id AND i.id IS NULL AND m.id IS NULL
    CROSS JOIN LATERAL (
        SELECT NULLIF(COALESCE(i.data, m.data, live_i.data, live_m.data) #>> '{art_template,asset_id}', '') AS asset_id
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
