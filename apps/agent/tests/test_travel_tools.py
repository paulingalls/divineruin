import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from sample_fixtures import FixedRng, fake_location_content, make_context, mock_txn, published_events

import event_types as E
from conditions import apply_condition
from tools._helpers import SAMPLE_PLAYER, _make_context
from travel_tools import _travel_impl

_INSPIRED_PLAYER = {**SAMPLE_PLAYER, "conditions": apply_condition([], "inspired")}


def _travel_mocks(player=None):
    queries = MagicMock()
    queries.get_active_player_quests = AsyncMock(return_value=[])
    row = player if player is not None else SAMPLE_PLAYER
    queries.get_player = AsyncMock(return_value=row)
    queries.get_players_for_update = AsyncMock(side_effect=lambda ids, **_: {pid: row for pid in ids})
    mutations = MagicMock()
    mutations.update_player_location = AsyncMock()
    mutations.upsert_map_progress = AsyncMock()
    mutations.record_departure = AsyncMock()
    conditions_mutations = MagicMock()
    conditions_mutations.save_player_conditions = AsyncMock()
    travel_mutations = MagicMock()
    travel_mutations.update_player_travel_state = AsyncMock()
    travel_mutations.add_travel_hours = AsyncMock()
    content = fake_location_content(_location("known_trail"))
    db_mod = MagicMock()
    db_mod.transaction = lambda: mock_txn(MagicMock())
    db_mod.extract_exit_connections = MagicMock(return_value=[])
    return SimpleNamespace(
        queries=queries,
        mutations=mutations,
        conditions_mutations=conditions_mutations,
        travel_mutations=travel_mutations,
        content=content,
        db_mod=db_mod,
    )


def _location(navigation: str):
    return {"id": "dest", "name": "Destination", "navigation": navigation, "corruption_level": 0}


def _ctx_with_bus():
    ctx = _make_context()
    ctx.userdata.event_bus = MagicMock()
    return ctx


async def _run(ctx, m, *, destination_id="dest", mode="scenic", hours=4, forced_march=False, rng_val=11):
    return json.loads(
        await _travel_impl(
            ctx,
            destination_id,
            mode,
            hours=hours,
            forced_march=forced_march,
            queries=m.queries,
            quest_queries=m.queries,
            relationship_queries=m.queries,
            mutations=m.mutations,
            conditions_mutations=m.conditions_mutations,
            travel_mutations=m.travel_mutations,
            content=m.content,
            db_mod=m.db_mod,
            rng=FixedRng(rng_val),
        )
    )


@pytest.mark.asyncio
async def test_established_road_auto_arrives_and_clears_travel_state():
    m = _travel_mocks()
    m.content = fake_location_content(_location("established_road"))
    ctx = _ctx_with_bus()
    result = await _run(ctx, m, mode="compressed", rng_val=1)  # roll ignored on auto-success
    assert result["outcome"] == "success"
    assert result["arrived"] is True
    m.mutations.update_player_location.assert_awaited_once()
    m.mutations.upsert_map_progress.assert_awaited_once()
    assert any(e.event_type == E.LOCATION_CHANGED for e in published_events(ctx))
    m.travel_mutations.update_player_travel_state.assert_awaited_once()
    assert m.travel_mutations.update_player_travel_state.await_args.args[1] is None
    assert not any(e.event_type == E.DICE_ROLL for e in published_events(ctx))


@pytest.mark.asyncio
async def test_lost_failure_does_not_relocate_and_persists_wrong_area():
    m = _travel_mocks()
    m.content = fake_location_content(_location("unmarked_wilderness"))  # DC 12
    ctx = _ctx_with_bus()
    result = await _run(ctx, m, mode="scenic", rng_val=1)  # nat-1 → fail
    assert result["outcome"] == "failure"
    assert result["wrong_area"] is True
    assert result["arrived"] is False
    m.mutations.update_player_location.assert_not_awaited()
    assert not any(e.event_type == E.LOCATION_CHANGED for e in published_events(ctx))
    persisted = m.travel_mutations.update_player_travel_state.await_args.args[1]
    assert persisted is not None and persisted["wrong_area"] is True
    assert persisted["destination"] == "dest"


@pytest.mark.asyncio
async def test_forced_march_long_journey_applies_exhaustion():
    m = _travel_mocks()
    m.content = fake_location_content(_location("known_trail"))  # DC 8
    ctx = _ctx_with_bus()
    result = await _run(ctx, m, mode="dangerous", hours=12, forced_march=True, rng_val=20)
    assert result["exhaustion_gained"] == 1  # 1 stack per extra 4h beyond 8h
    new_conditions = m.conditions_mutations.save_player_conditions.await_args.args[1]
    exhausted = next(c for c in new_conditions if c["type"] == "exhausted")
    assert exhausted["stacks"] == 1


@pytest.mark.asyncio
async def test_iron_constitution_caps_exhaustion_at_three():
    iron_player = {
        **SAMPLE_PLAYER,
        "skill_tiers": {"endurance": "master"},
        "conditions": [{"type": "exhausted", "duration": None, "source": "prior", "stacks": 3}],
    }
    m = _travel_mocks(player=iron_player)
    m.content = fake_location_content(_location("underground"))  # DC 16, exhausts on lost
    ctx = _ctx_with_bus()
    await _run(ctx, m, mode="dangerous", rng_val=1)  # lost underground → +1 exhaustion delta
    new_conditions = m.conditions_mutations.save_player_conditions.await_args.args[1]
    exhausted = next(c for c in new_conditions if c["type"] == "exhausted")
    assert exhausted["stacks"] == 3  # capped at 3 (Iron Constitution), not 4


@pytest.mark.asyncio
async def test_clean_success_applies_no_exhaustion():
    m = _travel_mocks()
    m.content = fake_location_content(_location("known_trail"))
    ctx = _ctx_with_bus()
    await _run(ctx, m, mode="scenic", rng_val=20)  # success, no forced march
    m.conditions_mutations.save_player_conditions.assert_not_awaited()


@pytest.mark.asyncio
async def test_inspired_nav_consumes_die_without_exhaustion():
    m = _travel_mocks(player=_INSPIRED_PLAYER)
    m.content = fake_location_content(_location("dense_forest"))  # DC 14 -> a roll happens
    ctx = _ctx_with_bus()
    await _run(ctx, m, mode="scenic", rng_val=20)  # success, no forced march
    m.conditions_mutations.save_player_conditions.assert_awaited_once()
    saved = m.conditions_mutations.save_player_conditions.await_args.args[1]
    types = [c["type"] for c in saved]
    assert "inspired" not in types  # die consumed
    assert "exhausted" not in types  # consume alone drove the save — no exhaustion confound


@pytest.mark.asyncio
async def test_inspired_nav_consume_folds_into_exhaustion_write():
    # The load-bearing case: a forced march BOTH accrues exhaustion AND consumes the die. Both
    # mutations must land in ONE save_player_conditions (a second save would clobber the first).
    m = _travel_mocks(player=_INSPIRED_PLAYER)
    ctx = _ctx_with_bus()
    await _run(ctx, m, mode="dangerous", hours=12, forced_march=True, rng_val=20)
    m.conditions_mutations.save_player_conditions.assert_awaited_once()
    saved = m.conditions_mutations.save_player_conditions.await_args.args[1]
    types = [c["type"] for c in saved]
    assert "exhausted" in types  # exhaustion applied
    assert "inspired" not in types  # die consumed — neither clobbers the other


@pytest.mark.asyncio
async def test_travel_rebuilds_conditions_from_locked_reread_preserving_concurrent_write():
    # story-013: the exhaustion+consume write-back must re-read conditions under FOR UPDATE inside
    # the tx (not reuse the stale pre-roll read), so a condition applied concurrently (a DM-landed
    # Poisoned) survives instead of being clobbered by the full-list overwrite. The locked re-read
    # AND the save must share the SAME tx connection (atomic with the producer's FOR UPDATE).
    m = _travel_mocks(player=_INSPIRED_PLAYER)
    poisoned = {"type": "poisoned", "duration": None, "source": "dm", "stacks": 1}
    fresh = {**_INSPIRED_PLAYER, "conditions": [*_INSPIRED_PLAYER["conditions"], poisoned]}
    captured: dict = {}

    async def _get_player(_player_id, *, conn=None, for_update=False):
        if for_update:
            captured["conn"] = conn
            return fresh  # the live row — Poisoned landed after the stale pre-roll read
        return _INSPIRED_PLAYER  # the stale read (drives the nav roll + its consume signal)

    m.queries.get_player = AsyncMock(side_effect=_get_player)
    ctx = _ctx_with_bus()
    await _run(ctx, m, mode="dangerous", hours=12, forced_march=True, rng_val=20)

    assert captured.get("conn") is not None  # the locked re-read ran with for_update inside the tx
    save = m.conditions_mutations.save_player_conditions
    save.assert_awaited_once()
    types = [c["type"] for c in save.await_args.args[1]]
    assert "poisoned" in types  # concurrent write preserved (rebuilt from the fresh locked read)
    assert "exhausted" in types  # exhaustion applied
    assert "inspired" not in types  # die consumed
    assert save.await_args.kwargs.get("conn") is captured["conn"]  # same tx connection (atomic)


@pytest.mark.asyncio
async def test_unknown_mode_raises_tool_error():
    m = _travel_mocks()
    with pytest.raises(ToolError):
        await _run(_ctx_with_bus(), m, mode="warp")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("destination_id", "reason"),
    [
        ("missing", "Destination 'missing' not found."),
        ("town", "Destination 'town' has no navigation — not a travel-reachable location."),
        ("ghost", "Destination 'ghost' is retired and cannot be reached."),
    ],
)
async def test_rejected_destination_lists_reachable_places(destination_id: str, reason: str) -> None:
    ctx = make_context(location_id="road", party_member_ids=["guest"])
    m = _travel_mocks(player={**SAMPLE_PLAYER, "location_id": "road"})
    m.content = fake_location_content(
        {**_location("known_trail"), "id": "woods", "name": "Deep Woods"},
        {**_location("established_road"), "id": "road", "name": "Current Road"},
        {"id": "town", "name": "Town"},
        {**_location("known_trail"), "id": "ghost", "name": "Ghost Town", "retired": {"successor": "dest"}},
        _location("established_road"),
    )
    with pytest.raises(ToolError) as refusal:
        await _run(ctx, m, destination_id=destination_id)
    lines = str(refusal.value).splitlines()
    assert lines == [
        reason,
        "Retry with the ID for the place the player named.",
        "Do not read this list aloud or mention places the player has not named.",
        "dest: Destination",
        "woods: Deep Woods",
    ]
    m.mutations.update_player_location.assert_not_awaited()

    if destination_id == "missing":
        m.content.get_all_locations.reset_mock()
        result = await _run(ctx, m, destination_id=lines[3].split(":")[0])
        assert result["arrived"] is True
        assert ctx.userdata.location_id == "dest"
        assert [call.args for call in m.mutations.update_player_location.await_args_list] == [
            ("guest", "dest"),
            ("player_1", "dest"),
        ]
        m.content.get_all_locations.assert_awaited_once()
        assert m.content.get_all_locations.await_args.kwargs["conn"] is not None


@pytest.mark.asyncio
async def test_missing_player_raises_tool_error():
    m = _travel_mocks()
    m.queries.get_player = AsyncMock(return_value=None)
    with pytest.raises(ToolError):
        await _run(_ctx_with_bus(), m)


@pytest.mark.asyncio
async def test_corrupt_conditions_fail_loud_as_toolerror():
    # M4.4 story-008: the nav roll folds Inspired's +1d4 via get_condition_effects, which raw-KeyErrors
    # on a corrupt stored type — validate up front so corruption is a DM-narratable ToolError (the
    # same pre-roll guard the peer check tools keep), not an unhandled stack.
    m = _travel_mocks(player={**SAMPLE_PLAYER, "conditions": [{"type": "bogus"}]})
    m.content = fake_location_content(_location("dense_forest"))  # DC 14 -> a roll happens
    with pytest.raises(ToolError, match="corrupt stored conditions"):
        await _run(_ctx_with_bus(), m)
