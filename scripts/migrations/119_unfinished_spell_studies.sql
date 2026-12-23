CREATE FUNCTION unfinished_spell_studies(player text)
RETURNS TABLE(spell_id text)
LANGUAGE sql
STABLE
AS $$
    SELECT progress.spell_id
    FROM public.spell_learning_progress progress
    WHERE progress.player_id = $1
    UNION
    SELECT activity.data->>'spell_id'
    FROM public.training_activities activity
    WHERE activity.player_id = $1 AND activity.state <> 'complete' AND activity.data ? 'spell_id'
$$;
