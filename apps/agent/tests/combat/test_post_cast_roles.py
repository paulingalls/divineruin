"""Pack-installed post-cast callbacks receive the real combat receipt in order."""

import json
import sys
from types import ModuleType
from unittest.mock import patch

from acceptance._capstone_helpers import _resolve_round
from combat.test_spell_damage_lands import declare_spell, prepare_spell, saved_player
from combat.test_spell_damage_lands import spell_fight as spell_fight
from pack_files import pack_file

import ability_registry
import combat_events


def provider(key: str, refresh: bool) -> ModuleType:
    async def settle(actor_id: str, packet: dict, *, conn) -> bool:
        packet.setdefault("post_cast_probe", []).append([key, actor_id])
        return refresh

    module = ModuleType(f"test_post_cast_{key}")
    module.__dict__["register"] = lambda: ability_registry.AbilityRegistration(key, post_cast=settle)
    return module


async def test_combat_dispatches_installed_post_cast_roles(spell_fight, monkeypatch, rolls):
    ctx = spell_fight
    player_id = ctx.userdata.player_id
    spell = await prepare_spell(ctx, "arcane_magic_missile")
    before = await saved_player(player_id)
    fixture_manifest = json.loads(pack_file("ability_modules.json").read_text())
    original = ability_registry.admit_ability_modules(fixture_manifest)
    providers = {"probe_first": provider("probe_first", True), "probe_second": provider("probe_second", False)}
    for module in providers.values():
        monkeypatch.setitem(sys.modules, module.__name__, module)
    admitted = ability_registry.admit_ability_modules(
        {**fixture_manifest, **{key: module.__name__ for key, module in providers.items()}}
    )
    ability_registry.install(admitted)
    try:
        await declare_spell(ctx, spell.id)
        with (
            rolls({4: 1}),
            patch.object(
                combat_events, "publish_patron_abilities", wraps=combat_events.publish_patron_abilities
            ) as publish,
        ):
            result = await _resolve_round(ctx)
        packet = next(p["cast"] for p in result["packets"] if p["actor_id"] == player_id)
        assert packet["post_cast_probe"] == [["probe_first", player_id], ["probe_second", player_id]]
        assert packet["damage_result"]["damage"] == 8
        after = await saved_player(player_id)
        assert after["focus"]["current"] == before["focus"]["current"] - spell.focus_cost
        publish.assert_awaited_once_with(ctx.userdata.room, player_id, ctx.userdata.event_bus)
    finally:
        ability_registry.install(original)
