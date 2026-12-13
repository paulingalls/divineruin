import json

import pytest
from pack_files import pack_file

from role_archetypes import (
    create_npc_from_archetype,
)

# Certifies stat blocks across all authored role archetypes.
pytestmark = pytest.mark.pack_acceptance

_CONTENT_PATH = pack_file("role_archetypes.json")

_RAW = json.loads(_CONTENT_PATH.read_text())


class TestCreateNpcFromArchetype:
    def test_every_archetype_produces_a_stat_block(self):
        for e in _RAW:
            npc = create_npc_from_archetype(e["id"])
            assert npc["role_archetype"] == e["id"]
            assert "default_disposition" in npc
            assert "inventory_pool" in npc
            assert "price_modifier" in npc
            assert isinstance(npc["services"], list)
            assert isinstance(npc["knowledge_domains"], list)
