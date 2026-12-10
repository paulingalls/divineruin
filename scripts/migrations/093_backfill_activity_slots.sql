UPDATE async_activities
SET data = jsonb_build_object('slot', CASE data->>'activity_type'
    WHEN 'companion_errand' THEN 'companion'
    ELSE data->>'activity_type'
END) || data
WHERE NOT data ? 'slot'
  AND data->>'activity_type' IN ('crafting', 'companion_errand');

UPDATE training_activities
SET data = jsonb_build_object('slot', 'training') || data
WHERE NOT data ? 'slot';
