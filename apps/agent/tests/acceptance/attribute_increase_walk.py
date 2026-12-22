"""Owned command model driving registered progression choices against PostgreSQL."""

import json
from datetime import UTC, datetime

from acceptance.greyvale_arc_walk_harness import QUEST, ArcWalk
from acceptance.voice_condition_harness import ScenarioModel
from livekit.agents import Agent, AgentSession

import db_queries
import event_types as E
from choice_tools import select
from creation_rules import build_character_data
from hp_scaling import calculate_max_hp
from patron_passives import effective_hp
from query_tools import query_info
from quest_tools import update_quest
from rest_tools import rest
from rules_engine import XP_FOR_LEVEL
from session_data import SessionData


class IncreaseWalk(ArcWalk):
    async def setup(self, harness, *, tools=(), quest=QUEST, stage: int | None = 7, location="millhaven_inn"):
        self.location = location
        self.tools = [update_quest, select, query_info, rest, *tools]
        await self.start(
            harness,
            "update_quest",
            stage=stage,
            quest=quest,
            agent=Agent(instructions="Execute the spoken command.", tools=self.tools),
        )
        await self.seed(3)
        return self

    async def seed(self, level, archetype="warrior", attributes=None):
        row = build_character_data(
            "Increase", "human", archetype, None, "", created_at=datetime(2026, 11, 18, tzinfo=UTC)
        )
        if attributes:
            row["attributes"].update(attributes)
        row.update(level=level, xp=550 if level == 3 else XP_FOR_LEVEL[level], location_id=self.location)
        hp = calculate_max_hp(archetype, level, (row["attributes"]["constitution"] - 10) // 2)
        row["hp"] = {"current": 5, "max": hp}
        await self.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", self.player, json.dumps(row))
        self.sd.location_id = self.location

    async def row(self):
        row = await db_queries.get_player(self.player)
        assert row is not None
        return row

    async def command(self, name, args, speech="Execute the command.", *, actor=None):
        self.model.commands.append((name, args))
        with self.sd._bind_authenticated_actor(actor or self.player, 1, lambda *_: None):
            await self.session.run(user_input=speech)
        receipt = list(self.model.receipts.values())[-1]
        assert receipt.name == name
        return receipt

    async def publish(self, raw, **kwargs):
        event = json.loads(raw)
        if event["type"] == E.SESSION_INIT:
            pid = event["character"]["player_id"]
            assert kwargs["destination_identities"] == [pid]
            row = await db_queries.get_player(pid)
            assert row is not None
            assert event["character"]["hp"] == effective_hp(row)
            for key in ("attributes", "ac", "stamina", "focus"):
                if key in row:
                    assert event["character"][key] == row[key]
        self.events.append(event)

    async def reload(self, harness):
        await self.session.aclose()
        self.sd = SessionData(player_id=self.player, location_id=self.location, room=self.sd.room)
        self.model = ScenarioModel([])
        self.session = AgentSession(llm=self.model, userdata=self.sd)
        await self.session.start(Agent(instructions="Execute the spoken command.", tools=self.tools))
