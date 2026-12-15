"""Declarations and settlement use the rules of the persisted structure kind."""

import json
import sys
from types import ModuleType

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance.combat_harness_helpers import pos
from combat.test_spell_damage_lands import load_combat
from combat.test_spell_damage_lands import spell_fight as spell_fight
from livekit.agents.llm import ToolError
from pack_files import pack_file
from voice_condition_fixtures import participant

import ability_registry
import combat_turn
import db_mutations
from combat_spatial import require_spatial
from combat_structures import add_wall, line_blocker
from declaration_payloads import AttackDecl, DefendDecl, MoveDecl
from reshape_payloads import Destination
from structure_kind import StructureKind


@pytest.fixture
def registered_kinds(monkeypatch):
    fixture_manifest = json.loads(pack_file("ability_modules.json").read_text())
    original = ability_registry.admit_ability_modules(fixture_manifest)
    assert all(entry.structure_kind is None for entry in original.registrations)

    def provider(kind: str, *, pass_through: bool, stops: bool, targetable: bool, ac: int, hp: int) -> ModuleType:
        async def contact(session, state, actor, wall, facts, *, conn, sink, progress):
            actor.hp_current -= 7
            return {**facts, "contact_source": wall.id, "contact_hp": actor.hp_current}

        module = ModuleType(f"test_kind_{kind}")
        role = StructureKind(ac, hp, pass_through, stops, targetable, contact)
        module.__dict__["register"] = lambda: ability_registry.AbilityRegistration(kind, structure_kind=lambda: role)
        monkeypatch.setitem(sys.modules, module.__name__, module)
        return module

    screen = provider("screen", pass_through=True, stops=False, targetable=True, ac=15, hp=28)
    gate = provider("gate", pass_through=False, stops=True, targetable=False, ac=17, hp=36)
    lattice = provider("lattice", pass_through=True, stops=True, targetable=False, ac=16, hp=32)
    manifest = {**fixture_manifest, "screen": screen.__name__, "gate": gate.__name__, "lattice": lattice.__name__}
    ability_registry.install(ability_registry.admit_ability_modules(manifest))
    try:
        yield
    finally:
        ability_registry.install(original)


@pytest.mark.usefixtures("registered_kinds")
@pytest.mark.parametrize(
    ("kind", "ac", "hp", "passes", "contacts", "targetable"),
    [
        ("screen", 15, 28, True, False, True),
        ("gate", 17, 36, False, True, False),
        ("lattice", 16, 32, True, True, False),
    ],
)
async def test_registered_wall_rules(spell_fight, kind, ac, hp, passes, contacts, targetable, rolls):
    ctx = spell_fight
    state = ctx.userdata.combat_state
    pid = ctx.userdata.player_id
    require_spatial(state)["positions"]["foe"] = pos(14)
    foe = participant(state, "foe")
    foe.action_pool = [{**foe.action_pool[0], "type": "melee"}]
    wall = add_wall(state, "test-wall", "Barrier", pos(10, -5), pos(10, 5), kind=kind)
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    ctx.userdata.combat_state = state = await load_combat(state.combat_id)
    wall = participant(state, wall.id)
    assert (wall.structure_kind, wall.ac, wall.hp_current, wall.hp_max) == (kind, ac, hp, hp)
    obstacle = line_blocker(state, pid, "foe")
    assert (obstacle.id if obstacle else None) == (None if passes else wall.id)

    defend = DefendDecl(kind="defend", actor_id=pid, reshape=[])
    approach = MoveDecl(
        kind="move",
        actor_id="foe",
        destination=Destination(x=0, y=0, z=0),
        movement_mode="ground",
        nythera_step=False,
        reshape=[],
    )
    if contacts:
        await combat_turn.declare_phase(ctx, [defend, approach])
        packets = (await _resolve_round(ctx))["packets"]
        (movement,) = [p for p in packets if p.get("structure_contact_id") == wall.id]
        assert (movement["contact_source"], movement["contact_hp"]) == (wall.id, 93)
        state = await load_combat(state.combat_id)
        assert participant(state, "foe").hp_current == 93
        assert 10 < require_spatial(state)["positions"]["foe"]["x"] < 14
    else:
        with pytest.raises(ToolError, match="blocked by Barrier"):
            await combat_turn.declare_phase(ctx, [defend, approach])

    strike = AttackDecl(
        kind="attack",
        actor_id="foe",
        action="Scimitar",
        target_id=wall.id,
        held_item_id="",
        rider="",
        quick_fingers_mode="",
        quick_fingers_item="",
        reshape=[],
    )
    if targetable:
        await combat_turn.declare_phase(ctx, [defend, strike])
        with rolls({20: [19], 6: [3]}):
            packets = (await _resolve_round(ctx))["packets"]
        hits = [p for p in packets if p.get("target") == wall.name and p.get("hit")]
        assert len(hits) == 1, packets
        (hit,) = hits
        assert participant(await load_combat(state.combat_id), wall.id).hp_current == hp - hit["damage"] < hp
    else:
        with pytest.raises(ToolError, match="cannot target Barrier"):
            await combat_turn.declare_phase(ctx, [defend, strike])
