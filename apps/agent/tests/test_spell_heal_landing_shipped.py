"""Real spell casts land HP through the registered exploration and combat commands."""

import pytest
from _spell_heal_fixtures import WOUNDS
from _spell_heal_fixtures import spell_heal_walk as spell_heal_walk
from sample_fixtures import published_payloads
from test_spell_heal_landing import heal_die
from test_wire_contract import FIXTURE

# Certifies Orenthel's Renewing Spark for each healed exploration recipient.
pytestmark = pytest.mark.pack_acceptance


async def test_exploration_heal_pushes_each_healed_recipients_hp(healer):
    await healer.prepare(WOUNDS)
    await healer.patch(divine_favor={"patron": "orenthel", "level": 0, "max": 100}, temp_hp=5)
    ally = await healer.add_player(hp=4)
    with heal_die(2):
        await healer.cast(WOUNDS, targets=[ally])
    calls = healer.sd.room.local_participant.publish_data.call_args_list
    pushes = [
        (c.kwargs["destination_identities"], p)
        for c, p in zip(calls, published_payloads(healer.sd.room), strict=True)
        if p["type"] == "hp_changed"
    ]
    assert pushes == [
        ([ally], FIXTURE["events"]["temp_hp_event_clear"]),
        ([healer.player], {"type": "hp_changed", "current": 5, "max": 20, "temp_hp": 5}),
    ]
    assert (await healer.read(ally))["hp"]["current"] == 12
