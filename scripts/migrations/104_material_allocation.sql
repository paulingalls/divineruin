CREATE FUNCTION material_stack_eligible(
    tainted boolean, stolen_from text, allow_tainted boolean, stolen_only boolean
) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN ((stolen_from IS NOT NULL) = stolen_only) AND (allow_tainted OR NOT tainted);

CREATE FUNCTION eligible_material_totals(
    player_id text, allow_tainted boolean,
    stolen_only boolean DEFAULT false, for_update boolean DEFAULT false
) RETURNS jsonb
LANGUAGE sql VOLATILE AS $$
    WITH locked AS MATERIALIZED (
        SELECT pi.item_id, pi.tainted, pi.stolen_from, pi.data
        FROM player_inventory pi
        WHERE $4 AND pi.player_id = $1
        ORDER BY pi.item_id, pi.tainted, pi.stolen_from NULLS FIRST
        FOR UPDATE
    ), stacks AS (
        SELECT * FROM locked
        UNION ALL
        SELECT pi.item_id, pi.tainted, pi.stolen_from, pi.data
        FROM player_inventory pi
        WHERE NOT $4 AND pi.player_id = $1
    ), totals AS (
        SELECT item_id, sum(COALESCE((data->>'quantity')::int, 1)) AS quantity
        FROM stacks
        WHERE material_stack_eligible(tainted, stolen_from, $2, $3)
        GROUP BY item_id
    )
    SELECT COALESCE(jsonb_object_agg(item_id, quantity), '{}'::jsonb) FROM totals;
$$;

CREATE FUNCTION consume_materials(
    player_id text, allocation jsonb, allow_tainted boolean
) RETURNS jsonb
LANGUAGE plpgsql AS $$
DECLARE
    stacks player_inventory[];
    material record;
    have bigint;
    stolen_held bigint;
BEGIN
    IF jsonb_typeof(allocation) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Material allocation must be a JSON object' USING ERRCODE = '22023';
    END IF;
    IF EXISTS (
        SELECT FROM jsonb_each(allocation) AS requested(item_id, quantity)
        WHERE CASE WHEN jsonb_typeof(quantity) = 'number'
                   THEN quantity::text !~ '^[0-9]+$' OR quantity::numeric > 2147483647
                   ELSE true
              END
    ) THEN
        RAISE EXCEPTION 'Material allocation quantities must be nonnegative integers in int range'
            USING ERRCODE = '22023';
    END IF;
    IF allocation = '{}'::jsonb THEN
        RETURN NULL;
    END IF;

    -- Keep the locked snapshot for both validation and deduction. Spend order differs from lock order.
    stacks := ARRAY(
        SELECT pi FROM player_inventory pi
        WHERE pi.player_id = $1
        ORDER BY pi.item_id, pi.tainted, pi.stolen_from NULLS FIRST
        FOR UPDATE
    );
    FOR material IN
        SELECT key AS item_id, value::int AS need FROM jsonb_each_text(allocation) ORDER BY key
    LOOP
        SELECT
            COALESCE(sum(quantity) FILTER (WHERE material_stack_eligible(tainted, stolen_from, allow_tainted, false)), 0),
            COALESCE(sum(quantity) FILTER (WHERE material_stack_eligible(tainted, stolen_from, true, true)
                                             AND quantity > 0), 0)
        INTO have, stolen_held
        FROM (
            SELECT stack.tainted, stack.stolen_from, COALESCE((stack.data->>'quantity')::int, 1) AS quantity
            FROM unnest(stacks) AS stack
            WHERE stack.item_id = material.item_id
        ) AS available;

        IF have < material.need THEN
            RETURN jsonb_build_object('item_id', material.item_id, 'need', material.need,
                                      'have', have, 'stolen_held', stolen_held);
        END IF;
    END LOOP;

    WITH eligible AS (
        SELECT stack.item_id, stack.tainted, stack.stolen_from,
            COALESCE((stack.data->>'quantity')::int, 1) AS held,
            requested.quantity::int AS need
        FROM unnest(stacks) AS stack
        JOIN jsonb_each_text(allocation) AS requested(item_id, quantity) USING (item_id)
        WHERE material_stack_eligible(stack.tainted, stack.stolen_from, allow_tainted, false)
    ), ordered AS (
        SELECT *,
            COALESCE(sum(held) OVER (
                PARTITION BY item_id ORDER BY tainted DESC
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ), 0) AS earlier
        FROM eligible
    ), deductions AS (
        SELECT item_id, tainted, stolen_from, held,
            LEAST(held, GREATEST(need - earlier, 0)) AS taken
        FROM ordered
    )
    MERGE INTO player_inventory AS pi
    USING (
        SELECT item_id, tainted, stolen_from, held - taken AS remaining
        FROM deductions WHERE taken > 0
    ) AS spend
        ON pi.player_id = $1 AND pi.item_id = spend.item_id AND pi.tainted = spend.tainted
           AND pi.stolen_from IS NOT DISTINCT FROM spend.stolen_from
    WHEN MATCHED AND spend.remaining = 0 THEN DELETE
    WHEN MATCHED THEN UPDATE SET data = jsonb_set(pi.data, '{quantity}', to_jsonb(spend.remaining));

    RETURN NULL;
END;
$$;
