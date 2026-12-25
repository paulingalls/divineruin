# proof-family: sessions
"""Every patron and the Unbound Path enter play through registered creation tools."""

from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import pytest
from acceptance import patrons_playable_walk as walk
from acceptance.first_episode_harness import Episode, episode, until

import db_mutations
import event_types as E
from _gods_content import load_god_catalog, load_gods

# Exercises each shipped patron's gifts, tiers, and synergies.
pytestmark = pytest.mark.pack_acceptance

WALKS = {
    "veythar": walk.veythar,
    "kaelen": walk.kaelen,
    "kindra": walk.kindra,
    "syrath": walk.syrath,
    "mortaen": walk.mortaen,
    "thyra": walk.thyra,
    "valdris": walk.valdris,
    "nythera": walk.nythera,
    "orenthel": walk.orenthel,
    "kismet": walk.kismet,
    "none": walk.unbound,
}


@pytest.fixture
def mock_combat_agent_factory() -> Iterator[None]:
    yield


@pytest.fixture
def stub_creation_companion_grant() -> Iterator[None]:
    yield


@pytest.fixture
def stub_companion_hydrate_io() -> Iterator[None]:
    yield


@pytest.mark.asyncio
@pytest.mark.usefixtures("reset_db_pool")
@pytest.mark.parametrize("choice,exercise", WALKS.items(), ids=WALKS)
async def test_created_patron_plays(
    livekit_server: dict[str, str], tmp_path: Path, choice: str, exercise: Callable[[Episode, dict], Awaitable[None]]
) -> None:
    async with episode(livekit_server, tmp_path) as run:
        await load_god_catalog()
        gods = {god["god_id"]: god for god in load_gods()}
        await run.command("set_creation_choice", {"category": "class", "value": "mage"})
        await run.command("set_creation_choice", {"category": "deity", "value": choice})
        await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
        await run.command("finalize_character", {})
        await until(
            lambda: run.session.current_agent.__class__.__name__ == "GuidedSceneAgent" and run.packets(E.SESSION_INIT)
        )
        saved = await walk.player(run)
        assert saved["deity"] == saved["divine_favor"]["patron"] == choice
        assert saved["divine_favor"]["level"] == 0
        for arguments in ({}, {}, {"companion_choice": "accept"}):
            await run.command("advance_guided_beat", arguments)
        await until(lambda: run.session.current_agent.__class__.__name__ == "ExplorationAgent")
        saved = await walk.player(run)
        assert saved["flags"]["companion_met"] is True
        assert run.session.userdata.companion_can_act

        try:
            if choice == "none":
                await walk.enter_combat(run)
            patron = await walk.query_patron(run)
            if choice == "none":
                await exercise(run, patron)
            else:
                god = gods[choice]
                assert patron["patron_id"] == choice and patron["level"] == 0
                gift = patron["layer_1_gift"]
                for key in ("id", "name", "status"):
                    assert gift[key] == god["layer_1_gift"][key]
                assert gift["status"] == "active"
                assert patron["layer_2_resonance"] == god["layer_2_resonance"]
                assert {(ability["id"], ability["name"], ability["eligible"]) for ability in patron["abilities"]} == {
                    (ability["id"], ability["name"], tier == "acknowledged")
                    for tier, ability in god["layer_3_tier_abilities"].items()
                }
                assert patron["synergy"] == god["layer_4_synergy_matrix"]["mage"]
                assert all(clause["status"] == "active" for clause in patron["synergy"]["clauses"])
                await exercise(run, patron if choice in ("mortaen", "nythera") else gift)
        finally:
            if state := run.session.userdata.combat_state:
                await db_mutations.delete_combat_state(state.combat_id)
