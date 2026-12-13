import json
import random

import pytest
from pack_files import pack_file

from activity_templates import build_narration_prompt, get_companion_context

# Checks the shipped companion frame inventory against authored errand templates.
pytestmark = pytest.mark.pack_acceptance


class TestCompanionContext:
    def test_each_companion_has_required_keys(self) -> None:
        for companion in json.loads(pack_file("companions.json").read_text()):
            companion_id = companion["id"]
            ctx = get_companion_context(companion_id)
            for key in ("name", "personality", "speech_style", "voice_id"):
                assert ctx[key], f"{companion_id} missing '{key}'"

    def test_errand_frames_cover_allowed_types(self) -> None:
        templates = json.loads(pack_file("errand_templates.json").read_text())
        for companion in json.loads(pack_file("companions.json").read_text()):
            companion_id = companion["id"]
            for template in templates:
                if companion_id in template["blocked_companions"]:
                    continue
                errand_type = template["id"]
                outcome = {"narrative_context": {"companion_id": companion_id, "errand_type": errand_type}}
                prompt, _ = build_narration_prompt("companion_errand", outcome)
                assert f"Errand frame: {companion['errand_frames'][errand_type]}" in prompt.splitlines()


class TestOutcomeTiers:
    def test_all_four_outcome_tiers_reachable(self) -> None:
        from async_rules import resolve_companion_errand
        from errand_resolution import companion_errand_data

        # A real derived companion payload, not a hand-rolled dict: the resolver reads
        # id/name off it and the production caller builds it here.
        companion_data = {**companion_errand_data({"class": "warrior"}), "relationship_tier": 2}
        params = {"errand_type": "scout", "destination": "Ashmark Edge", "dc": 12}
        tiers_seen: set[str] = set()

        for seed in range(500):
            outcome = resolve_companion_errand(companion_data, params, rng=random.Random(seed))
            tiers_seen.add(outcome.tier)
            if len(tiers_seen) == 4:
                break

        assert tiers_seen == {"great_success", "success", "partial", "complication"}
