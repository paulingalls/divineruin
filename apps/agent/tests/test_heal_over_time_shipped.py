import pytest
from _spell_heal_fixtures import spell_heal_walk as spell_heal_walk
from heal_over_time_fixtures import assert_mawling_regeneration

# Exercises regeneration after Zhael's authored Fate offer holds a concentration save.
pytestmark = pytest.mark.pack_acceptance


async def test_regeneration_follows_mawling_damage_and_its_held_save(healer):
    await assert_mawling_regeneration(healer, 10, 4, 7, held=True)
