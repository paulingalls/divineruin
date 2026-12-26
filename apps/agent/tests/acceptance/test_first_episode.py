# proof-family: sessions
"""The first share starts at the product session entrypoint."""

import json
import re
from datetime import UTC, datetime

import pytest
from acceptance.first_episode_harness import (
    assert_episode_guest_join_snapshot,
    episode,
    until,
)
from livekit.agents import llm

import db
import db_queries
import event_types as E
from creation_deities import DEITIES
from exploration_agent import ExplorationAgent
from patron_passives import effective_hp

# Pins first-share choices, assigned companions, and onboarding.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def mock_combat_agent_factory():
    yield


@pytest.fixture
def stub_creation_companion_grant():
    yield


@pytest.fixture
def stub_companion_hydrate_io():
    yield


@pytest.mark.asyncio
async def test_volunteered_creation(livekit_server, reset_db_pool, tmp_path):
    async with episode(livekit_server, tmp_path) as run:
        for category, value in (
            ("race", "elari"),
            ("class", "rogue"),
            ("deity", "kaelen"),
            ("name", "Vale"),
            ("backstory", "A wanderer."),
        ):
            receipt = await run.turn("set_creation_choice", category=category, value=value)
            assert not receipt.is_error, receipt.output
            progress = json.loads(receipt.output)["progress"]
            assert progress["phase"] == ("calling" if category == "race" else "identity")
        receipt = await run.turn("finalize_character")
        assert not receipt.is_error, receipt.output
        await until(
            lambda: (
                run.session.current_agent.__class__.__name__ == "GuidedSceneAgent"
                and run.guided_agent.beat_id == "arrival"
                and run.packets(E.SESSION_INIT)
                # current_agent is set before the activity can take a turn; its Beat 1 narration proves entry.
                and run.instructed("deliver Beat 1: the Arrival")
            )
        )
        saved = await db_queries.get_player(run.player_id)
        assert saved is not None
        assert (saved["race"], saved["class"], saved["deity"]) == ("elari", "rogue", "kaelen")
        assert saved["divine_favor"]["patron"] == "kaelen"
        assert saved["backstory"] == "A wanderer."
        assert (
            await (await db.get_pool()).fetchval(
                "SELECT count(*) FROM session_members WHERE session_id=$1 AND player_id=$2",
                run.session.userdata.session_id,
                run.player_id,
            )
            == 1
        )
        snapshot = run.packets(E.SESSION_INIT)[0]
        assert snapshot["character"]["name"] == "Vale"
        assert snapshot["character"]["player_id"] == run.player_id
        assert snapshot["world_state"]["time"] == "morning"
        assert run.guided_agent.beat_id == "arrival"
        assert len(run.model.calls) == 6
        assert len(run.model.receipts) == 6
        assert json.loads(receipt.output)["character"]["name"] == "Vale"


ALLOWED = {
    "race": {"human", "elari", "fennick"},
    "class": {"warrior", "mage", "rogue", "cleric"},
    "deity": {"veythar", "kaelen", "kindra", "syrath"},
}


@pytest.mark.asyncio
async def test_creation_entry_and_prompt(livekit_server, reset_db_pool, tmp_path):

    from livekit.agents import llm
    from livekit.agents.llm.utils import build_legacy_openai_schema

    async with episode(livekit_server, tmp_path) as run:
        await until(lambda: run.packets(E.CREATION_CARDS))
        first = run.packets(E.CREATION_CARDS)[0]["cards"]
        assert {card["id"] for card in first} == ALLOWED["class"]
        opening = run.requests[0]
        text = " ".join(item.text_content or "" for item in opening["chat_ctx"].items if hasattr(item, "text_content"))
        assert "what do you reach for when danger comes" in text.lower()
        assert "already visible" in text and "do NOT call push_creation_cards" in text
        prompt = run.session.current_agent.instructions
        assert isinstance(prompt, str)
        assert "calling and a name" in prompt
        assert "query_info" not in prompt
        assert not re.search(r"Awakening|Devotion|all five|Draethar|paladin", prompt)
        tools = run.session.current_agent.tools
        names = set()
        schemas = {}
        for tool in tools:
            assert isinstance(tool, llm.FunctionTool)
            names.add(tool.info.name)
            schemas[tool.info.name] = build_legacy_openai_schema(tool)["function"]
        assert names == {"push_creation_cards", "set_creation_choice", "finalize_character"}
        assert set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", prompt)) <= names
        assert set(schemas["push_creation_cards"]["parameters"]["properties"]["category"]["enum"]) == set(ALLOWED)
        assert "class and name" in schemas["finalize_character"]["description"]


@pytest.mark.asyncio
async def test_creation_cards_and_rejected_choices(livekit_server, reset_db_pool, tmp_path):
    from dataclasses import asdict

    async with episode(livekit_server, tmp_path) as run:
        for category, expected in ALLOWED.items():
            receipt = await run.turn("push_creation_cards", category=category)
            assert not receipt.is_error, receipt.output
            data = json.loads(receipt.output)
            cards = run.packets(E.CREATION_CARDS)[-1]["cards"]
            assert data["count"] == len(data["options"]) == len(cards) == len(expected)
            assert {option["id"] for option in data["options"]} == expected
            assert {card["id"] for card in cards} == expected
            assert all(card["category"] == category and card["description"] and card["image_url"] for card in cards)
            assert all(option["description"] for option in data["options"])
        for category, value in (
            ("race", "draethar"),
            ("class", "paladin"),
            ("deity", "unknown"),
            ("race", "unknown"),
        ):
            assert run.session.userdata.creation_state is not None
            before = asdict(run.session.userdata.creation_state)
            events = len(run.events)
            receipt = await run.turn("set_creation_choice", category=category, value=value)
            assert receipt.is_error, receipt.output
            valid_choices = set(DEITIES) if category == "deity" else ALLOWED[category]
            assert set(receipt.output.split("Valid: ")[1].split(", ")) == valid_choices
            assert asdict(run.session.userdata.creation_state) == before
            assert not [
                event
                for event, _ in run.events[events:]
                if event["type"] in (E.CREATION_CARD_SELECTED, E.CREATION_CARDS)
            ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "calling,patron,companion,source",
    [
        ("warrior", "kaelen", "companion_lira", None),
        ("mage", "veythar", "companion_kael", "arcane"),
        ("rogue", "syrath", "companion_lira", None),
        ("cleric", "kindra", "companion_tam", "divine"),
    ],
)
async def test_calling_and_name_finalize(
    livekit_server, reset_db_pool, tmp_path, calling, patron, companion, source, caplog
):
    import spells

    async with episode(livekit_server, tmp_path, reload_companions=True, preserve=calling == "warrior") as run:
        from companion_profiles import _companion_profiles

        assert set(_companion_profiles) == {"companion_kael", "companion_lira", "companion_tam", "companion_sable"}
        receipt = await run.turn("finalize_character")
        assert receipt.is_error and "class, name" in receipt.output
        assert await db_queries.get_player(run.player_id) == {}
        choices = [("class", calling), ("name", "Vale")]
        if calling == "rogue":
            choices.reverse()
        for index, (category, value) in enumerate(choices):
            receipt = await run.turn("set_creation_choice", category=category, value=value)
            assert not receipt.is_error, receipt.output
            progress = json.loads(receipt.output)
            if index == 0:
                assert progress["guidance"] == f"Remaining: {choices[1][0]}."
                assert progress["progress"]["phase"] == ("identity" if category == "class" else "calling")
                receipt = await run.turn("finalize_character")
                assert receipt.is_error and choices[1][0] in receipt.output
                assert await db_queries.get_player(run.player_id) == {}
            else:
                assert progress["guidance"] == "All choices made. Call finalize_character."
                assert progress["progress"]["race"] is None
                assert progress["progress"]["deity"] is None
        receipt = await run.turn("finalize_character")
        assert not receipt.is_error, receipt.output
        pool = await db.get_pool()
        assert (
            await pool.fetchval(
                "SELECT outcome FROM public.scene_state WHERE player_id=$1 AND scene_id='opening'",
                run.player_id,
            )
            == "arrival"
        )
        await until(
            lambda: (
                run.session.current_agent.__class__.__name__ == "GuidedSceneAgent"
                and run.guided_agent.beat_id == "arrival"
                and run.packets(E.SESSION_INIT)
                # current_agent is set before the activity can take a turn; its Beat 1 narration proves entry.
                and run.instructed("deliver Beat 1: the Arrival")
            )
        )
        assert run.session.current_agent.__class__.__name__ == "GuidedSceneAgent"
        assert run.guided_agent.beat_id == "arrival"
        player = await db_queries.get_player(run.player_id)
        assert player is not None
        assert (player["name"], player["race"], player["class"], player["deity"]) == ("Vale", "human", calling, patron)
        assert player["divine_favor"]["patron"] == patron
        assert player["backstory"] == ""
        payload = run.packets(E.SESSION_INIT)[0]
        # session_init names its recipient: publish_game_event targets the packet by character.player_id.
        projected = effective_hp(player)
        character = payload["character"]
        assert character["player_id"] == run.player_id
        assert (character["name"], character["race"], character["class"], character["deity"]) == (
            "Vale",
            "human",
            calling,
            patron,
        )
        assert character["hp"] == projected
        assert character["temp_hp"] == 0
        assert projected["current"] == projected["max"] == player["hp"]["max"] + (5 if patron == "kaelen" else 0)
        assert payload["companion"]["id"] == player["companion"]["assigned_id"] == companion
        pool = await db.get_pool()
        rows = await pool.fetch("SELECT companion_id FROM companion_relationships WHERE player_id=$1", run.player_id)
        assert [row["companion_id"] for row in rows] == [companion]
        learned = await pool.fetch("SELECT * FROM character_spells WHERE player_id=$1", run.player_id)
        expected = (
            []
            if source is None
            else sorted(
                min(s.id for s in spells.get_spells_by_source(source) if s.spell_tier == tier)
                for tier in ("cantrip", "minor")
            )
        )
        if source:
            from resource_costs import gate_pool
            from rules_engine import attribute_modifier, calculate_max_pools

            maxima = calculate_max_pools(
                player["class"],
                player["level"],
                {key: attribute_modifier(value) for key, value in player["attributes"].items()},
            )
            for key in ("focus", "stamina"):
                maximum = getattr(maxima, key)
                if maximum is None:
                    assert key not in player
                else:
                    assert maximum > 0
                    assert player[key] == {"current": maximum, "max": maximum}
            costed = [spells.get_spell(spell_id) for spell_id in expected if spells.get_spell(spell_id).focus_cost > 0]
            assert costed
            spell = costed[0]
            assert (
                gate_pool(player, "focus", spell.focus_cost, label=spell.name)
                == player["focus"]["max"] - spell.focus_cost
            )
        assert sorted(row["spell_id"] for row in learned) == expected
        assert all(row["is_prepared"] and row["acquisition_track"] == "training" for row in learned)
        exposed = payload["spells"]["core"] + payload["spells"]["learned"]
        assert set(expected) <= {row["spell_id"] for row in exposed}
        assert all(row["is_prepared"] for row in exposed if row["spell_id"] in expected)
        assert len(run.model.calls) == len(run.model.receipts) == 5

        instructions = run.session.current_agent.instructions
        for beat in (1, 2, 3):
            sounds = len(run.packets(E.PLAY_SOUND))
            if beat == 3 and calling == "warrior":
                pool = await db.get_pool()
                await pool.execute("UPDATE players SET data=data-'companion' WHERE player_id=$1", run.player_id)
                failed = await run.turn("advance_guided_beat", companion_choice="accept")
                await pool.execute(
                    "UPDATE players SET data=data || jsonb_build_object('companion', $2::jsonb) WHERE player_id=$1",
                    run.player_id,
                    json.dumps(player["companion"]),
                )
                assert failed.is_error
                assert run.session.current_agent.__class__.__name__ == "GuidedSceneAgent"
                assert run.guided_agent.beat_id == "companion_meeting"
                saved = await db_queries.get_player(run.player_id)
                assert saved is not None
                assert (
                    await pool.fetchval(
                        "SELECT outcome FROM public.scene_state WHERE player_id=$1 AND scene_id='opening'",
                        run.player_id,
                    )
                    == "companion_meeting"
                )
                assert not saved.get("flags", {}).get("companion_met")
                assert run.session.userdata.companion is None
                assert len(run.packets(E.PLAY_SOUND)) == sounds
            snapshot_count = len(run.packets(E.SESSION_INIT))
            receipt = await run.turn("advance_guided_beat", **({"companion_choice": "accept"} if beat == 3 else {}))
            assert not receipt.is_error, receipt.output
            result = json.loads(receipt.output)
            saved = await db_queries.get_player(run.player_id)
            assert saved is not None
            added = run.packets(E.PLAY_SOUND)[sounds:]
            assert [packet["sound_name"] for packet in added] == ["action_advance_guided_beat"]
            if beat < 3:
                next_id = "market" if beat == 1 else "companion_meeting"
                assert result["beat_id"] == result["objective"]["id"] == run.guided_agent.beat_id == next_id
                assert result["objective"]["completion_condition"]
                assert run.session.current_agent.instructions == instructions
            else:
                assert result["guided_scene_complete"] and result["location"] == "accord_market_square"
                await until(lambda snapshot_count=snapshot_count: len(run.packets(E.SESSION_INIT)) > snapshot_count)
                assert run.session.current_agent.__class__.__name__ == "ExplorationAgent"
                assert await pool.fetchval(
                    "SELECT closed FROM public.scene_state WHERE player_id=$1 AND scene_id='opening'", run.player_id
                )
                assert saved["flags"]["companion_met"] is True
                assert "companion_refusal" not in saved["flags"]
                bound = run.session.userdata.companion
                assert bound is not None
                assert bound.id == companion
                active = run.session.current_agent
                assert isinstance(active, ExplorationAgent)
                assert active._agent_type == "city" and active._initial_location == "accord_market_square"
                instructions = active.instructions
                assert isinstance(instructions, str)
                assert bound.name in instructions
                summary = " ".join(
                    item.text_content or "" for item in active.chat_ctx.items if isinstance(item, llm.ChatMessage)
                )
                assert bound.name in summary and "accord_market_square" in summary
                assert "Greyvale quest hook" not in summary
                assert run.session.userdata.location_id == "accord_market_square"
                rows = await pool.fetch(
                    "SELECT companion_id FROM companion_relationships WHERE player_id=$1", run.player_id
                )
                assert [row["companion_id"] for row in rows] == [companion]

        if calling == "warrior":
            from acceptance.rider_walk import finish_first_episode

            await finish_first_episode(run)

    if calling == "warrior":
        from acceptance.first_episode_whisper_harness import cleanup, finish_whisper_walk

        try:
            await finish_whisper_walk(run.player_id, caplog)
        finally:
            await cleanup(run.player_id)


@pytest.mark.asyncio
async def test_episode_guest_receives_join_snapshot(livekit_server, reset_db_pool, tmp_path):
    await assert_episode_guest_join_snapshot(livekit_server, tmp_path)


@pytest.mark.asyncio
async def test_worker_whisper_eligibility(reset_db_pool, caplog):
    from uuid import uuid4

    from acceptance.first_episode_settlement_harness import save_rider_state
    from acceptance.first_episode_whisper_harness import AUDIO, TEXT, Worker, cleanup, observe, set_favor

    import db_mutations
    import db_mutations_divine
    from creation_rules import build_character_data

    ids = []
    worker = Worker()
    try:
        for patron, episode_flag, level, last in (
            ("kaelen", None, 0, 0),
            ("kaelen", "rider", 24, 0),
            ("kaelen", "opening", 0, 0),
            ("none", "complete", 0, 0),
            (None, "complete", 0, 0),
            ("kaelen", "complete", 0, 25),
            ("kaelen", "complete", 25, 0),
        ):
            pid = f"whisper_{uuid4().hex}"
            ids.append(pid)
            data = build_character_data("Vale", "human", "warrior", "kaelen", "", created_at=datetime.now(UTC))
            data["divine_favor"].update(level=level, last_whisper_level=last)
            if patron is None:
                del data["divine_favor"]["patron"]
            else:
                data["divine_favor"]["patron"] = patron
            await db_mutations.create_player(pid, None, data)
            if episode_flag:
                await save_rider_state(
                    pid,
                    closed=episode_flag != "rider",
                    scene_id="opening" if episode_flag == "opening" else "scene_rider_arrival",
                )
        # A whisper spoken live can leave only the recorded favor level.
        await worker.poll(caplog, ticks=2)
        for pid, last in zip(ids[:-1], (0, 0, 0, 0, 0, 25), strict=True):
            await observe(pid, [], pending=[], last=last)
        assert worker.calls == [(ids[-1], "kaelen")]
        await observe(ids[-1], worker.ids, pending=worker.ids, last=25)
        pid = ids[1]
        await set_favor(pid, 25)
        await worker.poll(caplog)
        assert worker.calls == [(ids[-1], "kaelen"), (pid, "kaelen")]
        first = worker.ids[-1]
        await observe(pid, [first], pending=[first], last=25)
        await set_favor(pid, 50)
        await worker.poll(caplog)
        assert len(worker.calls) == 2
        await db_mutations_divine.mark_god_whisper_played(first)
        await set_favor(pid, 49)
        await worker.poll(caplog)
        assert len(worker.calls) == 2
        await set_favor(pid, 50)
        await worker.poll(caplog)
        assert worker.calls == [(ids[-1], "kaelen"), (pid, "kaelen"), (pid, "kaelen")]
        await observe(pid, [first, worker.ids[-1]], pending=worker.ids[-1:], last=50)

        pid = ids[0]
        await save_rider_state(pid, closed=True)
        pending = await db_mutations_divine.create_god_whisper(
            pid, {"deity_id": "kaelen", "narration_text": TEXT, "audio_url": AUDIO, "status": "pending"}
        )
        calls = list(worker.calls)
        await worker.poll(caplog)
        assert worker.calls == calls
        await observe(pid, [pending], pending=[pending], last=0)
        await db_mutations_divine.mark_god_whisper_played(pending)
        await worker.poll(caplog)
        assert worker.calls == calls
        await observe(pid, [pending], pending=[], last=0)
    finally:
        for pid in ids:
            await cleanup(pid)


async def test_worker_retries_unconsumed_scene_whisper(reset_db_pool: str, caplog, monkeypatch) -> None:
    from uuid import uuid4

    from acceptance.first_episode_harness import prepare_persisted_player
    from acceptance.first_episode_settlement_harness import save_rider_state
    from acceptance.first_episode_whisper_harness import Worker, cleanup, observe, set_favor

    player_id = f"retry-scene-{uuid4()}"

    async def fail_generation(player_id: str, deity_id: str) -> str:
        raise RuntimeError("owned generation failure")

    try:
        await prepare_persisted_player(player_id, beat=0)
        await save_rider_state(player_id, closed=True)
        await set_favor(player_id, 24)
        worker = Worker()
        with monkeypatch.context() as patch:
            patch.setattr(worker, "generate", fail_generation)
            await worker.poll(caplog, expected_errors=(f"Failed to generate god whisper for {player_id}",))
        await observe(player_id, [], pending=[], last=0)
        await worker.poll(caplog)
        (whisper_id,) = worker.ids
        await observe(player_id, [whisper_id], pending=[whisper_id], last=0)
    finally:
        await cleanup(player_id)
