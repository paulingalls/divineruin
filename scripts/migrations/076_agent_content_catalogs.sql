CREATE TABLE world_clock (
    id TEXT PRIMARY KEY,
    data JSONB NOT NULL
);

CREATE TABLE unbound (
    id TEXT PRIMARY KEY,
    data JSONB NOT NULL
);

CREATE TABLE combat_sounds (
    id TEXT PRIMARY KEY,
    data JSONB NOT NULL
);

CREATE TABLE action_sounds (
    id TEXT PRIMARY KEY,
    data JSONB NOT NULL
);
