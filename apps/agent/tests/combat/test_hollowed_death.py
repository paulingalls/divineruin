"""Hollowed death records the cause and clears the condition."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

_LOCATIONS = {
    "battlefield_danger": {"region": "r1", "danger_level": 3},
    "camp_r1": {"region": "r1", "settlement_tier": "village", "danger_level": 1},
    "accord_market_square": {"region": "r9", "settlement_tier": "city", "danger_level": 0, "tags": ["starting_area"]},
}

_ATTRS = {
    "strength": 14,
    "dexterity": 12,
    "constitution": 13,
    "intelligence": 10,
    "wisdom": 11,
    "charisma": 8,
}


def _dying_player(conditions: list[dict]):
    return {
        "player_id": "p1",
        "class": "warrior",
        "attributes": dict(_ATTRS),
        "level": 5,
        "hp": {"current": 0, "max": 60},
        "maxhp_override": 0,
        "location_id": "battlefield_danger",
        "conditions": conditions,
    }


def _death_mocks(death_count_before=0):
    death_mut = AsyncMock()
    death_mut.read_death_history = AsyncMock(return_value={"count": death_count_before, "costs": []})
    death_mut.record_death = AsyncMock()
    res_mut = AsyncMock()  # apply_attribute_penalty / apply_maxhp_override_delta / revive_player / set_hollow_killed
    cond_mut = AsyncMock()  # save_player_conditions
    return death_mut, res_mut, cond_mut


class TestHollowedOnDeathBranch:
    @pytest.mark.asyncio
    async def test_hollowed_death_sets_flag_and_clears_condition(self):
        import conditions
        from resurrection import trigger_character_death

        death_mut, res_mut, cond_mut = _death_mocks()
        player = _dying_player(conditions.apply_condition([], "hollowed"))  # stage 1
        ctx = await trigger_character_death(
            player,
            _LOCATIONS,
            combat_cleared=False,
            death_mutations=death_mut,
            mutations=res_mut,
            conditions_mutations=cond_mut,
            conn=MagicMock(),
        )
        res_mut.set_hollow_killed.assert_awaited_once()
        assert res_mut.set_hollow_killed.call_args.args[0] == "p1"
        saved = cond_mut.save_player_conditions.call_args
        assert saved.args[0] == "p1"
        assert all(c["type"] != "hollowed" for c in saved.args[1])
        assert ctx["hollow_killed"] is True and ctx["hollowed_cleared"] is True

    @pytest.mark.asyncio
    async def test_hollowed_death_at_stage_two_also_marks(self):
        import resurrection

        death_mut, res_mut, cond_mut = _death_mocks()
        player = _dying_player([{"type": "hollowed", "duration": None, "source": "veil", "stage": 2}])
        ctx = await resurrection.trigger_character_death(
            player,
            _LOCATIONS,
            combat_cleared=False,
            death_mutations=death_mut,
            mutations=res_mut,
            conditions_mutations=cond_mut,
            conn=MagicMock(),
        )
        res_mut.set_hollow_killed.assert_awaited_once()
        assert ctx["hollow_killed"] is True

    @pytest.mark.asyncio
    async def test_null_conditions_does_not_crash(self):
        # players.data.conditions stored as JSON null -> get_player returns conditions=None.
        # The branch must treat that as no-conditions, not raise TypeError iterating None.
        from resurrection import trigger_character_death

        death_mut, res_mut, cond_mut = _death_mocks()
        player = _dying_player(conditions=None)  # type: ignore[arg-type]
        ctx = await trigger_character_death(
            player,
            _LOCATIONS,
            combat_cleared=False,
            death_mutations=death_mut,
            mutations=res_mut,
            conditions_mutations=cond_mut,
            conn=MagicMock(),
        )
        res_mut.set_hollow_killed.assert_not_awaited()
        cond_mut.save_player_conditions.assert_not_awaited()
        assert ctx["hollow_killed"] is False and ctx["hollowed_cleared"] is False

    @pytest.mark.asyncio
    async def test_non_hollowed_death_does_not_mark_or_clear(self):
        import conditions
        from resurrection import trigger_character_death

        death_mut, res_mut, cond_mut = _death_mocks()
        player = _dying_player(conditions.apply_condition([], "exhausted"))  # not hollowed
        ctx = await trigger_character_death(
            player,
            _LOCATIONS,
            combat_cleared=False,
            death_mutations=death_mut,
            mutations=res_mut,
            conditions_mutations=cond_mut,
            conn=MagicMock(),
        )
        res_mut.set_hollow_killed.assert_not_awaited()
        cond_mut.save_player_conditions.assert_not_awaited()
        assert ctx.get("hollow_killed") is False and ctx.get("hollowed_cleared") is False


class TestHollowedDeathE2E:
    @pytest.mark.asyncio
    async def test_hollowed_death_persists_flag_clears_condition(self, dev_db_pool):
        import db_mutations_conditions
        import db_mutations_resurrection
        import db_queries
        from resurrection import trigger_character_death

        pool = dev_db_pool
        pid = "s007_e2e_hollow"
        data = {
            "player_id": pid,
            "class": "warrior",
            "attributes": dict(_ATTRS),
            "level": 5,
            "hp": {"current": 0, "max": 60},
            "maxhp_override": 0,
            "location_id": "battlefield_danger",
            "conditions": [{"type": "hollowed", "duration": None, "source": "veil", "stage": 2}],
        }
        await pool.execute("DELETE FROM players WHERE player_id = $1", pid)
        await pool.execute("INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb)", pid, json.dumps(data))
        try:
            player = await db_queries.get_player(pid, conn=pool)
            assert player is not None
            ctx = await trigger_character_death(player, _LOCATIONS, combat_cleared=False, conn=pool)
            assert ctx["hollow_killed"] is True and ctx["hollowed_cleared"] is True

            assert await db_mutations_resurrection.read_hollow_killed(pid, conn=pool) is True
            stored = await db_mutations_conditions.read_player_conditions(pid, conn=pool)
            assert all(c["type"] != "hollowed" for c in stored)

            reloaded = await db_queries.get_player(pid, conn=pool)
            assert reloaded is not None
            assert reloaded["hollow_killed"] is True
        finally:
            await pool.execute("DELETE FROM players WHERE player_id = $1", pid)


class TestHollowKilledReadWrite:
    @pytest.mark.asyncio
    async def test_set_hollow_killed_writes_true(self):
        import db_mutations_resurrection

        conn = AsyncMock()
        await db_mutations_resurrection.set_hollow_killed("p1", conn=conn)
        sql, *args = conn.execute.call_args.args
        assert "hollow_killed" in sql
        assert args[0] == "p1"

    @pytest.mark.asyncio
    async def test_read_hollow_killed_true(self):
        import db_mutations_resurrection

        conn = AsyncMock()
        conn.fetchrow.return_value = {"hollow_killed": True}
        assert await db_mutations_resurrection.read_hollow_killed("p1", conn=conn) is True

    @pytest.mark.asyncio
    async def test_read_hollow_killed_defaults_false_when_absent(self):
        import db_mutations_resurrection

        conn = AsyncMock()
        conn.fetchrow.return_value = None
        assert await db_mutations_resurrection.read_hollow_killed("ghost", conn=conn) is False

    @pytest.mark.asyncio
    async def test_read_hollow_killed_false_when_key_null(self):
        import db_mutations_resurrection

        conn = AsyncMock()
        conn.fetchrow.return_value = {"hollow_killed": None}
        assert await db_mutations_resurrection.read_hollow_killed("p1", conn=conn) is False
