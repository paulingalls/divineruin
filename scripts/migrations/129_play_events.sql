LOCK TABLE sink_event_log IN ACCESS EXCLUSIVE MODE;

CREATE TABLE play_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    session_id text REFERENCES sessions (session_id) ON DELETE SET NULL,
    player_id text NOT NULL REFERENCES players (player_id) ON DELETE CASCADE,
    kind text NOT NULL,
    data jsonb NOT NULL
);

CREATE INDEX play_events_player_id_idx ON play_events (player_id, id);
CREATE INDEX play_events_session_id_idx ON play_events (session_id, id);

INSERT INTO play_events (created_at, player_id, kind, data)
SELECT created_at, player_id, 'historical_sink',
    jsonb_build_object(
        'sink_type', sink_type,
        'sink_category', sink_category,
        'item_id', item_id,
        'amount_sp', amount_sp,
        'context', context
    )
FROM sink_event_log
ORDER BY id;

DROP TABLE sink_event_log;
