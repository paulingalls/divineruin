# proof-family: world
"""Episode settlement is owned by the combat engine, on every terminal outcome."""

import json

import pytest
from acceptance.first_episode_settlement_harness import assert_settled
from acceptance.first_episode_settlement_harness import fragment_player as fragment_player
from authored_event_fixture import authored_event, install_events

import db_queries
import db_quest_queries
from combat_end import end_combat
from mode_tools import enter_mode
from quest_tools import update_quest


def assert_aftermath(receipt, *recipients):
    [cue] = json.loads(receipt)["authored_events"]["cues"]
    assert "The oilcloth has slipped." in cue["description"]
    assert set(cue["recipients"]) == set(recipients)
    assert cue["items_granted"] == [
        {"item_id": "greyvale_veil_fragment", "item_name": "Veil Fragment", "recipients": list(recipients)}
    ]


# Exercises the authored fragment and Greyvale quest settlement.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("outcome", ["victory", "defeat", "fled"])
async def test_standalone_settlement(fragment_player, outcome):
    ctx = await fragment_player()
    cs = ctx.userdata.combat_state
    combat_id = cs.combat_id
    if outcome == "victory":
        for actor in cs.participants:
            if actor.type == "enemy":
                actor.hp_current = 0
                actor.is_fallen = True
    event = authored_event("", "The oilcloth stirs.", trigger={"moments": ["quest_stage_changed"]})
    async with install_events(event):
        agent, receipt = await end_combat(ctx, outcome)
    [summary] = agent.chat_ctx.messages()
    assert summary.text_content.count(event["description"]) == 0
    assert_aftermath(receipt, ctx.userdata.primary_player_id)
    await assert_settled(ctx)
    import db_mutations

    assert await db_mutations.load_combat_state(combat_id) is None
    if outcome == "defeat":
        player = await db_queries.get_player(ctx.userdata.player_id)
        assert player is not None
        assert player["hp"]["current"] > 0
        assert ctx.userdata.location_id == player["location_id"]


async def test_replay_preserves_fragment_and_advanced_quest(fragment_player):
    ctx = await fragment_player()
    await end_combat(ctx, "fled")
    await assert_settled(ctx)
    await update_quest(ctx, "greyvale_anomaly", 1)
    ctx.userdata.location_id = "accord_guild_infirmary"
    await enter_mode(ctx, "combat", "fragment_shade", "Replay")
    await end_combat(ctx, "fled")
    await assert_settled(ctx, stage=1)
    from sample_fixtures import published_payloads

    import event_types as E

    assert (
        sum(
            p["type"] == E.ITEM_ACQUIRED and p.get("item_id") == "greyvale_veil_fragment"
            for p in published_payloads(ctx.userdata.room)
        )
        == 1
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"location": "accord_market_square"},
        {"receipt": None},
        {"receipt": "complete"},
        {"encounter": "shade_cluster"},
    ],
)
async def test_unrelated_fight_does_not_start_episode(fragment_player, overrides):
    ctx = await fragment_player(**overrides)
    _, receipt = await end_combat(ctx, "fled")
    assert "authored_events" not in json.loads(receipt)
    assert await db_quest_queries.get_player_quest(ctx.userdata.player_id, "greyvale_anomaly") is None
    inventory = await db_queries.get_player_inventory(ctx.userdata.player_id)
    assert not any(row["id"] == "greyvale_veil_fragment" for row in inventory)


@pytest.mark.parametrize("outcome", ["victory", "defeat", "deescalated"])
async def test_automatic_wrap_settlement(fragment_player, outcome):
    from unittest.mock import patch

    from acceptance._capstone_helpers import _d20
    from acceptance.first_episode_settlement_harness import declarations, drain

    import db
    from combat_death_save import request_death_save

    ctx = await fragment_player(archetype="diplomat" if outcome == "deescalated" else "warrior")
    cs = ctx.userdata.combat_state
    if outcome == "defeat":
        for actor in cs.participants:
            if actor.type != "enemy":
                actor.hp_current = 0
                actor.is_fallen = True
        cs.get_participant(ctx.userdata.player_id).death_save_failures = 2
        with patch("combat_resolution.dice_roll", return_value=_d20(1)):
            await request_death_save(ctx, ctx.userdata.player_id)
    if outcome == "deescalated":
        pool = await db.get_pool()
        await pool.execute(
            "UPDATE players SET data=jsonb_set(jsonb_set(data, '{focus}', '{\"current\":12,\"max\":12}'), '{attributes,charisma}', '22') WHERE player_id=$1",
            ctx.userdata.player_id,
        )
    result = None
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        for _ in range(12):
            await declarations(ctx, argue=outcome == "deescalated")
            result = await drain(ctx)
            if isinstance(result, tuple):
                break
    assert isinstance(result, tuple)
    assert json.loads(result[1])["outcome"] == outcome
    assert_aftermath(result[1], ctx.userdata.primary_player_id)
    await assert_settled(ctx)


async def test_seeded_rider_instructions_and_retained_events(reset_db_pool):

    import db_content_queries

    scene = await db_content_queries.get_scene("scene_rider_arrival")
    assert scene is not None
    instructions = scene["instructions"]
    assert 'enter_mode(mode="combat", encounter_id="fragment_shade")' in instructions
    assert "accord_guild_infirmary" in instructions
    assert all(
        cue in instructions + scene["aftermath"]
        for cue in ("oilcloth", "Sound thins", "One shade", "After the fight", "Torin", "north")
    )
    assert scene["beats"] and all(beat["companion_hints"] for beat in scene["beats"])


async def test_present_guest_gets_fragment_without_resetting_the_hosts_quest(fragment_player, monkeypatch):
    from acceptance._gate_party import connect_gate_party
    from acceptance.first_episode_harness import store_opening_progress
    from acceptance.first_episode_settlement_harness import rider_state
    from quest_fixtures import stored_quest_progress
    from sample_fixtures import published_payloads

    import event_types as E
    from db_mutations import set_player_quest
    from movement_tools import move_player

    ctx = await fragment_player(fight=False)
    guest = await fragment_player(receipt=None, fight=False)
    host_id, guest_id = ctx.userdata.primary_player_id, guest.userdata.primary_player_id
    quest = "greyvale_anomaly"
    await set_player_quest(host_id, quest, await stored_quest_progress(quest, 0))
    await update_quest(ctx, quest, 1)
    lifecycle, participant = await connect_gate_party(ctx.userdata, host_id, guest_id, monkeypatch)
    try:
        await enter_mode(ctx, "combat", "fragment_shade", "The oilcloth bundle")
        _, receipt = await end_combat(ctx, "fled")
    finally:
        lifecycle._on_disconnected(participant)
    assert_aftermath(receipt, host_id, guest_id)
    progress = await db_quest_queries.get_player_quest(host_id, quest)
    assert progress and len(progress["completed_stages"]) == 1
    assert (await rider_state(guest_id)).closed
    packets = published_payloads(ctx.userdata.room)
    assert {p["player_id"] for p in packets if p["type"] == E.ITEM_ACQUIRED} == {host_id, guest_id}
    for pid in (host_id, guest_id):
        [fragment] = [
            row for row in await db_queries.get_player_inventory(pid) if row["id"] == "greyvale_veil_fragment"
        ]
        assert fragment["slot_info"]["quantity"] == 1 and not fragment["tainted"]
        assert ctx.userdata.player_summary_metrics[pid]["items_found"] == ["Veil Fragment"]
        assert any(p["type"] == E.INVENTORY_UPDATED and p["player_id"] == pid for p in packets)
    [start] = [p for p in packets if p["type"] == E.QUEST_UPDATED and p["new_stage"] == 0]
    assert set(start["members"]) == {guest_id}
    # The host is already past stage 0, so a guest's start must not rewind the host's own record.
    companion = ctx.userdata.companion
    assert companion is not None and start["objective"] not in " ".join(companion.session_memories)
    assert not any("advanced to stage 0" in event for event in ctx.userdata.recent_events)
    await store_opening_progress(guest_id, closed=True)
    for destination in ("accord_guild_hall", "accord_market_square"):
        assert "authored_events" not in await move_player(guest, destination)
    await update_quest(guest, quest, 1)
    progress = await db_quest_queries.get_player_quest(guest_id, quest)
    assert progress and len(progress["completed_stages"]) == 1

    new_host = await fragment_player(receipt=None, fight=False, location="accord_guild_hall")
    new_host_id = new_host.userdata.primary_player_id
    lifecycle, participant = await connect_gate_party(new_host.userdata, new_host_id, guest_id, monkeypatch)
    try:
        # Only the guest has finished onboarding on the first crossing.
        result = await move_player(new_host, "accord_market_square")
        assert "authored_events" not in result
        await move_player(new_host, "accord_guild_hall")
        await store_opening_progress(new_host_id, closed=True)
        result = await move_player(new_host, "accord_market_square")
        [arrival] = json.loads(result)["authored_events"]["cues"]
        assert "Hooves stumble over the square cobbles." in arrival["description"]
        assert arrival["recipients"] == [new_host_id]
        assert (await rider_state(guest_id)).closed
    finally:
        lifecycle._on_disconnected(participant)


async def test_questless_guest_does_not_enable_rider_for_host_with_active_quest(fragment_player, monkeypatch):
    from acceptance._gate_party import connect_gate_party
    from acceptance.first_episode_harness import store_opening_progress
    from acceptance.first_episode_settlement_harness import rider_state
    from quest_fixtures import stored_quest_progress

    from db_mutations import set_player_quest
    from movement_tools import move_player

    host = await fragment_player(receipt=None, fight=False, location="accord_guild_hall")
    guest = await fragment_player(receipt=None, fight=False)
    host_id, guest_id = host.userdata.primary_player_id, guest.userdata.primary_player_id
    await store_opening_progress(host_id, closed=True)
    await set_player_quest(host_id, "investigate_aldric", await stored_quest_progress("investigate_aldric", 0))
    lifecycle, participant = await connect_gate_party(host.userdata, host_id, guest_id, monkeypatch)
    try:
        assert host.userdata.present_member_ids == (host_id, guest_id)
        assert not await db_quest_queries.get_active_player_quests(guest_id)
        assert "authored_events" not in await move_player(host, "accord_market_square")
        assert (await rider_state(host_id)).outcome is None
    finally:
        lifecycle._on_disconnected(participant)


async def test_disconnected_guest_can_later_start_the_rider_scene(fragment_player, monkeypatch):
    from acceptance._gate_party import connect_gate_party
    from acceptance.first_episode_harness import store_opening_progress
    from acceptance.first_episode_settlement_harness import rider_state
    from quest_fixtures import stored_quest_progress

    from db_mutations import set_player_quest
    from movement_tools import move_player

    host = await fragment_player(fight=False)
    guest = await fragment_player(receipt=None, fight=False)
    host_id, guest_id = host.userdata.primary_player_id, guest.userdata.primary_player_id
    lifecycle, participant = await connect_gate_party(host.userdata, host_id, guest_id, monkeypatch)
    await enter_mode(host, "combat", "fragment_shade", "The oilcloth bundle")
    lifecycle._on_disconnected(participant)
    _, receipt = await end_combat(host, "fled")
    assert_aftermath(receipt, host_id)
    assert (await rider_state(guest_id)).outcome is None
    assert await db_quest_queries.get_player_quest(guest_id, "greyvale_anomaly") is None
    assert not any(item["id"] == "greyvale_veil_fragment" for item in await db_queries.get_player_inventory(guest_id))

    await store_opening_progress(guest_id, closed=True)
    # A finished quest leaves the player free to meet the rider.
    finished = await stored_quest_progress("investigate_aldric", 0, status="completed")
    await set_player_quest(guest_id, "investigate_aldric", finished)
    await move_player(guest, "accord_guild_hall")
    arrived = await move_player(guest, "accord_market_square")
    [cue] = json.loads(arrived)["authored_events"]["cues"]
    assert "Hooves stumble over the square cobbles." in cue["description"]
    assert cue["recipients"] == [guest_id]


async def test_open_rider_scene_guides_only_its_authored_rooms(fragment_player):
    from acceptance.first_episode_settlement_harness import save_rider_state

    from hollowed_hallucinations import HallucinationSelections
    from scene_beat_hints import hint_scene
    from warm_layer import gather_warm_layer

    ctx = await fragment_player(fight=False)
    sd = ctx.userdata

    async def guided(location_id):
        sd.location_id = location_id
        layer = await gather_warm_layer(sd, sd.primary_player_id, object(), HallucinationSelections())
        assert layer is not None
        hinted = hint_scene(layer.scene_cache, location_id, layer.open_scene_ids) is not None
        assert ("Hooves stumble over the square cobbles." in layer.text) is hinted
        return hinted

    assert await guided("accord_market_square") and await guided("accord_guild_infirmary")
    assert not await guided("accord_guild_hall")
    await save_rider_state(sd.primary_player_id, closed=True)
    assert not await guided("accord_market_square")
