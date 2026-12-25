"""Pin the session release and capture the agent build at startup."""

import os
from collections.abc import Callable
from dataclasses import dataclass

import db


@dataclass(frozen=True)
class SessionVersions:
    content_release_id: int | None = None
    code_version: str = "dev"


async def capture(on_failure: Callable[[str], None] | None = None) -> SessionVersions:
    release_id = await db.pin_content_release(on_failure)
    return SessionVersions(release_id, os.getenv("RELEASE_VERSION", "").strip() or "dev")
