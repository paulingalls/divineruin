CREATE TABLE public.event_occurrences (
    event_id TEXT NOT NULL,
    player_id TEXT REFERENCES public.players(player_id) ON DELETE CASCADE,
    UNIQUE NULLS NOT DISTINCT (event_id, player_id)
);
