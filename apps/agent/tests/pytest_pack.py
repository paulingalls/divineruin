"""Resolve pytest's file targets before catalogs or test modules load."""

import os
from pathlib import Path

import pytest
from pack_files import selection


def select_pack(config: pytest.Config) -> str:
    targets = set()
    for argument in config.args:
        path = config.invocation_params.dir / argument.split("::", 1)[0]
        if path.is_dir():
            targets.update(selection.test_files(path))
        elif path.is_file():
            targets.add(path)
        else:
            raise pytest.UsageError(f"Cannot determine test pack for {argument!r}")
    try:
        packs = {selection.file_pack(path) for path in targets}
    except (OSError, SyntaxError, ValueError) as error:
        raise pytest.UsageError(str(error)) from error
    if len(packs) > 1:
        raise pytest.UsageError(
            "Mixed content packs. Run bunx proof run --set agent-python or --set agent-acceptance "
            "from the repository root, or select files belonging to one pack."
        )
    pack = next(iter(packs), selection.default_test_pack())
    root = Path(__file__).resolve().parents[3]
    os.environ["GAME_PACK_DIR"] = str(root / pack)
    return pack
