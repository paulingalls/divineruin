CREATE TABLE sessions (
    session_id text PRIMARY KEY,
    host_player_id text NOT NULL REFERENCES players (player_id) ON DELETE CASCADE,
    pack text NOT NULL,
    started_at timestamptz NOT NULL,
    last_alive_at timestamptz NOT NULL,
    ended_at timestamptz,
    end_reason text,
    content_release_start_id bigint REFERENCES content_releases (id),
    content_release_end_id bigint REFERENCES content_releases (id),
    code_version text NOT NULL,
    CONSTRAINT sessions_end_state CHECK ((ended_at IS NULL) = (end_reason IS NULL)),
    CONSTRAINT sessions_end_reason CHECK (end_reason IN (
        'player_leave', 'idle', 'cap', 'disconnect', 'startup_failed', 'takeover', 'lost', 'job_shutdown', 'error'
    ))
);

CREATE INDEX sessions_open_last_alive_idx ON sessions (last_alive_at) WHERE ended_at IS NULL;
CREATE INDEX sessions_host_idx ON sessions (host_player_id);

CREATE TABLE session_members (
    interval_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id text NOT NULL REFERENCES sessions (session_id) ON DELETE CASCADE,
    player_id text NOT NULL REFERENCES players (player_id) ON DELETE CASCADE,
    joined_at timestamptz NOT NULL,
    left_at timestamptz
);

CREATE UNIQUE INDEX session_members_open_idx ON session_members (session_id, player_id) WHERE left_at IS NULL;
CREATE INDEX session_members_session_idx ON session_members (session_id);
CREATE INDEX session_members_player_idx ON session_members (player_id);

COMMENT ON COLUMN session_summaries.content_release_id IS 'Historical stamp. New stamps are owned by sessions.';
COMMENT ON COLUMN session_summaries.content_release_end_id IS 'Historical stamp. New stamps are owned by sessions.';
COMMENT ON COLUMN session_summaries.code_version IS 'Historical stamp. New stamps are owned by sessions.';
