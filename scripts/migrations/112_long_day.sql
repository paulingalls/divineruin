DO $$
DECLARE
    clock_data jsonb;
    old_first_dawn timestamptz;
    new_first_dawn timestamptz;
    day_shift bigint;
    ledger_key text;
BEGIN
    SELECT data INTO clock_data FROM world_clock WHERE id = 'world_clock' FOR UPDATE;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    old_first_dawn := (clock_data->>'epoch')::timestamptz
        + (clock_data->>'day_start_hour')::int * interval '1 hour';
    new_first_dawn := (clock_data->>'epoch')::timestamptz
        + (clock_data->>'day_start_hour')::int * interval '2 hours';
    day_shift := floor(extract(epoch FROM (now() - new_first_dawn)) / 172800)
        - floor(extract(epoch FROM (now() - old_first_dawn)) / 86400);

    UPDATE merchant_state
    SET data = jsonb_set(data, '{last_restock_day}', to_jsonb((data->>'last_restock_day')::bigint + day_shift))
    WHERE data ? 'last_restock_day';

    FOREACH ledger_key IN ARRAY ARRAY['consigned_items', 'unreported_returns'] LOOP
        UPDATE merchant_state
        SET data = jsonb_set(data, ARRAY[ledger_key], (
            SELECT coalesce(jsonb_agg(
                jsonb_set(entry, '{sale_day}', to_jsonb((entry->>'sale_day')::bigint + day_shift))
                ORDER BY position
            ), '[]'::jsonb)
            FROM jsonb_array_elements(data->ledger_key) WITH ORDINALITY AS ledger(entry, position)
        ))
        WHERE data ? ledger_key;
    END LOOP;

    UPDATE world_clock
    SET data = clock_data || '{"day_length_hours":48,"periods":{"morning":8,"afternoon":12,"dusk":16,"night":18}}'::jsonb
    WHERE id = 'world_clock';
END $$;
