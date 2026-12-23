"""Class ids for PostgreSQL two-integer advisory locks. Each owner takes its own class."""

# Object 0 is the apply gate; any other object is a held release id. Migration 113 takes these locks.
CONTENT_RELEASE_LOCK_CLASS = 1
WORLD_LOOP = 2
