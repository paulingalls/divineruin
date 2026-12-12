"""Select equivalent world facts for harnesses shared by both combat packs."""

from pack_files import FIXTURE_PACK, pack_file


def selected_combat_world(fixture_id: str, shipped_id: str) -> str:
    return fixture_id if pack_file("").parent == FIXTURE_PACK else shipped_id
