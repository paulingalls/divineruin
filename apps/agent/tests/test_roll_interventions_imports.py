import os
import subprocess
import sys
from pathlib import Path


def test_fixture_combat_roll_paths_do_not_import_zhael() -> None:
    agent = Path(__file__).resolve().parents[1]
    pack = agent.parents[1] / "games/fixture"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from ability_registry import admit_ability_modules, install

install(admit_ability_modules(json.loads(Path(sys.argv[2]).read_text())))
import roll_interventions
import combat_death_save
import combat_fate_hostile
import combat_fate_rolls
import combat_fate
import combat_resolve_phase
import combat_spell_damage

loaded = sorted(name for name in sys.modules if name.startswith("zhael_"))
assert not loaded, loaded
""",
            str(agent),
            str(pack / "content/ability_modules.json"),
        ],
        env={**os.environ, "GAME_PACK_DIR": str(pack)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
