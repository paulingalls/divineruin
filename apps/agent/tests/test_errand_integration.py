import json
import random

import pytest
from pack_files import pack_file

# Checks the shipped companion frame inventory against authored errand templates.
pytestmark = pytest.mark.pack_acceptance

# Read the companion restrictions enforced by errand_dispatch_refusal. Unblocking a pair
# without adding its companion frame would produce an empty `Errand frame:`.
_TEMPLATES = json.loads((pack_file("errand_templates.json")).read_text())
VALID_ERRAND_TYPES = {t["id"] for t in _TEMPLATES}
COMPANION_BLOCKED_ERRAND_TYPES: dict[str, frozenset[str]] = {}
for _t in _TEMPLATES:
    for _cid in _t["blocked_companions"]:
        COMPANION_BLOCKED_ERRAND_TYPES[_cid] = COMPANION_BLOCKED_ERRAND_TYPES.get(_cid, frozenset()) | frozenset(
            {_t["id"]}
        )


class TestCompanionContext:
    REQUIRED_KEYS = {"name", "personality", "speech_style", "voice_id", "errand_frames"}

    def test_all_four_companions_have_errand_frames(self) -> None:
        from activity_templates import COMPANION_ERRAND_FRAMES

        assert set(COMPANION_ERRAND_FRAMES.keys()) == {
            "companion_kael",
            "companion_lira",
            "companion_tam",
            "companion_sable",
        }

    def test_each_companion_has_required_keys(self) -> None:
        from activity_templates import COMPANION_ERRAND_FRAMES, get_companion_context

        for cid in COMPANION_ERRAND_FRAMES:
            ctx = get_companion_context(cid)
            for key in self.REQUIRED_KEYS:
                assert ctx[key], f"{cid} missing '{key}'"

    def test_errand_frames_cover_allowed_types(self) -> None:
        from activity_templates import COMPANION_ERRAND_FRAMES

        for cid, frames in COMPANION_ERRAND_FRAMES.items():
            blocked = COMPANION_BLOCKED_ERRAND_TYPES.get(cid, frozenset())
            allowed = VALID_ERRAND_TYPES - blocked
            for etype in allowed:
                assert etype in frames, f"{cid} missing errand_frame for '{etype}'"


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
