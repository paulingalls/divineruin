"""Session hydration admission through the real producer and publisher."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from referencing import Registry
from sample_fixtures import make_mock_room
from wire_session_init_packets import capture, seeded_session_inits

import event_types as E
from db_session_queries import get_session_init_payload
from event_bus import EventBus
from game_events import publish_game_event
from world_schema import schema_validator


async def test_seeded_session_init_publication(dev_db_pool, monkeypatch: pytest.MonkeyPatch) -> None:
    crawl = Registry.crawl
    read_text = Path.read_text
    crawls = 0
    schema_reads: list[Path] = []

    def count_crawl(registry: Registry) -> Registry:
        nonlocal crawls
        crawls += 1
        return crawl(registry)

    def track_schema_read(path: Path, *args, **kwargs) -> str:
        if path.name.endswith(".schema.json"):
            schema_reads.append(path)
        return read_text(path, *args, **kwargs)

    async with seeded_session_inits() as payloads:
        caster = json.loads(await capture(payloads["caster"]))
        # A memoized validator would hide a registry rebuilt for each event type.
        schema_validator.cache_clear()
        with monkeypatch.context() as warm:
            warm.setattr(Registry, "crawl", count_crawl)
            warm.setattr(Path, "read_text", track_schema_read)
            wanderer = json.loads(await capture(payloads["wanderer"]))
    assert not schema_reads
    assert crawls == 0
    assert caster["location"]["id"] == caster["character"]["location_id"]
    assert caster["companion"]["voice_id"]
    assert caster["portraits"]["companion"]["primary"]
    assert caster["character"]["hp"] == {"current": 28, "max": 33}
    assert caster["character"]["temp_hp"] == 4
    assert caster["character"]["gold"] == 0.1
    assert caster["character"]["divine_favor"] == {"patron": "kaelen", "level": 25, "max": 61}
    assert caster["patron_revision"] > 0
    assert caster["inventory"][0]["id"] == "shortsword_basic"
    assert caster["quests"][0]["quest_id"] == "fixture_bell"
    assert caster["map_progress"] == [{"location_id": caster["location"]["id"], "connections": []}]
    assert wanderer["location"] is None
    assert wanderer["media_prefetch"] == []
    assert wanderer["companion"] is None
    core, learned = caster["spells"]["core"], caster["spells"]["learned"]
    assert {
        "spell_id": "arcane_bolt",
        "name": "Arcane Bolt",
        "spell_tier": "cantrip",
        "focus_cost": 0,
        "is_prepared": True,
    } in core
    assert learned == [
        {
            "spell_id": "arcane_fireball",
            "name": "Fireball",
            "spell_tier": "major",
            "focus_cost": 5,
            "is_prepared": False,
        }
    ]


async def test_session_init_schema_refuses_before_delivery(dev_db_pool) -> None:
    async with seeded_session_inits() as payloads:
        valid = payloads["caster"]
        await capture(valid)
        extra = deepcopy(valid)
        extra["character"]["wire_extra_probe"] = True
        envelope_extra = {**valid, "wire_extra_probe": True}
        tier = deepcopy(valid)
        tier["spells"]["core"][0]["spell_tier"] = "unknown"
        time = deepcopy(valid)
        del time["world_state"]["time"]
        player_id = valid["character"]["player_id"]
        await dev_db_pool.execute("UPDATE players SET data = data - 'hp' WHERE player_id = $1", player_id)
        missing_hp = await get_session_init_payload(player_id)
        for payload, schema, diagnostic in (
            (extra, "session", "/character/wire_extra_probe: unknown property"),
            (tier, "session", "/spells/core/0/spell_tier:"),
            (time, "session", "/world_state/time: required property is missing"),
            (missing_hp, "session", "/character/hp: required property is missing"),
            (envelope_extra, "game_event", "/: Unevaluated properties are not allowed.*wire_extra_probe"),
        ):
            room = make_mock_room()
            bus = EventBus()
            owner = payload["character"]["player_id"]
            with pytest.raises(ValueError, match=rf"{schema}\.schema\.json.*{diagnostic}"):
                await publish_game_event(room, E.SESSION_INIT, payload, bus, destination_identities=[owner])
            assert bus.drain() == []
            room.local_participant.publish_data.assert_not_called()
