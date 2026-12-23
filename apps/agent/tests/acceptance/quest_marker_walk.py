"""Replay agent packets through the mobile data channel."""

import asyncio
import json
import os
from pathlib import Path

MOBILE = Path(__file__).resolve().parents[4] / "apps/mobile"


async def replay_mobile_packets(test_name: str, variable: str, packets: list[dict]) -> None:
    assert packets
    process = await asyncio.create_subprocess_exec(
        "bun",
        "test",
        "./src/__tests__/use-game-events.panel.test.ts",
        "--test-name-pattern",
        test_name,
        cwd=MOBILE,
        env={**os.environ, variable: json.dumps(packets)},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0, output.decode()
