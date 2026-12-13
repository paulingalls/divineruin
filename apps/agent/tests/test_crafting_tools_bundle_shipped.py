import json

import pytest
from pack_files import pack_file

import workspace as ws

# Checks the forge and laboratory tags on the authored Accord Forge.
pytestmark = pytest.mark.pack_acceptance


class TestBundleLocationGate:
    def test_accord_forge_authors_both_bundle_workspace_tags(self):
        locations = json.loads((pack_file("locations.json")).read_text())
        accord_forge = next(location for location in locations if location["id"] == "accord_forge")
        assert {ws.WorkspaceType.FORGE.value, ws.WorkspaceType.LABORATORY.value} <= set(accord_forge["tags"])
