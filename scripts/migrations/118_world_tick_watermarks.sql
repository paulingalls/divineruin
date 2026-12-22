CREATE TABLE public.world_tick_watermarks (
    job_name text PRIMARY KEY,
    last_completed_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
