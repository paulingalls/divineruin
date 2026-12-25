# proof-family: combat
"""A real Turn Undead/Hollow flight settles against both kinds of wall."""

import pytest
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.turn_undead_harness import TurnFight, pos
from acceptance.turn_undead_harness import fight as fight

from combat_spatial import require_spatial
from combat_structures import add_wall
from thyra_bramble_wall import GIFT

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("registered", [False, True], ids=["encounter-wall", "bramble_wall"])
async def test_turn_flight_stops_at_wall(fight: TurnFight, registered: bool, rolls) -> None:
    await fight.enter({"skeleton": ("undead", 4)}, patron="thyra")
    state = await fight.reload()
    hp = fight.actor("skeleton").hp_current
    start, end = {**pos(10), "y": -5}, {**pos(10), "y": 5}
    if registered:
        wall_id = (await fight.command("activate", {"id": GIFT, "destination": {"start": start, "end": end}}))["wall"][
            "id"
        ]
    else:
        wall_id = add_wall(state, "slate", "Slate Wall", start, end).id
        await fight.persist()

    with rolls({20: 2, 6: 4}):
        packets = await fight.phase(cast=True)
    (flight,) = [p for p in packets if p.get("fled") and p["actor_id"] == "skeleton"]
    state = await fight.reload()
    assert flight["origin"] == pos(4) and flight["source_id"] == fight.caster
    assert flight["destination"] == require_spatial(state)["positions"]["skeleton"]
    assert 9 < flight["destination"]["x"] < 10
    if registered:
        assert flight["structure_contact_id"] == wall_id
        assert flight["structure_contact_damage"]["damage"] == 4
    else:
        assert "Slate Wall" in flight["reason"]
        assert "structure_contact_id" not in flight and "structure_contact_damage" not in flight
    assert fight.actor("skeleton").hp_current == hp - (4 if registered else 0)
