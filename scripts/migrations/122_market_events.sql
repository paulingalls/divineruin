CREATE TABLE public.market_events (
    event_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    start_day INTEGER NOT NULL,
    active_days INTEGER NOT NULL,
    recovery_days INTEGER NOT NULL,
    data JSONB NOT NULL,
    PRIMARY KEY (event_id, region_id, start_day)
);
