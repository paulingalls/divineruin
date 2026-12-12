"""Roomless deterministic commands through the real LiveKit tool boundary."""

import json
import os
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from acceptance.combat_catalog_seed import reseed_combat_rows
from acceptance.combat_pack_facts import selected_combat_world
from acceptance.seeds import seed_player_with_pools
from acceptance.voice_condition_harness import ScenarioModel
from livekit.agents import Agent, AgentSession
from sample_fixtures import make_mock_room
from weapon_fixtures import LONGSWORD

import abilities
import db
import db_mutations
import db_queries
import spells
from caster_state import ConcentrationState, ResonanceTrack
from combat_agent import CombatAgent
from combat_state import CombatState
from companion_profiles import get_companion_profile
from mode_tools import enter_mode
from party_state import PartyMember
from session_data import CompanionState, SessionData
from weapon_proficiency import PROFILE_FIELDS

GREYVALE_WILDERNESS_NORTH = selected_combat_world("fixture_wood", "greyvale_wilderness_north")
COMPANION_KAEL = selected_combat_world("fixture_rook", "companion_kael")
ACCORD_GUILD_HALL = selected_combat_world("fixture_quay", "accord_guild_hall")


async def drain_round(
    session: SessionData,
    command: Callable[[str, dict], Awaitable[dict]],
    reload_checkpoint: Callable[[], Awaitable[CombatState]],
) -> tuple[list[dict], dict]:
    packets = []
    state = session.combat_state
    assert state is not None
    round_number = state.round_number
    for _ in range(12):
        result = await command("resolve_phase", {})
        if session.combat_state is None:
            assert result["outcome"] in ("victory", "defeat")
            return packets, result
        packets.extend(result["packets"])
        state = await reload_checkpoint()
        if state.round_number != round_number:
            return packets, result
    raise AssertionError("round did not finish")


class MawlingHarness:
    owns_template = False

    async def start(
        self,
        reactions=False,
        gear=False,
        companion=False,
        role: Any = "standard",
        *,
        class_without_reactions: str = "mage",
        location: str = ACCORD_GUILD_HALL,
        companion_id: str = COMPANION_KAEL,
    ):
        self.pool = await db.get_pool()
        await reseed_combat_rows(self.pool)
        await spells.load_spells()
        await abilities.load_abilities()
        from adult_mawling_fixture import adult_template

        self.encounter_id = f"adult_mawling_{uuid4().hex}"
        self.owns_template = True
        await self.pool.execute(
            "INSERT INTO encounter_templates (id, data) VALUES ($1,$2::jsonb)",
            self.encounter_id,
            json.dumps(adult_template(self.encounter_id, role)),
        )
        self.players = [f"maw147_{uuid4().hex}" for _ in range(2)]
        for index, pid in enumerate(self.players):
            await seed_player_with_pools(
                self.pool,
                player_id=pid,
                known_spells=("arcane_bolt",),
                location_id=location,
                class_=(
                    "guardian"
                    if index == 0 and reactions == "shield"
                    else "rogue"
                    if index == 0
                    else "guardian"
                    if reactions == "isolation"
                    else "cleric"
                )
                if reactions
                else class_without_reactions,
            )
            row = await db_queries.get_player(pid)
            assert row is not None
            row.update(hp={"current": 100, "max": 100}, level=8)
            await self.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", pid, json.dumps(row))
        if gear:
            for pid in self.players:
                for item_id, equipped in (
                    ("shortsword_basic", True),
                    ("veil_ward_anchor_large", True),
                    ("chain_mail", True),
                    ("club_wooden", False),
                ):
                    await self.pool.execute(
                        "INSERT INTO player_inventory (player_id, item_id, data) VALUES ($1,$2,$3::jsonb)",
                        pid,
                        item_id,
                        json.dumps(
                            {
                                "equipped": equipped,
                                "current_hits": {"shortsword_basic": 10, "club_wooden": 3}.get(item_id, 25),
                            }
                        ),
                    )
                weapon = json.loads(await self.pool.fetchval("SELECT data FROM items WHERE id='shortsword_basic'"))
                row = await db_queries.get_player(pid)
                assert row is not None
                row["equipment"] = {
                    "main_hand": {
                        "id": "shortsword_basic",
                        "name": weapon["name"],
                        **{field: weapon[field] for field in PROFILE_FIELDS},
                        "damage": weapon["damage_dice"],
                        "damage_type": weapon["effects"][0]["damage_type"],
                        "properties": weapon["properties"],
                    }
                }
                await self.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", pid, json.dumps(row))
        self.sd = SessionData(player_id=self.players[0], location_id=location, room=make_mock_room())
        if companion:
            self.sd.companion = CompanionState(
                id=companion_id, name=get_companion_profile(companion_id).name, player_level=8
            )
        self.sd.party.members.append(PartyMember(self.players[1], ResonanceTrack(), ConcentrationState()))
        self.model = ScenarioModel([])
        self.session = AgentSession(llm=self.model, max_tool_steps=5, userdata=self.sd)
        await self.session.start(Agent(instructions="Execute the command.", tools=[enter_mode]))
        result = await self.command("enter_mode", {"mode": "combat", "encounter_id": self.encounter_id})
        assert isinstance(self.session.current_agent, CombatAgent)
        self.roster = result["participants"]
        self.enemies = [p["id"] for p in self.roster if p["type"] == "enemy"]
        return self

    async def prepare(
        self, levels=(3,), companion: str | None = COMPANION_KAEL, location=GREYVALE_WILDERNESS_NORTH, *, tools=()
    ):
        from fate_tool_boundary import wrap_tool
        from query_tools import query_info
        from scene_tools import enter_location

        self.pool = await db.get_pool()
        self.encounter_id = "ruins_mawling_pair"
        self.players = [f"generated_{uuid4().hex}" for _ in levels]
        for pid, level in zip(self.players, levels, strict=True):
            await seed_player_with_pools(self.pool, player_id=pid, class_="warrior", location_id=location)
            row = await db_queries.get_player(pid)
            assert row is not None
            row.update(
                level=level,
                location_id=location,
                gold=0,
                hp={"current": 100, "max": 100},
                equipment={"main_hand": {"id": "longsword_guild", **LONGSWORD}},
            )
            await self.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", pid, json.dumps(row))
        self.sd = SessionData(player_id=self.players[0], location_id=location, room=make_mock_room())
        for pid in self.players[1:]:
            self.sd.party.members.append(PartyMember(pid, ResonanceTrack(), ConcentrationState()))
        if companion:
            self.sd.companion = CompanionState(id=companion, name=get_companion_profile(companion).name)
        self.model = ScenarioModel([])
        self.session = AgentSession(llm=self.model, max_tool_steps=5, userdata=self.sd)
        await self.session.start(
            Agent(
                instructions="Execute the command.", tools=[enter_mode, wrap_tool(query_info), enter_location, *tools]
            )
        )
        return self

    async def command(self, name, arguments, *, error=False):
        self.model.commands.append((name, arguments))
        with self.sd._bind_authenticated_actor(self.players[0], 1, lambda *_: None):
            await self.session.run(user_input="Execute the next command.")
        receipt = list(self.model.receipts.values())[-1]
        assert receipt.name == name and receipt.is_error is error, receipt.output
        return receipt.output if error else json.loads(receipt.output)

    def composite(self, targets):
        actor = next(p for p in self.roster if p["id"] == self.enemies[0])
        action = next(a for a in actor["executable_actions"] if a["kind"] == "multiattack")
        return {
            "kind": "multiattack",
            "actor_id": actor["id"],
            "action": action["id"],
            "strikes": [
                {"action": s["action"], "target_id": t, "held_item_id": ""}
                for s, t in zip(action["strikes"], targets, strict=True)
            ],
        }

    async def declare(self, targets):
        return await self.command(
            "declare_phase",
            {
                "declarations": [
                    self.composite(targets),
                    *[{"reshape": [], "kind": "defend", "actor_id": p} for p in [*self.players, self.enemies[1]]],
                ]
            },
        )

    async def reload(self):
        state = self.sd.combat_state
        assert state is not None
        persisted = await db_mutations.load_combat_state(state.combat_id)
        assert persisted is not None and persisted.to_dict() == state.to_dict()
        self.sd.combat_state = persisted
        return persisted

    async def persist(self):
        state = self.sd.combat_state
        assert state is not None
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        for p in state.participants:
            if p.type == "player":
                await db_mutations.update_player_hp(p.id, p.hp_current)
        return await self.reload()

    async def drain(self):
        packets, self.last_result = await drain_round(self.sd, self.command, self.reload)
        return packets

    async def snapshot(self):
        state = await self.reload()
        return state.to_dict(), [await db_queries.get_player(p) for p in self.players]

    async def close(self):
        if self.owns_template:
            await self.pool.execute("DELETE FROM encounter_templates WHERE id=$1", self.encounter_id)
            if os.environ.get("REDIS_URL"):
                await (await db.get_redis()).delete(f"encounter:{self.encounter_id}")
        if not hasattr(self, "session"):
            return
        await self.session.aclose()
        if self.sd.background is not None:
            await self.sd.background.stop()
        if self.sd.combat_state is not None:
            await db_mutations.delete_combat_state(self.sd.combat_state.combat_id)
        for pid in self.players:
            await self.pool.execute("DELETE FROM players WHERE player_id=$1", pid)
