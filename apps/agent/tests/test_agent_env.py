import os
import runpy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import async_worker
from agent import REQUIRED_ENV_VARS, validate_env


def _base_env() -> dict[str, str]:
    return {var: "test_value" for var in REQUIRED_ENV_VARS}


class TestEnvironmentValidation:
    def test_validate_env_passes_with_all_vars_set(self):
        env = {**_base_env(), "OPENAI_API_KEY": "test_openai"}
        with patch.dict(os.environ, env, clear=True):
            validate_env()  # Should not raise

    def test_validate_env_raises_on_missing_vars(self):
        env = {var: "test_value" for var in REQUIRED_ENV_VARS[1:]}
        env["OPENAI_API_KEY"] = "test_openai"
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(EnvironmentError) as exc_info:
                validate_env()

            assert REQUIRED_ENV_VARS[0] in str(exc_info.value)

    def test_default_requires_openai_for_gameplay(self):
        with patch.dict(os.environ, _base_env(), clear=True):
            with pytest.raises(EnvironmentError, match="OPENAI_API_KEY"):
                validate_env()

    def test_default_also_requires_anthropic_for_background_writers(self):
        env = {**_base_env(), "OPENAI_API_KEY": "test_openai"}
        env.pop("ANTHROPIC_API_KEY", None)
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
                validate_env()

    def test_anthropic_override_does_not_require_openai(self):
        env = {**_base_env(), "GAMEPLAY_LLM": "anthropic", "ANTHROPIC_API_KEY": "test_anthropic"}
        with patch.dict(os.environ, env, clear=True):
            validate_env()


def test_async_worker_requires_anthropic_for_background_writers():
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
            async_worker.validate_worker_env()
    with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}, clear=True):
        async_worker.validate_worker_env()


@pytest.mark.asyncio
async def test_async_worker_main_rejects_a_missing_key_before_startup():
    with (
        patch.dict(os.environ, {}, clear=True),
        patch(
            "async_worker.db.open_content_handle", new_callable=AsyncMock, side_effect=AssertionError("worker started")
        ) as open_content_handle,
    ):
        with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
            await async_worker.main()

    open_content_handle.assert_not_awaited()


def test_agent_entrypoint_rejects_a_missing_key_before_starting_livekit(monkeypatch):
    """Invoke the actual CLI entry point rather than recreating its validation."""
    import livekit.agents.__main__ as livekit_entry

    livekit_start = MagicMock(side_effect=AssertionError("agent started"))
    monkeypatch.setattr(livekit_entry, "main", livekit_start)
    monkeypatch.setattr(sys, "argv", ["agent.py", "dev"])

    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "agent.py"), run_name="__main__")

    livekit_start.assert_not_called()
