CREATE FUNCTION pg_temp.hearthfire_combat_keys(image jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    old_key text;
    new_key text;
    item jsonb;
    contacts jsonb;
    target_map text;
    target_field text;
    owners jsonb;
    owned jsonb;
    migrated jsonb;
BEGIN
    CASE jsonb_typeof(image)
        WHEN 'object' THEN
            SELECT COALESCE(jsonb_object_agg(key, pg_temp.hearthfire_combat_keys(value)), '{}'::jsonb)
            INTO migrated FROM jsonb_each(image);
        WHEN 'array' THEN
            RETURN COALESCE((
                SELECT jsonb_agg(pg_temp.hearthfire_combat_keys(value) ORDER BY ordinal)
                FROM jsonb_array_elements(image) WITH ORDINALITY AS entries(value, ordinal)
            ), '[]'::jsonb);
        ELSE
            RETURN image;
    END CASE;

    FOR old_key, new_key IN SELECT * FROM (VALUES
        ('hearthfire_move', 'zone_move'), ('hearthfire_entries', 'zone_entries')
    ) AS keys(old_name, new_name) LOOP
        IF migrated ? old_key THEN
            item := migrated->old_key;
            IF old_key = 'hearthfire_move' THEN
                SELECT jsonb_agg(value || '{"ability_key":"aelora_hearthfire"}'::jsonb ORDER BY ordinal)
                INTO contacts
                FROM jsonb_array_elements(item->'contacts') WITH ORDINALITY AS entries(value, ordinal);
                IF contacts IS NULL THEN
                    RAISE EXCEPTION 'hearthfire_move requires contacts' USING ERRCODE = '22023';
                END IF;
                item := jsonb_set(item, '{contacts}', contacts);
            END IF;
            IF migrated ? new_key AND migrated->new_key <> item THEN
                RAISE EXCEPTION 'conflicting combat keys % and %', old_key, new_key USING ERRCODE = '22023';
            END IF;
            migrated := (migrated - old_key) || jsonb_build_object(new_key, item);
        END IF;
    END LOOP;

    FOR old_key, target_map, target_field IN SELECT * FROM (VALUES
        ('hearthfire_zones', 'ability_records', 'zones'), ('hearthfire_heals', 'ability_effects', 'heals')
    ) AS keys(old_name, map_name, field_name) LOOP
        IF migrated ? old_key THEN
            item := migrated->old_key;
            owners := COALESCE(migrated->target_map, '{}'::jsonb);
            owned := jsonb_build_object(target_field, item);
            IF owners ? 'aelora_hearthfire' AND owners->'aelora_hearthfire' <> owned THEN
                RAISE EXCEPTION 'conflicting combat keys % and %', old_key, target_map USING ERRCODE = '22023';
            END IF;
            IF item <> '[]'::jsonb THEN
                owners := owners || jsonb_build_object('aelora_hearthfire', owned);
            END IF;
            migrated := (migrated - old_key) || jsonb_build_object(target_map, owners);
        END IF;
    END LOOP;
    RETURN migrated;
END
$$;

WITH migrated AS MATERIALIZED (
    SELECT combat_id, data AS original, pg_temp.hearthfire_combat_keys(data) AS data
    FROM combat_instances FOR UPDATE
)
UPDATE combat_instances AS live SET data = migrated.data
FROM migrated WHERE live.combat_id = migrated.combat_id AND migrated.original <> migrated.data;

WITH scenes AS MATERIALIZED (
    SELECT player_id, flag.key, (flag.value #>> '{}')::jsonb AS receipt
    FROM players
    CROSS JOIN LATERAL jsonb_each(data->'flags') AS flag
    WHERE starts_with(flag.key, 'architect_scene:') OR starts_with(flag.key, 'still_scene:')
    FOR UPDATE OF players
), migrated AS MATERIALIZED (
    SELECT player_id, key, receipt, pg_temp.hearthfire_combat_keys(receipt->'snapshot') AS snapshot
    FROM scenes
), updated_flags AS (
    SELECT player_id, jsonb_object_agg(key, jsonb_set(receipt, '{snapshot}', snapshot)::text) AS flags
    FROM migrated
    WHERE snapshot <> receipt->'snapshot'
    GROUP BY player_id
)
UPDATE players AS player
SET data = jsonb_set(player.data, '{flags}', (player.data->'flags') || updated_flags.flags)
FROM updated_flags WHERE player.player_id = updated_flags.player_id;

DROP FUNCTION pg_temp.hearthfire_combat_keys(jsonb);
