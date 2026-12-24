"""Publish shipped location and world-clock packets for the mobile replay."""

import asyncio
import json

import pytest
from _paid_tests import install_paid_call_guard

pytestmark = pytest.mark.pack_acceptance


async def main() -> None:
    from acceptance.test_every_place_sounds import capture_place_sound_packets
    from catalog_fixtures import install_session_catalogs, install_test_catalogs

    import db

    install_session_catalogs()
    install_test_catalogs()
    try:
        print(json.dumps(await capture_place_sound_packets()))
    finally:
        await db.close_all()


if __name__ == "__main__":
    install_paid_call_guard()
    asyncio.run(main())
