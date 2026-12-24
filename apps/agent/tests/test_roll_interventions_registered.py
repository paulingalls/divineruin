import json
import sys
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from _kismet_fate_fixtures import attack, defend, fate_party, game_tools
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from acceptance._capstone_helpers import _build_state, _enemy
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import published_payloads

import db_mutations
from ability_activation_registry import RollIntervention
from ability_registry import AbilityRegistration, admit_ability_modules, install
from activate_tools import activate
from check_tools import check
from combat_death_save import request_death_save
from combat_turn import declare_phase, resolve_phase
from roll_interventions import Keep, settle
from session_data import SessionData

SAVE = {"kind": "save", "save_type": "wisdom", "dc": 15, "effect_on_fail": "frightened"}


def save_packets(session: SessionData) -> list[dict]:
    return [packet for packet in published_payloads(session.room) if packet.get("roll_type") == "saving_throw"]


@pytest.mark.parametrize("kind", ["attack", "save", "death_save"])
async def test_fixture_rolls_resolve_without_an_offer(world: SimpleNamespace, kind: str) -> None:
    session = world.ctx.userdata
    player_id = world.ids[0]
    await configure(world, "kaelen", "mage", hp={"current": 0 if kind == "death_save" else 20, "max": 20})
    call = game_tools(session, check, declare_phase, resolve_phase, request_death_save)
    state = _build_state(player_id, player_id, [_enemy("foe", 30)])
    try:
        if kind == "save":
            with world.rolls({20: [19]}):
                receipt = await call("check", roll=SAVE)
            assert "fate_offer" not in receipt and session.fate_offer is None
            assert (receipt["outcome"], receipt["roll"]) == ("success", 19)
            assert [packet["roll"] for packet in save_packets(session)] == [19]
        else:
            session.combat_state = state
            if kind == "attack":
                await call("declare_phase", declarations=[attack(player_id, "foe"), defend("foe")])
                with world.rolls({20: [19], 8: 4}):
                    receipt = await call("resolve_phase")
                assert "fate_offer" not in receipt and session.fate_offer is None
                packet = receipt["packets"][0]
                assert packet["hit"] and packet["damage"] > 0
                stored = await db_mutations.load_combat_state(state.combat_id)
                assert stored is not None
                foe = stored.get_participant("foe")
                assert foe is not None and foe.hp_current == 30 - packet["damage"]
            else:
                faller = state.get_participant(player_id)
                assert faller is not None
                faller.hp_current, faller.is_fallen = 0, True
                await db_mutations.save_combat_state(state.combat_id, state.to_dict())
                with world.rolls({20: [20]}):
                    receipt = await call("request_death_save")
                assert "fate_offer" not in receipt and session.fate_offer is None
                assert receipt["revived"] and receipt["roll"] == 20
                assert (await row(world, 0))["hp"]["current"] == 1
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


@dataclass(frozen=True)
class ProviderChoices:
    ability_id: str
    actor_id: str

    def choices(self, roller_id: str, die: int | None = None) -> dict[str, tuple[str, ...]]:
        return {self.ability_id: (self.actor_id,)}


def make_provider(ability: str, actor: str, *, flip_to: int | None = None) -> ModuleType:
    module = ModuleType(ability)

    async def candidates(session: SessionData, **kwargs: Any) -> ProviderChoices:
        return ProviderChoices(ability, actor)

    async def choose(session: SessionData, ability_id: str, offer_id: str | None, keep: Keep | None) -> str | tuple:
        offer = session.fate_offer
        if offer is None or offer.id != offer_id or keep is None:
            raise ToolError("Select a current held roll.")
        if flip_to is not None:
            offer.accepted_flip = offer.flip(flip_to)
        return (await settle(session, keep)).tool_result()

    def register() -> AbilityRegistration:
        return AbilityRegistration(key=ability, roll_intervention=RollIntervention((ability,), candidates, choose))

    module.__dict__["register"] = register
    return module


async def test_registered_save_merges_choices_and_routes_activation(
    world: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = world.ctx.userdata
    call = game_tools(session, check, activate)
    fixture = json.loads(pack_file("ability_modules.json").read_text())
    first, second = "test_first_roll_choice", "test_second_roll_choice"
    monkeypatch.setitem(sys.modules, first, make_provider(first, world.ids[0], flip_to=1))
    monkeypatch.setitem(sys.modules, second, make_provider(second, world.ids[1]))
    install(admit_ability_modules({**fixture, first: first, second: second}))
    try:
        with world.rolls({20: [19]}):
            held = await call("check", roll=SAVE)
        assert held.get("fate_offer"), held
        offer = held["fate_offer"]
        assert offer["abilities"] == [
            {"id": first, "eligible_followers": [world.ids[0]]},
            {"id": second, "eligible_followers": [world.ids[1]]},
        ]
        assert not save_packets(session)
        guest = world.ids[1]
        async with fate_party(world) as lifecycle:
            with session._bind_authenticated_actor(guest, 1, lifecycle.require_authorized):
                kept = await call("activate", id=second, offer_id=offer["offer_id"], keep="original")
        assert (kept["outcome"], kept["roll"]) == ("success", 19)
        assert [packet["roll"] for packet in save_packets(session)] == [19]
        assert session.fate_offer is None
    finally:
        install(admit_ability_modules(fixture))
