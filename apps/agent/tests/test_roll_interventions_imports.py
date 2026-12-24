import ast
import os
import subprocess
import sys
from pathlib import Path


def test_fixture_combat_roll_paths_do_not_import_kismet() -> None:
    agent = Path(__file__).resolve().parents[1]
    pack = agent.parents[1] / "games/fixture"
    tools = (
        "social_tools",
        "check_tools",
        "activate_tools",
        "patron_ability_tools",
        "query_patron",
        "patron_gift_tools",
    )
    forbidden = []
    for tool in tools:
        for node in ast.walk(ast.parse((agent / f"{tool}.py").read_text())):
            if (isinstance(node, ast.Import) and any(alias.name.startswith("kismet_") for alias in node.names)) or (
                isinstance(node, ast.ImportFrom) and (node.module or "").startswith("kismet_")
            ):
                forbidden.append(f"{tool}:{node.lineno}")
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """
import asyncio
import importlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
import combat_agent
from session_data import SessionData
from session_hydration import hydrate_patron_ability_session

for tool in sys.argv[3:]:
    importlib.import_module(tool)

def loaded_kismet():
    return sorted(name for name in sys.modules if name.startswith("kismet_"))

before = loaded_kismet()
session = SessionData("player", "location")
player = {"divine_favor": {"patron": "none", "level": 0, "max": 100}}
connection = SimpleNamespace(transaction=lambda: nullcontext())
pool = SimpleNamespace(acquire=lambda: nullcontext(connection))
with (
    patch("db_queries.get_player", return_value=player),
    patch("db_queries.get_player_at_patron_revision", return_value=(player, 0)),
):
    asyncio.run(hydrate_patron_ability_session(session, session.player_id, conn=pool))
assert session.player_id in session.patron_ability_entries
after = loaded_kismet()
assert not before and not after, {"imports": before, "session_start": after}
""",
            str(agent),
            str(pack / "content/ability_modules.json"),
            *tools,
        ],
        env={**os.environ, "GAME_PACK_DIR": str(pack)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0 and not forbidden, f"{result.stderr}\nForbidden imports: {forbidden}"
