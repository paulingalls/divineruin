import json
import random

import pytest
from pack_files import pack_file

from activity_templates import get_companion_context

# Walks the authored companion profiles from the shipped pack.
pytestmark = pytest.mark.pack_acceptance


class TestCompanionContext:
    def test_each_companion_has_required_keys(self) -> None:
        for companion in json.loads(pack_file("companions.json").read_text()):
            companion_id = companion["id"]
            ctx = get_companion_context(companion_id)
            for key in ("name", "personality", "speech_style", "voice_id"):
                assert ctx[key], f"{companion_id} missing '{key}'"


class TestOutcomeTiers:
    def test_all_four_outcome_tiers_reachable(self) -> None:
        from async_rules import resolve_companion_errand
        from companion_profiles import get_companion_profile

        profile = get_companion_profile("companion_lira")
        companion_data = {
            "id": profile.id,
            "name": profile.name,
            "attributes": dict(profile.base_attributes),
            "relationship_tier": 2,
        }
        params = {"errand_type": "scout", "destination": "Ashmark Edge", "dc": 12}
        tiers_seen: set[str] = set()

        for seed in range(500):
            outcome = resolve_companion_errand(companion_data, params, rng=random.Random(seed))
            tiers_seen.add(outcome.tier)
            if len(tiers_seen) == 4:
                break

        assert tiers_seen == {"great_success", "success", "partial", "complication"}
