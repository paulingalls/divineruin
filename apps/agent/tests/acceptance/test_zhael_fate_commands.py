"""Fate's Thread across authenticated microphone turns on the combat agent."""

import asyncio
import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
from _zhael_fate_fixtures import attack, defend
from acceptance._capstone_helpers import _build_state, _d20, _damage_die, _enemy, _player
from acceptance.choir_capstone_harness import ChoirEncounterDiagnostic
from acceptance.choir_capstone_voice import CHOIR_COMMAND_SPEECH, BurstSTT, TurnModel
from acceptance.multiplayer_voice._harness import MultiplayerVoiceHarness
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.seeds import seed_player_with_pools
from acceptance.test_kaelen_iron_resolve_capstone import required_player
from livekit.agents import AgentSession, llm
from livekit.agents.testing import fake_job_context
from voice_condition_fixtures import place_actors

import db
import db_mutations
import db_queries
from combat_agent import CombatAgent
from event_types import TRANSCRIPT_ENTRY
from participant_lifecycle import _setup_party_join
from session_data import SessionData
from session_startup import GameplayInputOwner, gameplay_room_options


@pytest.fixture
def mock_combat_agent_factory():
    return None


class FateVoiceModel(TurnModel):
    def available_turns(self, texts: list[str]) -> int:
        # Each speaker's recognizer can start a new transcript sequence.
        return sum("capstone turn " in text for text in texts)

    def reply(self) -> str:
        latest = next(reversed(self.receipts.values()), None)
        if latest is not None and not latest.is_error and "fate_offer" in json.loads(latest.output):
            return "Fate's Thread is yours to use. Shall I roll again?"
        return super().reply()


class FateDiagnostic(ChoirEncounterDiagnostic):
    def __init__(self, player_id, guest_id):
        super().__init__(player_id)
        self.guest_id = guest_id
        self.model = FateVoiceModel([])
        self.tts = ToneTTS()
        self.tts_patch = patch("base_agent._make_tts", return_value=self.tts)

    async def start(self, room):
        pool = await db.get_pool()
        for pid in (self.player_id, self.guest_id):
            await seed_player_with_pools(pool, player_id=pid, class_="mage")
        await pool.execute(
            "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
            self.guest_id,
            json.dumps({"patron": "zhael", "level": 0, "max": 100, "last_whisper_level": 0}),
        )
        self.sd = SessionData(player_id=self.player_id, location_id="accord_guild_hall")
        state = _build_state(self.player_id, self.player_id, [_enemy("foe", 30)])
        state.participants.append(_player(self.guest_id))
        state.initiative_order.insert(1, self.guest_id)
        place_actors(state)
        self.sd.combat_state = state
        self.sd.room = room
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        self.lifecycle = _setup_party_join(room, self.sd)
        self.sd.multiplayer_owner = cast(GameplayInputOwner, SimpleNamespace(lifecycle=self.lifecycle))
        self.session = AgentSession(llm=self.model, tts=self.tts, max_tool_steps=5, userdata=self.sd)
        self.tts_patch.start()
        with fake_job_context(room=room):
            await self.session.start(room=room, agent=CombatAgent(), room_options=gameplay_room_options(self.sd))


async def test_fate_attack_offer_and_choice_reach_guest_microphone(livekit_server, reset_db_pool):
    harness = MultiplayerVoiceHarness(livekit_server)
    host, guest = harness.player_one_identity, harness.player_two_identity
    encounter = FateDiagnostic(host, guest)

    async def prepare(room):
        await encounter.start(room)
        return encounter.lifecycle.authorize

    async def command(
        identity: str, name: str, *, error: str | None = None, **arguments: object
    ) -> llm.FunctionCallOutput:
        receipt = await encounter.command(
            name, arguments, lambda: harness.play(identity, CHOIR_COMMAND_SPEECH), speaker=identity
        )
        assert receipt.is_error == (error is not None), receipt.output
        if error is not None:
            assert receipt.output == error
        return receipt

    try:
        with (
            patch("session_summary._call_llm_summary", new_callable=AsyncMock, return_value=None),
            patch("check_resolution.dice_roll", side_effect=[_d20(1), _d20(20)]) as d20,
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)) as damage,
            patch.object(encounter.tts, "synthesize", wraps=encounter.tts.synthesize) as synthesize,
        ):
            await harness.start(prepare, stt=BurstSTT())
            encounter.attach(harness.manager)
            await command(host, "declare_phase", declarations=[attack(host, "foe"), defend(guest), defend("foe")])
            offered = json.loads((await command(host, "resolve_phase")).output)
            offer = offered["fate_offer"]
            assert offer["roller_id"] == host and offer["eligible_followers"] == [guest]
            assert "Any other tool call, including query_info, lets the original stand." in offered["dm_cue"]
            async with asyncio.timeout(5):
                while not any("Fate's Thread is yours" in call.args[0] for call in synthesize.call_args_list):
                    await asyncio.sleep(0.02)
            assert required_player(await encounter.reload(), "foe").hp_current == 30
            args = {"id": "zhael_fates_thread", "offer_id": offer["offer_id"]}
            pool = await db.get_pool()
            set_gifts = "UPDATE players SET data=jsonb_set(data,'{patron_gifts}',$2::jsonb) WHERE player_id=$1"
            previous = await db_queries.get_player(guest)
            assert previous is not None
            await pool.execute(set_gifts, guest, json.dumps({args["id"]: {"uses_spent": 1}}))
            players = [await db_queries.get_player(pid) for pid in (host, guest)]
            combat = (await encounter.reload()).to_dict()
            dice = (d20.call_count, damage.call_count)
            held = encounter.sd.fate_offer
            assert held is not None
            encounter.sd.event_bus.drain()
            for speaker, error in (
                (guest, "Fate's Thread is unavailable or spent."),
                (host, "This player is ineligible for that Fate's Thread offer choice."),
            ):
                await command(speaker, "activate", **args, error=error)
                assert [await db_queries.get_player(pid) for pid in (host, guest)] == players
                assert (await encounter.reload()).to_dict() == combat
                assert encounter.sd.fate_offer is held
                assert held.accepted_by is held.rerolled is held.accepted_flip is None
                assert (d20.call_count, damage.call_count) == dice
                assert [event for event in encounter.sd.event_bus.drain() if event.event_type != TRANSCRIPT_ENTRY] == []
            await pool.execute(set_gifts, guest, json.dumps(previous.get("patron_gifts", {})))
            shown = json.loads((await command(guest, "activate", **args)).output)
            assert shown["original"]["die"] == 1 and shown["reroll"]["die"] == 20
            chosen = json.loads((await command(guest, "activate", **args, keep="reroll")).output)
            assert chosen["packets"][0]["damage"] == 8
            assert required_player(await encounter.reload(), "foe").hp_current == 22
            guest_row = await db_queries.get_player(guest)
            host_row = await db_queries.get_player(host)
            assert guest_row is not None and guest_row["patron_gifts"]["zhael_fates_thread"] == {"uses_spent": 1}
            assert host_row is not None and "zhael_fates_thread" not in host_row.get("patron_gifts", {})
    finally:
        try:
            await encounter.aclose()
        finally:
            await harness.aclose()
