CREATE TABLE public.quest_offers (
    player_id TEXT NOT NULL REFERENCES public.players(player_id) ON DELETE CASCADE,
    quest_id TEXT NOT NULL,
    PRIMARY KEY (player_id, quest_id)
);
