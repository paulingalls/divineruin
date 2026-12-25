"""Durable booleans for world flags and campaign beats."""

import re

import asyncpg

BEAT_PREFIX = "beat:"


def flag_key(identity: str, *, beat: bool = False) -> str:
    if not re.fullmatch(r"[^\s:]+", identity) or (not beat and identity == "season"):
        raise ValueError(f"Invalid world flag or beat {identity!r}")
    return BEAT_PREFIX + identity if beat else identity


async def set_world_flag(
    identity: str, value: bool, *, conn: asyncpg.Connection | asyncpg.Pool, beat: bool = False
) -> bool:
    changed = await conn.fetchval(
        """
        INSERT INTO public.world_flags (flag_name, data) VALUES ($1, jsonb_build_object('value', $2::boolean))
        ON CONFLICT (flag_name) DO UPDATE SET data = EXCLUDED.data
        WHERE world_flags.data IS DISTINCT FROM EXCLUDED.data
        RETURNING true
        """,
        flag_key(identity, beat=beat),
        value,
    )
    return changed is True


READ_FLAGS = """
    SELECT jsonb_agg(flag_name) FROM public.world_flags
    WHERE flag_name = ANY({keys}::text[]) AND data->'value' = 'true'::jsonb
"""
