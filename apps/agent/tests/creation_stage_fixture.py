"""Drive the real CreationAgent entry without background services."""

from unittest.mock import MagicMock, patch

from creation_agent import CreationAgent
from session_data import SessionData


async def enter_creation(session_data: SessionData) -> None:
    agent = CreationAgent()
    session = MagicMock()
    session.userdata = session_data
    # Narration is scheduled synchronously. The transcript and analyzer belong to live jobs.
    with (
        patch.object(type(agent), "session", new_callable=lambda: property(lambda self: session)),
        patch("base_agent.TranscriptLogger"),
        patch.object(agent, "_affect_analyzer"),
    ):
        await agent.on_enter()
