"""Follower abilities through the registered DM verbs."""

import pytest
from pack_files import inn_location
from patron_ability_walk import AbilityWalk

from _gods_content import load_gods

DEVOTED = "fixture_wickwarden_devoted"


async def test_devoted_ability_spends_durably_and_requires_long_rest(dev_db_pool):
    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        ability = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert ability["eligible"] and ability["available"] and not ability["spent"]
        result = await w.use(ability["id"])
        patron = next(g for g in load_gods() if g["god_id"] == "fixture_wickwarden")
        assert result["effect"] == patron["layer_3_tier_abilities"]["devoted"]["effect"]
        assert "narrate" in result["dm_cue"].lower()
        assert 'query_info(kind="creature", target_id=' in result["dm_cue"]
        assert "number" in result["dm_cue"]
        assert (await w.row())["patron_gifts"] == {"other": {"x": 1}, DEVOTED: {"spent": True}}
        before = await w.state()
        await w.connect()
        assert "long rest" in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        await w.command("rest", {"rest_type": "short", "use_song_of_rest": False})
        assert next(a for a in await w.abilities() if a["id"] == DEVOTED)["spent"]
        await w.command("rest", {"rest_type": "long", "use_song_of_rest": False})
        assert next(a for a in await w.abilities() if a["id"] == DEVOTED)["available"]
        await w.use(DEVOTED)


async def test_promotion_is_visible_without_capability_write(dev_db_pool):
    import db
    import db_queries
    from progression_tools import _award_divine_favor_core

    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        await w.patch(divine_favor={"patron": "fixture_wickwarden", "level": 39, "max": 100})
        before = await w.state()
        assert "Devoted" in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        assert not next(a for a in await w.abilities() if a["id"] == DEVOTED)["eligible"]
        async with db.transaction() as conn:
            await db_queries.get_player(w.player, conn=conn, for_update=True)
            await _award_divine_favor_core(w.player, 1, "served", conn=conn, pending_events=[])
        row = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert row["eligible"] and row["available"] and not row["spent"]
        assert (await w.row())["patron_gifts"] == before["patron_gifts"]


@pytest.mark.parametrize(
    "favor,cause",
    [
        (None, "no patron"),
        ({"level": 40, "max": 100}, "Unbound"),
        ({"patron": None, "level": 40, "max": 100}, "Unbound"),
        ({"patron": "none", "level": 40, "max": 100}, "Unbound"),
        ({"patron": "kaelen", "level": 100, "max": 100}, "fixture_wickwarden"),
    ],
)
async def test_only_the_current_follower_can_spend(dev_db_pool, favor, cause):
    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        await w.patch(divine_favor=favor)
        before = await w.state()
        assert cause in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        if favor is not None and favor.get("patron") in (None, "none"):
            assert await w.abilities() == []


async def test_pending_and_always_on_refuse_without_writes(dev_db_pool, monkeypatch):
    import copy
    from functools import partial

    import patron_ability_tools
    import query_patron
    from _gods_content import archetype_ids, engine_implementations, parse_gods

    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        await w.patch(divine_favor={"patron": "fixture_wickwarden", "level": 100, "max": 100})
        before = await w.state()
        rows = copy.deepcopy(load_gods())
        patron = next(g for g in rows if g["god_id"] == "fixture_wickwarden")
        devoted = patron["layer_3_tier_abilities"]["devoted"]
        devoted["status"] = "pending"
        parse_gods(rows, archetype_ids(), engine_implementations())
        monkeypatch.setattr(patron_ability_tools, "load_gods", lambda: rows)
        monkeypatch.setattr(query_patron, "query_patron", partial(query_patron.query_patron, gods_loader=lambda: rows))
        assert "pending" in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        pending = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert not pending["available"] and pending["state"] == "locked" and "pending" in pending["reason"]
        devoted.update(status="active", recharge="always")
        parse_gods(rows, archetype_ids(), engine_implementations())
        assert "always-on" in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        ability = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert ability["eligible"] and not ability["available"] and "always-on" in ability["reason"]
        devoted.update(
            status="active", recharge="long_rest", resolution="engine", implementation_id="aelora_common_bond_crafting"
        )
        parse_gods(rows, archetype_ids(), engine_implementations())
        assert "pending" in await w.use(DEVOTED, error=True)
        assert await w.state() == before
        ability = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert not ability["available"] and ability["state"] == "locked"


async def test_per_session_spend_survives_both_rests(dev_db_pool):
    ability = "fixture_wickwarden_exalted"
    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        await w.patch(divine_favor={"patron": "fixture_wickwarden", "level": 100, "max": 100})
        await w.use(ability)
        for rest_type in ("short", "long"):
            await w.command("rest", {"rest_type": rest_type, "use_song_of_rest": False})
            assert (await w.row())["patron_gifts"][ability] == {"spent": True}
            assert "new session" in await w.use(ability, error=True)


@pytest.mark.parametrize("spent", [False, True])
async def test_decay_and_promotion_preserve_spent_state(dev_db_pool, spent):
    from datetime import timedelta
    from unittest.mock import patch

    from test_favor_decay_hydration import NOW, _mods

    import db
    import db_queries
    from progression_tools import _award_divine_favor_core
    from session_hydration import hydrate_session_state

    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        markers = {"other": {"x": 1}, **({DEVOTED: {"spent": True}} if spent else {})}
        await w.patch(
            patron_gifts=markers,
            divine_favor={
                "patron": "fixture_wickwarden",
                "level": 42,
                "max": 100,
                "last_whisper_level": 0,
                "last_served_at": (NOW - timedelta(days=8)).isoformat(),
            },
        )
        with patch("game_events.publish_game_event"):
            await hydrate_session_state(w.sd, await w.row(), now=NOW, conn=dev_db_pool, **_mods())
        assert (await w.row())["divine_favor"]["level"] == 37
        rows = await w.abilities()
        assert rows[0]["eligible"]
        devoted = next(a for a in rows if a["id"] == DEVOTED)
        assert not devoted["eligible"] and not devoted["available"] and devoted["spent"] is spent
        assert "Devoted" in devoted["reason"]
        async with db.transaction() as conn:
            await db_queries.get_player(w.player, conn=conn, for_update=True)
            await _award_divine_favor_core(w.player, 3, "served", conn=conn, pending_events=[])
        devoted = next(a for a in await w.abilities() if a["id"] == DEVOTED)
        assert devoted["eligible"] and devoted["available"] is (not spent) and devoted["spent"] is spent
        assert (await w.row())["patron_gifts"] == markers


async def test_guest_does_not_borrow_hosts_patron(dev_db_pool):
    async with (
        AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as host,
        AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as guest,
    ):
        await guest.patch(divine_favor={"patron": "none", "level": 0, "max": 100})
        host.sd.party.members.append(guest.sd.party.primary)
        before = await guest.state()
        assert "Unbound" in await host.use(DEVOTED, error=True, actor=guest.player)
        assert await guest.state() == before
        assert DEVOTED not in (await host.row())["patron_gifts"]


async def test_primary_entry_restores_once_and_new_session_restores_again(dev_db_pool):
    from test_favor_decay_hydration import _mods

    from session_hydration import hydrate_session_state

    ability = "fixture_wickwarden_exalted"
    async with AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as w:
        await w.patch(divine_favor={"patron": "fixture_wickwarden", "level": 100, "max": 100})
        stale = await w.row()
        await w.use(ability)
        await hydrate_session_state(w.sd, stale, conn=dev_db_pool, **_mods())
        assert (await w.row())["patron_gifts"][ability] == {"spent": False}
        await w.use(ability)
        await hydrate_session_state(w.sd, stale, conn=dev_db_pool, **_mods())
        await w.connect(w.sd)
        assert "new session" in await w.use(ability, error=True)
        await w.connect()
        await hydrate_session_state(w.sd, stale, conn=dev_db_pool, **_mods())
        await w.use(ability)
        assert (await w.row())["patron_gifts"][ability] == {"spent": True}


async def test_guest_entry_restores_once_across_reconnect_and_rejoin(dev_db_pool):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    import db_queries
    from participant_lifecycle import _setup_party_join

    ability = "fixture_wickwarden_exalted"
    async with (
        AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as host,
        AbilityWalk(dev_db_pool, location=inn_location(), patron="fixture_wickwarden") as guest,
    ):
        for w in (host, guest):
            await w.patch(divine_favor={"patron": "fixture_wickwarden", "level": 100, "max": 100})
            await w.use(ability)
        room, handlers = MagicMock(), {}
        room.local_participant.publish_data = AsyncMock()
        room.remote_participants = {}
        room.on.side_effect = lambda event, callback: handlers.setdefault(event, callback)
        res = MagicMock(read_player_resonance=AsyncMock(return_value={"current": 0, "flickering_bonus": 0}))
        conc = MagicMock(read_player_concentration=AsyncMock(return_value={"spell_id": None}))
        lifecycle = _setup_party_join(room, host.sd, queries=db_queries, resonance_mod=res, concentration_mod=conc)
        participant = SimpleNamespace(identity=guest.player)
        try:
            handlers["participant_connected"](participant)
            assert await lifecycle.authorize(guest.player) is not None
            assert (await guest.row())["patron_gifts"][ability] == {"spent": False}
            assert (await host.row())["patron_gifts"][ability] == {"spent": True}
            await host.use(ability, actor=guest.player)
            handlers["participant_disconnected"](participant)
            handlers["participant_connected"](participant)
            assert await lifecycle.authorize(guest.player) is not None
            assert "new session" in await host.use(ability, actor=guest.player, error=True)
            lifecycle.mark_departed(guest.player)
            host.sd.party.members.remove(host.sd.member_state(guest.player))
            handlers["participant_connected"](participant)
            assert await lifecycle.authorize(guest.player) is not None
            assert "new session" in await host.use(ability, actor=guest.player, error=True)
        finally:
            await lifecycle.aclose()
