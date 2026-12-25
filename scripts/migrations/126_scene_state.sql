CREATE TABLE public.scene_state (
    player_id TEXT NOT NULL REFERENCES public.players(player_id) ON DELETE CASCADE,
    scene_id TEXT NOT NULL,
    outcome TEXT,
    reported TEXT,
    closed BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (player_id, scene_id)
);
