"""Outcome seams for isolated startup and summary-consumer tests."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest

import db_quest_queries
from session_outcome import Predecessor
from session_versions import SessionVersions


@pytest.fixture(autouse=True)
def isolated_outcome_startup():
    @asynccontextmanager
    async def startup(_player_id, _room_name, _versions):
        summary = await db_quest_queries.get_last_session_summary(_player_id)
        yield "isolated-session", Predecessor(None, summary, summary), None

    with (
        patch("session_outcome.startup", startup),
        patch("guided_scene.resume_scene", new_callable=AsyncMock, return_value=None),
        patch("session_versions.capture", new_callable=AsyncMock, return_value=SessionVersions()),
    ):
        yield


@pytest.fixture(autouse=True)
def isolated_outcome_completion():
    with (
        patch("session_outcome.complete", new_callable=AsyncMock),
        patch("session_outcome.invalidate_departure", new_callable=AsyncMock),
    ):
        yield
