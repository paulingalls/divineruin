CREATE FUNCTION start_training_cycle(activity_type text)
RETURNS jsonb
LANGUAGE plpgsql
VOLATILE
AS $$
DECLARE
    minimum integer;
    maximum integer;
    first_half integer;
BEGIN
    SELECT (t.data->>'first_half_min_seconds')::integer,
           (t.data->>'first_half_max_seconds')::integer
    INTO minimum, maximum
    FROM training_activity_types t
    WHERE t.id = $1;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown training activity type: %', $1 USING ERRCODE = '22023';
    END IF;

    first_half := minimum + floor(random() * (maximum - minimum + 1))::integer;
    RETURN jsonb_build_object(
        'state', 'running_first_half',
        'first_half_seconds', first_half,
        'transition_at', transaction_timestamp() + make_interval(secs => first_half)
    );
END;
$$;
