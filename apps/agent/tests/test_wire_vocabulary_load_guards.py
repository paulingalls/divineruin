"""Cold imports refuse missing or stale mechanics rows."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from scratch_schema import AGENT_DIR, scratch_agent_with_schemas


@pytest.mark.parametrize(
    ("module", "definition"), [("resonance", "resonance_state"), ("hollow_echo", "hollow_echo_band")]
)
@pytest.mark.parametrize("edit", ["untouched", "append", "remove", "replace"])
def test_import_checks_mechanics_against_schema(tmp_path: Path, module: str, definition: str, edit: str) -> None:
    scratch_agent = scratch_agent_with_schemas(tmp_path, module)
    vocabulary_path = tmp_path / "schema" / "vocabulary.schema.json"
    vocabulary = json.loads(vocabulary_path.read_text())
    ids = vocabulary["$defs"][definition]["enum"]
    removed_id = ids[0]
    if edit in {"remove", "replace"}:
        ids.remove(removed_id)
    if edit in {"append", "replace"}:
        ids.append("unimplemented_wire_id")
    vocabulary_path.write_text(json.dumps(vocabulary))

    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import importlib, sys; sys.path[:0] = sys.argv[1:3]; importlib.import_module(sys.argv[3])",
            str(scratch_agent),
            str(AGENT_DIR),
            module,
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    if edit == "untouched":
        assert result.returncode == 0, result.stderr
        return
    missing = ["unimplemented_wire_id"] if edit in {"append", "replace"} else []
    extra = [removed_id] if edit in {"remove", "replace"} else []
    assert result.returncode != 0
    assert f"{definition} table mismatch: missing={missing}, extra={extra}" in result.stderr
