"""Drive the real worker loop one pass at a time with deterministic providers."""

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __name__ == "__main__":
    agent_dir = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(agent_dir), str(agent_dir / "tests")]

from acceptance.purification_harness import worker_services

import async_worker
import async_worker_training
from creation_subset import creation_offer, is_loaded
from db_content_queries import get_item
from dialogue_parser import Segment
from prompt_world import prompts


class StopWorker(Exception):
    pass


async def run() -> None:
    os.environ["MEDIA_DIR"] = sys.argv[1]
    os.environ["AGENT_ENV"] = "development"
    os.environ["ANTHROPIC_API_KEY"] = "unused-deterministic-provider"
    observe_item = False
    item_name = None

    async def between_passes(_: float) -> None:
        nonlocal observe_item, item_name
        bundle = prompts()
        race = creation_offer().default_race if is_loaded() else None
        print(
            json.dumps(
                {
                    "prompt": bundle.creation,
                    "exploration": bundle.exploration,
                    "default_race": race,
                    "item": item_name,
                }
            ),
            flush=True,
        )
        command = await asyncio.to_thread(sys.stdin.readline)
        if command not in ("next\n", "observe\n"):
            raise StopWorker
        observe_item = command == "observe\n"
        item_name = None

    with worker_services(craft_face=12) as services:
        for name in (
            "generate_activity_narration",
            "synthesize_segments",
            "generate_notification_hook",
            "send_push_notification",
        ):
            services.enter_context(patch.object(async_worker_training, name, getattr(async_worker, name)))
        narrate = async_worker.generate_activity_narration

        async def observe_after_provider_wait(
            outcome: dict, player: dict, activity: dict
        ) -> tuple[list[Segment], str, str]:
            nonlocal item_name
            result = await narrate(outcome, player, activity)
            if observe_item:
                print(json.dumps({"phase": "narration"}), flush=True)
                if await asyncio.to_thread(sys.stdin.readline) == "resume\n":
                    item = await get_item("spear_common")
                    assert item is not None
                    item_name = item["name"]
            return result

        services.enter_context(patch.object(async_worker, "generate_activity_narration", observe_after_provider_wait))
        services.enter_context(patch.object(async_worker, "asyncio", SimpleNamespace(sleep=between_passes)))
        try:
            await async_worker.main()
        except StopWorker:
            pass


if __name__ == "__main__":
    from _paid_tests import finish_paid_calls, install_paid_call_guard

    install_paid_call_guard()
    asyncio.run(run())
    assert not finish_paid_calls()
