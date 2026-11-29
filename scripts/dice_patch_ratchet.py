"""Count literal dice patches in the delivered agent test sources."""

import argparse
import ast
import re
import sys
from pathlib import Path

DICE_TARGET = re.compile(r"(^|\.)(dice(_roll)?|roll|random|randint|roll_\w+|_roll_\w+)$")


def dice_patch_locations(root: Path) -> list[tuple[Path, int, str]]:
    corpus = root / "apps/agent/tests"
    files = sorted(corpus.rglob("*.py"))
    if not files:
        raise ValueError(f"no Python files under {corpus.relative_to(root)}")

    locations = []
    for path in files:
        relative_path = path.relative_to(root)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative_path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if getattr(node.func, "attr", getattr(node.func, "id", "")) != "patch":
                continue
            if not node.args or not isinstance(node.args[0], ast.Constant):
                continue
            target = node.args[0].value
            if isinstance(target, str) and (
                DICE_TARGET.search(target) or ".random." in target or target.startswith("dice.")
            ):
                locations.append((relative_path, node.lineno, target))
    return sorted(locations, key=lambda location: (location[0], location[1]))


def read_ceiling(path: Path) -> int:
    value = path.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"{path.name} must contain a nonnegative integer")
    return int(value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-exact-below", type=int, metavar="N")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent

    try:
        ceiling = read_ceiling(root / "scripts/dice-patch-ceiling.txt")
        locations = dice_patch_locations(root)
    except SyntaxError as error:
        print(f"{error.filename}:{error.lineno}: {error.msg}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"dice-patch-ratchet: {error}", file=sys.stderr)
        return 1

    count = len(locations)
    print(f"dice_patches={count} ceiling={ceiling}")
    if count > ceiling:
        print("Dice patches exceed the ceiling. Counted calls:", file=sys.stderr)
        for path, line, target in locations:
            print(f"{path}:{line}: {target}", file=sys.stderr)
        return 1
    if args.require_exact_below is not None:
        if count != ceiling:
            print("The dice patch count must equal the ceiling.", file=sys.stderr)
            return 1
        if count >= args.require_exact_below:
            print(f"The dice patch count must be below {args.require_exact_below}.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
