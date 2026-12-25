CREATE TABLE public.npc_moves (
    npc_id text PRIMARY KEY REFERENCES public.npcs(id),
    location_id text NOT NULL REFERENCES public.locations(id),
    moved_at timestamptz NOT NULL
);
