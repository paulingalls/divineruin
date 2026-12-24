"""Encounter damage clauses at the registered combat and checkpoint boundaries."""

from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import asyncpg
import pytest
from _kismet_fate_fixtures import attack, defend, game_tools
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import world as world
from acceptance._capstone_helpers import _build_state, _d20, _damage_die, _enemy, _player
from combat.test_handle_hp_zero import _hollowed
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads
from voice_condition_fixtures import participant, place_actors
from weapon_fixtures import DAGGER, QUARTERSTAFF, SHORTBOW

import db_mutations
import encounter_facts
from _gods_content import load_gods
from activate_tools import activate
from combat_state import CombatState
from combat_structures import add_wall
from combat_turn import declare_phase, resolve_phase
from condition_restrictions import cannot_act
from query_tools import query_info

# Exercises Mortaen's Last Vigil and Kismet's Threaded Blade.
pytestmark = pytest.mark.pack_acceptance

MORTAEN = "mortaen_last_vigil"
KISMET = "kismet_threaded_blade"
GOBLIN, OTHER = "goblin_one", "goblin_two"
PRIOR = {"ally_downers": [], "attacked": [], "death_save_success_round": {}, "misses": {}, "once_spent": {}}
EMPTY = {**PRIOR, "opening_actors": {}, "party_aggressors": {}, "rally_pending": {}, "yielded_ally_attackers": []}


@contextmanager
def dice(*faces: int) -> Iterator[None]:
    with (
        patch("check_resolution.dice_roll", side_effect=[_d20(face) for face in faces]),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(5)),
    ):
        yield


class Fight:
    def __init__(self, world: SimpleNamespace) -> None:
        self.hero, self.ally = world.ids
        self.session = world.ctx.userdata
        self.call = game_tools(self.session, declare_phase, resolve_phase, activate, query_info)
        self.combat_id = self.hero

    async def reload(self) -> CombatState:
        saved = await db_mutations.load_combat_state(self.combat_id)
        assert saved is not None
        self.session.combat_state = saved
        return saved

    async def declare(self, *strikes: dict) -> None:
        actors = {strike["actor_id"] for strike in strikes}
        state = self.session.combat_state
        others = [
            defend(pid)
            for pid in state.initiative_order
            if pid not in actors and not cannot_act(participant(state, pid).conditions)
        ]
        await self.call("declare_phase", declarations=[*strikes, *others])

    async def round(
        self, *strikes: dict, faces: tuple[int, ...] = (15,), roll_scope: AbstractContextManager[None] | None = None
    ) -> list[dict]:
        await self.declare(*strikes)
        packets = []
        with roll_scope if roll_scope is not None else dice(*faces):
            for _ in range(5):
                result = await self.call("resolve_phase")
                packets.extend(result.get("packets", []))
                if result["beat"] == "declaration":
                    await self.reload()
                    return packets
        raise AssertionError("round did not wrap")

    async def hit(self, clause: str | None, target: str = GOBLIN, *, weapon: str = DAGGER["name"]) -> None:
        before = participant(self.session.combat_state, target).hp_current
        packets = await self.round({**attack(self.hero, target), "action": weapon})
        packet = next(p for p in packets if p["actor_id"] == self.hero)
        damage = 6 if clause else 5
        assert packet["damage"] == damage
        assert participant(self.session.combat_state, target).hp_current == before - damage
        receipt = [e for e in published_payloads(self.session.room) if e.get("roll_type") == "attack"][-1]
        expected = (1, "slashing", clause) if clause else (None, None, None)
        keys = ("synergy_damage", "synergy_damage_type", "synergy_clause_id")
        assert [tuple(got.get(k) or None for k in keys) for got in (packet, receipt)] == [expected] * 2


@asynccontextmanager
async def fight(
    world: SimpleNamespace,
    patron: str,
    *,
    archetype: str = "warrior",
    ally_patron: str = "thyra",
    ally_hp: int = 5,
    goblin_hp: int = 50,
    hollowed: bool = False,
    extra: bool = False,
) -> AsyncIterator[Fight]:
    f = Fight(world)
    gifts = {key: {"spent": True} for key in ("kismet_fates_thread", "kismet_lucky")}
    await configure(world, patron, archetype, level=5, flags={"extra_attack": extra}, patron_gifts=gifts)
    await configure(world, ally_patron, "warrior", index=1, hp={"current": ally_hp, "max": 20})
    state = _build_state(f.combat_id, f.hero, [_enemy(OTHER, 50), _enemy(GOBLIN, goblin_hp)])
    hero = participant(state, f.hero)
    hero.archetype_id, hero.level = archetype, 5
    hero.enhancers = ["extra_attack"] if extra else []
    if archetype == "druid":
        hero.action_pool[0] = dict(QUARTERSTAFF)
    hero.action_pool.append(dict(SHORTBOW))
    ally = _player(f.ally, ally_hp)
    ally.hp_max, ally.conditions = 20, (_hollowed(2) if hollowed else [])
    state.participants.append(ally)
    state.initiative_order.insert(1, f.ally)
    place_actors(state)
    f.session.combat_state = state
    try:
        yield f
    finally:
        await db_mutations.delete_combat_state(f.combat_id)


def goblin_strike(attacker: str, ally: str) -> dict:
    return {**attack(attacker, ally), "action": "Scimitar"}


async def catalog_clause(f: Fight, patron: str, clause: str) -> None:
    authored = next(g for g in load_gods() if g["god_id"] == patron)["layer_4_synergy_matrix"]["warrior"]
    assert (await f.call("query_info", kind="patron"))["synergy"] == authored
    assert authored["type"] == "divine"
    rows = [(c["status"], c["resolution"], c.get("implementation_id")) for c in authored["clauses"]]
    assert rows == [("active", "engine", clause)]


async def mortaen_vigil(world: SimpleNamespace) -> None:
    async with fight(world, "mortaen") as f:
        await f.round(goblin_strike(GOBLIN, f.ally))
        assert participant(f.session.combat_state, f.ally).hp_current == 0
        await f.hit(MORTAEN)
        assert f.session.combat_state.encounter_facts == {
            **EMPTY,
            "opening_actors": {GOBLIN: GOBLIN},
            "ally_downers": [GOBLIN],
            "attacked": [f.ally, GOBLIN],
            "party_aggressors": {GOBLIN: [f.ally]},
        }
        await catalog_clause(f, "mortaen", MORTAEN)


async def kismet_blade(world: SimpleNamespace) -> None:
    async with fight(world, "kismet") as f:
        for _ in range(2):
            await f.round(attack(f.hero, GOBLIN), faces=(1,))
        assert f.session.combat_state.encounter_facts["misses"] == {f.hero: [GOBLIN]}
        await f.hit(KISMET)
        assert f.session.combat_state.encounter_facts["once_spent"] == {KISMET: [f.hero]}
        await f.hit(None)
        assert f.session.combat_state.encounter_facts["once_spent"] == {KISMET: [f.hero]}
        await catalog_clause(f, "kismet", KISMET)


IMPLEMENTATION = "patron_synergy_combat:encounter_damage_clause"
SCENARIOS = {MORTAEN: (IMPLEMENTATION, mortaen_vigil, [()]), KISMET: (IMPLEMENTATION, kismet_blade, [()])}


@pytest.mark.parametrize("control", ["other", "kaelen", "hollowed", "already_fallen", "hostile_fall"])
async def test_vigil_controls(world: SimpleNamespace, control: str) -> None:
    patron = "kaelen" if control == "kaelen" else "mortaen"
    ally_hp, goblin_hp = (10 if control == "other" else 5), (5 if control == "hostile_fall" else 50)
    async with fight(world, patron, ally_hp=ally_hp, goblin_hp=goblin_hp, hollowed=control == "hollowed") as f:
        if control == "hostile_fall":
            await f.round(attack(f.hero, GOBLIN))
            assert participant(f.session.combat_state, GOBLIN).is_fallen
        elif control == "other":
            await f.round(goblin_strike(OTHER, f.ally), goblin_strike(GOBLIN, f.ally), faces=(15, 15))
        else:
            await f.round(goblin_strike(GOBLIN, f.ally))
        if control == "already_fallen":
            packets = await f.round(goblin_strike(OTHER, f.ally))
            assert any(p.get("hit") for p in packets if p["actor_id"] == OTHER)
        if control == "hollowed":
            assert participant(f.session.combat_state, f.ally).type == "temporary_hollowed"
        downers = [] if control in ("hollowed", "hostile_fall") else [GOBLIN]
        assert f.session.combat_state.encounter_facts["ally_downers"] == downers
        if control in ("other", "kaelen", "hollowed"):
            await f.hit(None, OTHER if control == "other" else GOBLIN)


@pytest.mark.parametrize("control", ["ranged", "other_target", "other_attacker", "non_warrior"])
async def test_blade_controls(world: SimpleNamespace, control: str) -> None:
    async with fight(world, "kismet", archetype="mage" if control == "non_warrior" else "warrior") as f:
        await f.round(attack(f.ally if control == "other_attacker" else f.hero, GOBLIN), faces=(1,))
        await f.hit(
            None,
            {"other_target": OTHER}.get(control, GOBLIN),
            weapon=SHORTBOW["name"] if control == "ranged" else DAGGER["name"],
        )
        assert f.session.combat_state.encounter_facts["once_spent"] == {}
        if control != "non_warrior":
            if control == "other_attacker":
                await f.round(attack(f.hero, GOBLIN), faces=(1,))
            await f.hit(KISMET)


async def test_blade_extra_attack(world: SimpleNamespace) -> None:
    async with fight(world, "kismet", extra=True) as f:
        packets = await f.round(attack(f.hero, GOBLIN), faces=(1, 15))
        packet = next(p for p in packets if p["actor_id"] == f.hero)
        assert [s["damage"] for s in packet["attacks"]] == [0, 6]
        assert (packet["synergy_damage"], packet["synergy_clause_id"]) == (1, KISMET)
        assert f.session.combat_state.encounter_facts["once_spent"] == {KISMET: [f.hero]}


async def test_blade_fate_hold(world: SimpleNamespace) -> None:
    async with fight(world, "kismet") as f:
        await f.round(attack(f.hero, GOBLIN), faces=(1,))
        await configure(world, "kismet", "warrior", patron_gifts={"kismet_lucky": {"spent": True}})
        await f.declare(attack(f.hero, GOBLIN))
        with dice(15):
            offer = (await f.call("resolve_phase"))["fate_offer"]
            held = await f.reload()
            assert participant(held, GOBLIN).hp_current == 50
            assert held.encounter_facts["once_spent"] == {}
            settled = await f.call("activate", id="kismet_fates_thread", offer_id=offer["offer_id"], keep="original")
        assert settled["packets"][0]["synergy_clause_id"] == KISMET
        saved = await f.reload()
        assert participant(saved, GOBLIN).hp_current == 44
        assert saved.encounter_facts["once_spent"] == {KISMET: [f.hero]}


@pytest.mark.parametrize("fact", ["ally_downers", "attacked", "misses", "once_spent", "party_aggressors"])
async def test_fact_rolls_back(world: SimpleNamespace, fact: str) -> None:
    async with fight(world, "kismet") as f:
        if fact == "once_spent":
            await f.round(attack(f.hero, GOBLIN), faces=(1,))
        fall = fact in ("ally_downers", "party_aggressors")
        await f.declare(goblin_strike(GOBLIN, f.ally) if fall else attack(f.hero, GOBLIN))
        if fall:
            await f.call("resolve_phase")
        before = (await f.reload()).to_dict()
        expected = {
            "ally_downers": [GOBLIN],
            "attacked": [GOBLIN],
            "misses": {f.hero: [GOBLIN]},
            "once_spent": {KISMET: [f.hero]},
            "party_aggressors": {GOBLIN: [f.ally]},
        }
        save = db_mutations.save_combat_state

        async def abort(combat_id: str, data: dict, *, conn: asyncpg.Connection | None = None) -> None:
            await save(combat_id, data, conn=conn)
            assert data["encounter_facts"][fact] == expected[fact]
            await (conn or world.pool).execute("SELECT 1 / 0")

        with (
            patch.object(db_mutations, "save_combat_state", side_effect=abort) as attempted,
            dice(1 if fact == "misses" else 15),
            pytest.raises(asyncpg.DivisionByZeroError),
        ):
            await f.call("resolve_phase")
        attempted.assert_awaited_once()
        assert f.session.combat_state.to_dict() == before
        assert (await f.reload()).to_dict() == before


async def test_legacy_checkpoint(world: SimpleNamespace) -> None:
    async with fight(world, "mortaen") as f:
        data = f.session.combat_state.to_dict()
        data["encounter_facts"] = PRIOR
        await db_mutations.save_combat_state(f.combat_id, data)
        saved = await f.reload()
        assert saved.encounter_facts == {**EMPTY, "party_aggressors": None}
        await f.round(goblin_strike(GOBLIN, f.hero))
        saved = await f.reload()
        assert saved.encounter_facts["party_aggressors"] is None
        for reader in (encounter_facts.party_victims, encounter_facts.has_attacked_party):
            with pytest.raises(ToolError, match="history is unknown"):
                reader(saved, GOBLIN)


def test_fresh_facts_are_independent() -> None:
    fresh, other = CombatState("fresh", [], []), CombatState("other", [], [])
    assert fresh.encounter_facts == EMPTY
    assert all(fresh.encounter_facts[key] is not other.encounter_facts[key] for key in EMPTY)


BAD_MAP = ([], {" ": []}, {1: []}, {"actor": {}}, {"actor": [None]}, {"actor": [" "]})
INVALID_PRIOR = [{key: value for key, value in PRIOR.items() if key != missing} for missing in PRIOR]
INVALID_PRIOR += [{**PRIOR, "extra": []}]
INVALID_PRIOR += [{**PRIOR, field: bad} for field in ("ally_downers", "attacked") for bad in ({}, [3], [" "])]
INVALID_PRIOR += [{**PRIOR, field: bad} for field in ("misses", "once_spent") for bad in BAD_MAP]
INVALID_PRIOR += [
    {**PRIOR, "death_save_success_round": bad}
    for bad in ([], {" ": 1}, {1: 1}, *({"actor": value} for value in (True, 1.0, None, 0, -1, "1")))
]
MALFORMED = [
    None,
    42,
    [],
    *INVALID_PRIOR,
    *({**bad, "party_aggressors": {}} for bad in INVALID_PRIOR),
    *({**EMPTY, "party_aggressors": bad} for bad in BAD_MAP),
    *({**EMPTY, "yielded_ally_attackers": bad} for bad in (None, {}, [1], [" "], ["foe", "foe"])),
]


@pytest.mark.parametrize("bad", MALFORMED)
def test_malformed_checkpoint(bad: object) -> None:
    data = CombatState("malformed", [], []).to_dict()
    with pytest.raises(ValueError, match="encounter_facts"):
        CombatState.from_dict({**data, "encounter_facts": bad})


async def test_blade_skips_a_missed_wall(world: SimpleNamespace) -> None:
    async with fight(world, "kismet") as f:
        state = f.session.combat_state
        at = state.spatial["positions"][f.hero]
        add_wall(
            state,
            "wall",
            "Slate Wall",
            {**at, "x": at["x"] + 3, "y": at["y"] - 5},
            {**at, "x": at["x"] + 3, "y": at["y"] + 5},
        )
        await db_mutations.save_combat_state(f.combat_id, state.to_dict())
        await f.reload()
        await f.round(attack(f.hero, "wall"), faces=(1,))
        assert f.session.combat_state.encounter_facts["misses"] == {}
        packets = await f.round(attack(f.hero, "wall"), faces=(20,))
        packet = next(p for p in packets if p["actor_id"] == f.hero)
        assert packet["hit"] and packet.get("synergy_clause_id") is None
        assert f.session.combat_state.encounter_facts["once_spent"] == {}
