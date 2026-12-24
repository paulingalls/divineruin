ALTER TABLE public.zhael_foretold_words RENAME TO kismet_foretold_words;

CREATE OR REPLACE FUNCTION blessed_craft_bounds(player_id text, min_seconds int, max_seconds int)
RETURNS jsonb
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    favor jsonb;
    patron text;
    tier text;
    bounds jsonb;
BEGIN
    SELECT p.data->'divine_favor' INTO favor FROM players p WHERE p.player_id = $1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No player row for craft request (%)', $1;
    END IF;

    bounds := jsonb_build_object('duration_min_seconds', min_seconds, 'duration_max_seconds', max_seconds);
    patron := NULLIF(favor->>'patron', 'none');
    IF patron IS NULL THEN
        RETURN bounds;
    END IF;

    tier := favor->>'tier';
    IF tier IS NULL THEN
        RAISE EXCEPTION 'Missing divine_favor.tier for player %', $1;
    END IF;
    IF patron <> 'kindra' THEN
        RETURN bounds;
    END IF;

    RETURN jsonb_build_object(
        'duration_min_seconds', min_seconds::bigint * 3 / 4,
        'duration_max_seconds', max_seconds::bigint * 3 / 4,
        'craft_blessing', jsonb_build_object(
            'id', 'kindra_craft_blessing', 'name', 'Craft Blessing', 'patron', patron, 'tier', tier
        )
    );
END;
$$;
