CREATE TABLE public.gate_refusals (
    player_id TEXT NOT NULL REFERENCES public.players(player_id) ON DELETE CASCADE,
    gate_key TEXT NOT NULL,
    PRIMARY KEY (player_id, gate_key)
);
