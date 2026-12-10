"""Keep fictional fixture world identities distinct from shipped identities."""

import argparse
from pathlib import Path

from content_check import WORLD_SCHEMAS, load_tree, world_indexes

WORLD_KINDS = (
    "locations",
    "npcs",
    "companions",
    "quests",
    "regions",
    "factions",
    "cultures",
    "gods",
)
# The engine still keys Kaelen's behavior by identity.
SHARED_IDENTITIES = {("gods", "kaelen")}


def read_world_ids(pack: Path) -> dict[str, set[str]]:
    rows, errors = load_tree(pack / "content")
    indexes = world_indexes(rows, errors)
    if errors:
        raise SystemExit(f"{pack}:\n" + "\n".join(errors))
    return {kind: set(indexes[kind] or ()) for kind in WORLD_KINDS}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("shipped", type=Path)
    args = parser.parse_args()
    fixture = read_world_ids(args.fixture)
    shipped = set().union(*read_world_ids(args.shipped).values())
    errors = []
    for kind, identities in fixture.items():
        filename = f"{kind}.json"
        _, identity_field = WORLD_SCHEMAS[filename]
        errors.extend(
            f"{filename}: {identity}: {identity_field}: shares a shipped world id"
            for identity in sorted(identities & shipped)
            if (kind, identity) not in SHARED_IDENTITIES
        )
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
