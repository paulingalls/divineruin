"""Class IDs for PostgreSQL's two-integer advisory lock key space."""

# 1 is reserved for the content release lock. Sharing it would block releases while the world loop runs.
WORLD_LOOP = 2
