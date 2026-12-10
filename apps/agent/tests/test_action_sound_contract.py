import ast
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from pack_files import pack_file
from sample_fixtures import make_context

from action_sound_content import ACTION_SOUND_EXPORTS, ACTION_SOUND_IDS, parse_action_sounds, publish_action_sound

ROOT = Path(__file__).resolve().parents[3]
CONTENT = pack_file("action_sounds.json")
ASSETS = ROOT / "apps" / "mobile" / "assets" / "sounds"


def test_python_exports_and_assets_match_the_sound_catalog():
    rows = json.loads(CONTENT.read_text())
    assert rows
    assert dict(ACTION_SOUND_EXPORTS) == {row["export"]: row["id"] for row in rows}
    assert {row["id"] for row in rows} == ACTION_SOUND_IDS
    for row in rows:
        asset = row["asset"]
        assert (ASSETS / f"{asset}.mp3").is_file() or (ASSETS / "textures" / f"{asset}.mp3").is_file()


@pytest.mark.parametrize(
    "bad_rows",
    [
        lambda rows: [*rows, rows[0]],
        lambda rows: [*rows, {"export": "COLLISION", "id": "dice_roll", "asset": "spell_cast"}],
        lambda rows: [*rows, {"export": "COLLISION", "id": "weapon_hit", "asset": "spell_cast"}],
        lambda rows: [{**rows[0], "asset": "missing_action_asset"}, *rows[1:]],
        lambda rows: [],
    ],
)
def test_bad_catalog_rejected_by_real_loader(bad_rows):
    rows = json.loads(CONTENT.read_text())
    from combat_sound_content import COMBAT_SOUND_IDS, bundled_sound_assets

    with pytest.raises(ValueError):
        parse_action_sounds(bad_rows(rows), COMBAT_SOUND_IDS, *bundled_sound_assets())


async def test_known_id_publish_failure_is_logged_and_returns(caplog):
    session = make_context().userdata
    error = RuntimeError("cue transport failed")
    with patch("game_events.publish_game_event", new_callable=AsyncMock, side_effect=error) as publish:
        with caplog.at_level(logging.ERROR):
            await publish_action_sound(session, ACTION_SOUND_EXPORTS["ACTION_TRAVEL"])
    publish.assert_awaited_once()
    call = publish.await_args
    assert call is not None
    assert call.args[0] is session.room
    assert call.kwargs["event_bus"] is session.event_bus
    records = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(records) == 1
    assert records[0].exc_info is not None
    assert records[0].exc_info[1] is error


async def test_unknown_id_rejected_before_publication():
    session = make_context().userdata
    with patch("game_events.publish_game_event", new_callable=AsyncMock) as publish:
        with pytest.raises(ValueError, match="unknown action sound"):
            await publish_action_sound(session, "unknown_action_sound")
    publish.assert_not_awaited()
    assert session.event_bus.drain() == []


def test_no_action_sound_call_has_local_exception_handler():
    agent_dir = ROOT / "apps" / "agent"
    assert agent_dir.is_dir()
    modules = sorted(agent_dir.glob("*.py"))
    assert modules
    call_count = 0
    violations = []
    for module in modules:
        tree = ast.parse(module.read_text(), filename=str(module))
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else node.func.attr
                if isinstance(node.func, ast.Attribute)
                else None
            )
            if name != "publish_action_sound":
                continue
            call_count += 1
            ancestor = parents.get(node)
            while ancestor is not None:
                if isinstance(ancestor, (ast.Try, ast.TryStar)):
                    for handler in ancestor.handlers:
                        caught = handler.type
                        types = caught.elts if isinstance(caught, ast.Tuple) else [caught]
                        if caught is None or any(
                            isinstance(t, ast.Name) and t.id in {"Exception", "BaseException"} for t in types
                        ):
                            violations.append(f"{module}:{node.lineno}")
                ancestor = parents.get(ancestor)
    assert call_count > 0
    assert not violations, violations
