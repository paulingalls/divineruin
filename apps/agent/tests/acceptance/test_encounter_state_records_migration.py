# proof-family: combat
"""Saved encounter images cross the SQL migration and production loader."""

import json
import re
from copy import deepcopy
from pathlib import Path

import asyncpg
import pytest
from acceptance import test_architect_reentry, test_choir_fight
from acceptance.choir_harness import ChoirFight, ability, defend
from acceptance.combat_harness_helpers import declare, fresh_session, pos, strike
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, reopen
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_architect_terrain import move, play
from acceptance.test_choir_fight import finish_round
from acceptance.test_still_anchors import enter as enter_still
from acceptance.test_still_anchors import search_round, spell
from acceptance.test_still_anchors import still as still

import architect_scene
import combat_spatial
import db_mutations
import db_queries
import still_scene
from combat_state import CombatState
from spell_voice_rules import is_silenced

architect = test_architect_reentry.fight
choir = test_choir_fight.fight

pytestmark = pytest.mark.pack_acceptance

LEGACY = {
    "architect_encounter": None,
    "choir_encounter": None,
    "still_encounter": None,
    "choir_silences": {},
}


@pytest.fixture
async def ordinary(reset_db_pool):
    harness = GnasherHarness()
    try:
        await harness.prepare((4,), companion=None)
        await harness.command("enter_mode", {"mode": "combat", "encounter_id": harness.encounter_id})
        yield harness
    finally:
        await harness.close()


@pytest.mark.parametrize("key", LEGACY)
@pytest.mark.parametrize("nested", [False, True])
async def test_legacy_key_is_named_by_saved_image_loader(ordinary, key, nested):
    state = await ordinary.reload()
    data = state.to_dict()
    image = data["round_checkpoints"][0]["combat"] if nested else data
    image[key] = LEGACY[key]
    await db_mutations.save_combat_state(state.combat_id, data)
    with pytest.raises(ValueError, match=re.escape(key)):
        await db_mutations.load_combat_state(state.combat_id)


@pytest.mark.parametrize(
    ("key", "value", "diagnostic"),
    [
        ("unknown_family", {}, "Unregistered encounter record key 'unknown_family'"),
        ("architect", None, "Null encounter record for 'architect'"),
    ],
)
async def test_invalid_family_map_entries_are_refused(ordinary, key, value, diagnostic):
    state = await ordinary.reload()
    data = state.to_dict()
    data["family_records"][key] = value
    await db_mutations.save_combat_state(state.combat_id, data)
    with pytest.raises(ValueError, match=diagnostic):
        await db_mutations.load_combat_state(state.combat_id)


def historical_image(image: dict) -> dict:
    old = deepcopy(image)
    records = old.pop("family_records")
    choir = records.get("choir")
    silences = choir.pop("silences") if choir is not None else {}
    old.update(
        architect_encounter=records.get("architect"),
        still_encounter=records.get("still"),
        choir_encounter=choir,
        choir_silences=silences,
    )
    return old


async def migrate(pool: asyncpg.Pool) -> None:
    migration = Path(__file__).resolve().parents[4] / "scripts/migrations/095_encounter_state_records.sql"
    await pool.execute(migration.read_text())


async def migrate_live(harness: GnasherHarness) -> CombatState:
    state = await harness.reload()
    saved = json.loads(
        await harness.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", state.combat_id)
    )
    old = historical_image(saved)
    for checkpoint in old["round_checkpoints"]:
        checkpoint["combat"] = historical_image(checkpoint["combat"])
    await db_mutations.save_combat_state(state.combat_id, old)
    with pytest.raises(ValueError, match="Legacy encounter record key"):
        await db_mutations.load_combat_state(state.combat_id)

    await migrate(harness.pool)

    restored = await db_mutations.load_combat_state(state.combat_id)
    assert restored is not None
    assert restored.round_checkpoints == saved["round_checkpoints"]
    current = await harness.pool.fetchval("SELECT data FROM combat_instances WHERE combat_id=$1", state.combat_id)
    assert json.loads(current) == saved
    return restored


async def migrate_receipt(harness: GnasherHarness, key: str, receipt: dict) -> None:
    player_id = harness.players[0]
    await db_mutations.set_player_flag(
        player_id, key, json.dumps({**receipt, "snapshot": historical_image(receipt["snapshot"])})
    )
    await db_mutations.set_player_flag(player_id, "unrelated_flag", "keep")
    await migrate(harness.pool)
    player = await db_queries.get_player(player_id)
    assert player is not None
    assert json.loads(player["flags"][key]) == receipt
    assert player["flags"]["unrelated_flag"] == "keep"


async def test_architect_live_and_dormant_images_migrate(architect, rolls):
    state = await architect.reload()
    player = architect.players[0]
    owner = state.family_records["architect"]["owner_id"]
    combat_spatial.place(state, player, pos(25))
    await architect.persist()
    floor = {"kind": "open_floor", "min": pos(24, -5), "max": pos(29, 5)}
    with rolls({20: [1], 6: [4, 4]}):
        change = await play(architect, owner, defend(player), {**defend(owner), "reshape": [floor]})
    [reshape] = change["reshape"]
    assert reshape["targets"] == [player]
    restored = await migrate_live(architect)
    assert restored.round_checkpoints[-1]["combat"]["family_records"]["architect"]["pits"] == {
        player: reshape["section_id"]
    }
    await fresh_session(architect, restored)
    receipt = await play(architect, player, move(player, pos(20)), defend(owner))
    assert receipt["left_pit"] and receipt["moved_ft"] == 0

    await architect.command("end_combat", {"outcome": "fled"})
    dormant = architect_scene.read(await db_queries.get_player(player), WORKS)
    assert dormant is not None
    await migrate_receipt(architect, architect_scene.key(WORKS), dormant)
    await reopen(architect)
    reentered = await enter_architect(architect)
    assert (
        reentered.family_records["architect"]["floors"] == dormant["snapshot"]["family_records"]["architect"]["floors"]
    )


async def test_choir_images_migrate_receipts_and_silence(choir: ChoirFight, rolls):
    await choir.enter()
    target = choir.players[0]
    await choir.declare(
        [
            {"kind": "interact", "actor_id": target, "action": "choir_search_arcana"},
            ability(choir.owner_id, "Silence Void", target),
        ]
    )
    with rolls({20: 20}):
        packets = await choir.drain()
    [created] = [packet for packet in packets if "silence_zone" in packet]
    zone = created["silence_zone"]
    restored = await migrate_live(choir)
    record = restored.family_records["choir"]
    assert record["phase"] == "exposed" and record["aura_receipts"]
    assert restored.round_checkpoints[-1]["combat"]["family_records"]["choir"]["silences"] == record["silences"]
    assert is_silenced(restored, target)
    owner = restored.get_participant(choir.owner_id)
    assert owner is not None and owner.family_marks.get("choir", {}).get("suppression")
    await fresh_session(choir, restored)
    facts = await choir.command("query_info", {"kind": "combat"})
    assert facts["choir"]["phase"] == "exposed"
    while choir.state.round_number < record["silences"][zone]["expires_round"]:
        with rolls({20: 20}):
            await finish_round(choir, defend(choir.owner_id))
    assert zone not in combat_spatial.require_spatial(choir.state)["zones"]
    assert zone not in choir.encounter["silences"]


async def test_still_live_and_dormant_images_migrate(still, rolls):
    entry, state = await enter_still(still)
    anchor = state.family_records["still"]["anchor_ids"][0]
    await search_round(still, entry["still"]["search_actions"][0], rolls=rolls)
    await declare(still, **strike(anchor))
    with rolls({20: [1], 6: 5}):
        packets = await still.drain()
    assert any(packet.get("hit") is False for packet in packets)
    restored = await migrate_live(still)
    assert (
        restored.round_checkpoints[-1]["combat"]["family_records"]["still"]["pending_rejection"]["anchor_id"] == anchor
    )
    await fresh_session(still, restored)
    facts = await still.command("query_info", {"kind": "combat"})
    assert facts["still"]["pending_rejection_anchor_id"] == anchor
    record = restored.family_records["still"]
    assert facts["still"]["illusion"] == record["illusion"]
    assert record["illusion"]["round"] == restored.round_number
    owner = record["owner_id"]
    await declare(still, actor_id=owner, **spell("Rejection"))
    with rolls({20: 20, 6: 5}):
        packets = await still.drain()
    [rejection] = [packet for packet in packets if packet.get("action") == "Rejection"]
    assert rejection["origin_anchor_id"] == anchor
    record = (await still.reload()).family_records["still"]

    await still.command("end_combat", {"outcome": "fled"})
    player = still.players[0]
    dormant = still_scene.read(await db_queries.get_player(player), restored.location_id)
    assert dormant is not None
    await migrate_receipt(still, still_scene.key(restored.location_id), dormant)
    await fresh_session(still)
    _, reentered = await enter_still(still)
    assert reentered.family_records["still"] == {**record, "illusion": None}


async def test_ordinary_image_migrates_without_activating_a_family(ordinary):
    restored = await migrate_live(ordinary)
    assert restored.family_records == {}
    assert restored.encounter_id == "ruins_gnasher_pair"
    await fresh_session(ordinary, restored)
    await declare(ordinary, kind="defend", reshape=[])
    packets = await ordinary.drain()
    assert any(packet["actor_id"] == ordinary.players[0] and packet["resolved"] for packet in packets)
