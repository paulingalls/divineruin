CREATE UNIQUE INDEX play_events_fight_kind_combat_idx
    ON play_events (kind, (data->>'combat_id'))
    WHERE kind IN ('fight_start', 'fight_end');

CREATE TABLE fight_members (
    start_event_id bigint NOT NULL REFERENCES play_events (id) ON DELETE CASCADE,
    player_id text NOT NULL REFERENCES players (player_id) ON DELETE CASCADE,
    level integer NOT NULL,
    hp_at_exit integer NOT NULL,
    times_downed integer NOT NULL,
    died boolean NOT NULL,
    PRIMARY KEY (start_event_id, player_id)
);

CREATE INDEX fight_members_player_id_idx ON fight_members (player_id);
