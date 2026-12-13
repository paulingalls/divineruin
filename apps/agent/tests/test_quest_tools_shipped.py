import json

import pytest
from pack_files import pack_file

# Certifies Greyvale's authored final-stage reputation and favor.
pytestmark = pytest.mark.pack_acceptance


def test_greyvale_completion_authors_accord_reputation():
    quests = json.loads((pack_file("quests.json")).read_text())
    greyvale = next(q for q in quests if q["id"] == "greyvale_anomaly")
    final = greyvale["stages"][-1]
    assert final["id"] == "stage_5_return"
    assert "accord_guild_reputation completed_faction_quest" in final["on_complete"]["world_effects"]


def test_greyvale_completion_authors_divine_favor():
    quests = json.loads((pack_file("quests.json")).read_text())
    greyvale = next(q for q in quests if q["id"] == "greyvale_anomaly")
    final = greyvale["stages"][-1]
    assert final["on_complete"]["favor"] == 5
