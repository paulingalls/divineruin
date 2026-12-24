import json
from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from combat._reaction_helpers import _guarded_ally_state
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import make_context, make_db_mod
from voice_condition_fixtures import participant, spatial_record

import abilities
import ability_tools
import db_content_queries
import infusion
import reaction_windows
import wild_shape
from archetypes import get_archetype_chassis
from combat_ability_gate import MARSHAL_RALLY
from combat_ability_save import requires_hostile_target
from conditions import apply_condition

# Certifies speech, hearing and effects across the authored ability catalog.
pytestmark = pytest.mark.pack_acceptance

CONTENT = pack_file("")

ROWS = json.loads((CONTENT / "archetype_abilities.json").read_text())

SEPARATE_ENTRY_POINTS = {"bard_song_of_rest", MARSHAL_RALLY, wild_shape.DRUID_ABILITY}

PACKET_ROWS = [row for row in ROWS if row["id"] not in SEPARATE_ENTRY_POINTS]


def packet_ids(*classes: str) -> list[str]:
    return sorted(row["id"] for row in PACKET_ROWS if row["voice_class"] in classes)


SPEAKERS = packet_ids("both", "source", "preparation", "spell")

LISTENERS = packet_ids("both", "hearing")


async def activate(
    ability_id, *, combat=False, source_silent=False, source_deaf=False, target_deaf=False, variant=None, entry=None
):
    ability = abilities.get_ability(ability_id)
    ctx = make_context(party_member_ids=["player_2"])
    conditions = apply_condition([], "deafened", source="test")
    rows = {
        pid: {
            "player_id": pid,
            "location_id": "accord_guild_hall",
            "hp": {"current": 25, "max": 25},
            "class": ability.archetype_id,
            "level": 20,
            "stamina": {"current": 100},
            "focus": {"current": 100},
            "conditions": conditions if deaf else [],
        }
        for pid, deaf in [("player_1", source_deaf), ("player_2", target_deaf)]
    }
    lookup = nullcontext()
    if ability_id == infusion.ABILITY_ID:
        rows["player_1"]["equipment"] = get_archetype_chassis("artificer").starting_equipment
        warhammer = next(
            item for item in json.loads((CONTENT / "items.json").read_text()) if item["id"] == "warhammer_common"
        )
        lookup = patch.object(db_content_queries, "get_item", AsyncMock(return_value=warhammer))
    if combat:
        state = _guarded_ally_state()
        participant(state, "player_1").conditions = rows["player_1"]["conditions"]
        participant(state, "player_2").conditions = rows["player_2"]["conditions"]
        state.open_window = reaction_windows.open_window_for(
            round_number=1,
            seq=0,
            stage="pre_roll",
            actor_id="goblin_scout_1",
            target_id="player_2",
            action_kind="attack",
            triggers=(ability.window,) if ability.window else ("on_ally_targeted",),
        )
        if source_silent:
            spatial_record(state)["positions"]["player_1"]["x"] = 100
            spatial_record(state)["zones"]["quiet"] = {"kind": "silence", "center_id": "player_1", "radius_ft": 5}
        ctx.userdata.combat_state = state
    db_mod, _ = make_db_mod()
    queries = MagicMock(get_players_for_update=AsyncMock(return_value=rows))
    persistence = MagicMock(
        owns_elective=AsyncMock(return_value=True),
        get_active_variant=AsyncMock(return_value=variant),
        update_player_resources=AsyncMock(),
    )
    mutations = MagicMock(save_many_player_conditions=AsyncMock())
    function = entry or ability_tools._request_ability_activation_impl
    with ctx.userdata._bind_authenticated_actor("player_1", 1, lambda *_: None), lookup:
        try:
            result = await function(
                ctx,
                ability_id,
                target_id="player_2",
                variant_id=variant,
                db_mod=db_mod,
                queries_mod=queries,
                persistence_mod=persistence,
                conditions_mutations_mod=mutations,
            )
        except ToolError:
            persistence.update_player_resources.assert_not_awaited()
            mutations.save_many_player_conditions.assert_not_awaited()
            raise
    return json.loads(result), persistence, queries


@pytest.mark.parametrize("ability_id", SPEAKERS)
@pytest.mark.asyncio
async def test_unlocked_packet_requires_source_speech_for_activatable_abilities(ability_id):
    expected = "needs a foe" if requires_hostile_target(abilities.get_ability(ability_id)) else r"silenced|speak"
    with pytest.raises(ToolError, match=expected):
        await activate(
            ability_id, combat=True, source_silent=True, entry=ability_tools._request_ability_activation_unlocked
        )


@pytest.mark.parametrize("ability_id", LISTENERS)
@pytest.mark.asyncio
async def test_actual_ooc_packets_require_target_hearing_and_lock_target(ability_id):
    expected = "needs a foe" if requires_hostile_target(abilities.get_ability(ability_id)) else r"hear|eligible"
    with pytest.raises(ToolError, match=expected):
        await activate(ability_id, target_deaf=True)


@pytest.mark.parametrize("ability_id", sorted(row["id"] for row in PACKET_ROWS))
@pytest.mark.asyncio
async def test_existing_eligible_packets_preserve_authored_effect(ability_id):
    if requires_hostile_target(abilities.get_ability(ability_id)):
        with pytest.raises(ToolError, match="needs a foe"):
            await activate(ability_id)
        return
    result, _, queries = await activate(ability_id, source_deaf=True)
    assert result["effect"] == abilities.get_ability(ability_id).effect
    assert result["narration_cue"]
    if ability_id in LISTENERS:
        assert queries.get_players_for_update.call_args.args[0] == ["player_1", "player_2"]


@pytest.mark.parametrize("ability_id", packet_ids("preparation", "source"))
@pytest.mark.asyncio
async def test_source_only_and_preparation_packets_do_not_invent_self_hearing(ability_id):
    result, _, _ = await activate(ability_id, source_deaf=True, target_deaf=True)
    assert result["effect"]


@pytest.mark.parametrize("ability_id", ["guardian_inspiring_presence", "beastmaster_command_companion"])
@pytest.mark.asyncio
async def test_authored_nonspoken_sources_remain_usable_when_silenced(ability_id):
    result, _, _ = await activate(
        ability_id,
        combat=True,
        source_silent=True,
        source_deaf=True,
        entry=ability_tools._request_ability_activation_unlocked,
    )
    assert result["effect"] == abilities.get_ability(ability_id).effect
