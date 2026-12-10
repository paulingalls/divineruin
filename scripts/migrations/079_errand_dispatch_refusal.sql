CREATE FUNCTION errand_dispatch_refusal(errand_type text, destination text, companion_id text)
RETURNS text
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
  template jsonb;
  location jsonb;
  danger jsonb;
  blocked_levels jsonb;
  danger_bands CONSTANT jsonb[] := ARRAY['0'::jsonb, '1'::jsonb, '2'::jsonb, '3'::jsonb];
BEGIN
  SELECT data INTO template FROM errand_templates WHERE id = $1;
  IF NOT FOUND THEN
    RETURN 'Unknown errand type';
  END IF;

  IF (template->'valid_destinations' @> jsonb_build_array($2)) IS NOT TRUE THEN
    RETURN 'Invalid destination for errand type';
  END IF;

  IF template->'blocked_companions' @> jsonb_build_array($3) THEN
    RETURN format('Companion %s cannot perform %s errands', $3, $1);
  END IF;

  SELECT data INTO location FROM locations WHERE id = $2;
  IF NOT FOUND THEN
    RETURN 'Invalid destination for errand type';
  END IF;

  -- Only an absent field defaults to safe. A present JSON null must fail validation.
  danger := COALESCE(location->'danger_level', '0'::jsonb);
  IF danger <> ALL(danger_bands) THEN
    RETURN format('Invalid danger_level for location %s', $2);
  END IF;

  blocked_levels := template->'blocked_danger_levels';
  IF jsonb_typeof(blocked_levels) IS DISTINCT FROM 'array' THEN
    RETURN format('Invalid blocked_danger_levels for errand type %s', $1);
  END IF;

  IF EXISTS (
    SELECT FROM jsonb_array_elements(blocked_levels) AS allowed(band)
    WHERE band <> ALL(danger_bands)
  ) THEN
    RETURN format('Invalid blocked_danger_levels for errand type %s', $1);
  END IF;

  IF blocked_levels @> jsonb_build_array(danger) THEN
    RETURN format('%s errands not available at danger level %s', $1, danger::integer);
  END IF;
  RETURN NULL;
END;
$$;
