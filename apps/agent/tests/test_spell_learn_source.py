import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

import spell_tools


def test_cross_caster_projection_includes_a_new_schema_source(tmp_path: Path) -> None:
    agent_dir = Path(spell_tools.__file__).resolve().parent
    scratch_agent = tmp_path / "apps" / "agent"
    scratch_agent.mkdir(parents=True)
    shutil.copy2(agent_dir / "world_schema.py", scratch_agent)
    scratch_schema = tmp_path / "schema"
    shutil.copytree(agent_dir.parents[1] / "schema", scratch_schema)
    schema_path = scratch_schema / "spells.schema.json"
    schema = json.loads(schema_path.read_text())
    sources = schema["properties"]["source"]["enum"]
    sources.append("scratch_source")
    schema_path.write_text(json.dumps(schema))

    result = subprocess.check_output(
        [
            sys.executable,
            "-I",
            "-c",
            """
import json
import sys

sys.path[:0] = sys.argv[1:3]
from spell_knowledge import admitted_spell_sources

print(json.dumps(admitted_spell_sources("cross")))
""",
            str(scratch_agent),
            str(agent_dir),
        ],
        text=True,
    )
    assert json.loads(result) == sorted(sources)


def _queries(archetype_id: str) -> MagicMock:
    queries = MagicMock()
    queries.get_player = AsyncMock(return_value={"player_id": "player_1", "level": 20, "class": archetype_id})
    return queries


async def _learn(archetype_id: str, spell_id: str, records: AsyncMock) -> str:
    return await spell_tools._learn_spell_impl(
        make_context(player_id="player_1"),
        spell_id,
        "discovery",
        queries_mod=_queries(archetype_id),
        character_spells_mod=MagicMock(record_learned=records),
    )


@pytest.mark.asyncio
async def test_cleric_refuses_arcane_and_learns_divine():
    records = AsyncMock()

    with pytest.raises(ToolError) as exc_info:
        await _learn("cleric", "arcane_fireball", records)

    assert "divine" in str(exc_info.value)
    assert "arcane" in str(exc_info.value)
    records.assert_not_awaited()

    await _learn("cleric", "divine_sacred_flame", records)
    records.assert_awaited_once_with("player_1", "divine_sacred_flame", "discovery")


@pytest.mark.parametrize(
    "spell_id",
    ["arcane_spark", "divine_sacred_flame", "primal_thorn_whip"],
)
@pytest.mark.asyncio
async def test_bard_learns_from_every_magic_source(spell_id: str):
    records = AsyncMock()

    await _learn("bard", spell_id, records)

    records.assert_awaited_once_with("player_1", spell_id, "discovery")


@pytest.mark.asyncio
async def test_martial_refuses_spell_with_both_sources_named():
    records = AsyncMock()

    with pytest.raises(ToolError) as exc_info:
        await _learn("warrior", "arcane_spark", records)

    assert "no magic source" in str(exc_info.value)
    assert "arcane" in str(exc_info.value)
    records.assert_not_awaited()
