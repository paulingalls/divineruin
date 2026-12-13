import json

import pytest
from pack_files import pack_file

from session_data import SessionData

# Certifies the named Greyvale navigation path.
pytestmark = pytest.mark.pack_acceptance


def _make_session(**kwargs: object) -> SessionData:
    sd = SessionData(player_id="player_1", location_id="accord_market_square")
    for key, value in kwargs.items():
        setattr(sd, key, value)
    return sd


class TestNavigationPath:
    def test_session_path_locations_exist(self):

        locations = json.loads((pack_file("locations.json")).read_text())
        location_ids = {loc["id"] for loc in locations}

        path = [
            "accord_market_square",
            "accord_guild_hall",
            "greyvale_south_road",
            "millhaven",
            "greyvale_wilderness_north",
            "hollow_incursion_site",
            "greyvale_ruins_exterior",
            "greyvale_ruins_entrance",
        ]
        for loc_id in path:
            assert loc_id in location_ids, f"Path location '{loc_id}' not found in content"
