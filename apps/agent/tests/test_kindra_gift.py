import contextlib
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from combat.test_deescalation_orchestration import _decl, _make_group_state
from inventory_snapshot_fixture import snapshot_query
from sample_fixtures import FixedRng as ToolRng
from sample_fixtures import fake_location_content, make_context, make_db_mod
from voice_condition_fixtures import place_actors

import check_resolution
import patron_gifts
from _gods_content import load_gods
from check_discovery import _check_discover_impl
from check_tools import _check_skill_impl
from combat_deescalation import _resolve_deescalation_packet
from gathering_tools import _check_gather_impl
from participant_lifecycle import PartyLifecycle
from party_state import PartyMember
from session_data import CompanionState, SessionData
from session_startup import GameplayInputOwner
from social_tools import _check_social_impl
from tools._discover_fixtures import _roll
from travel_tools import _travel_impl

# Kindra's Builder's Bond and its live ally eligibility.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture(autouse=True)
def skill_transaction_seams(monkeypatch):
    from sample_fixtures import make_db_mod

    database, _ = make_db_mod()
    monkeypatch.setattr("db.transaction", database.transaction)
    monkeypatch.setattr("patron_deeds.record_deed", AsyncMock())


def player(patron):
    return {"attributes": {"strength": 12}, "level": 3, "divine_favor": {"patron": patron}}


def _live_party(session, *identities):
    room = MagicMock(remote_participants={identity: SimpleNamespace(identity=identity) for identity in identities})
    room.local_participant.publish_data = AsyncMock()
    lifecycle = PartyLifecycle(
        room, session, queries=MagicMock(), resonance_mod=MagicMock(), concentration_mod=MagicMock()
    )
    session.multiplayer_owner = GameplayInputOwner(lifecycle=lifecycle, transcriber=MagicMock(), input=MagicMock())
    return lifecycle


def test_bond_uses_content_amount_only_with_an_ally(monkeypatch):
    solo = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=False, hearing_only=False
    )
    together = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
    )
    assert together.total - solo.total == 1
    assert together.gift_name == "Builder's Bond"
    assert solo.gift_name is None
    for patron in ("veythar", None):
        other = check_resolution._resolve_skill_check_impl(
            player(patron), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
        )
        assert other.total == solo.total
        assert other.gift_name is None

    rows = copy.deepcopy(load_gods())
    next(row for row in rows if row["god_id"] == "kindra")["layer_1_gift"]["mechanics"]["amount"] = 2
    monkeypatch.setattr(patron_gifts, "load_gods", lambda: rows)
    stronger = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
    )
    assert stronger.total - solo.total == 2


def _with_kindra_gift(monkeypatch, field, value):
    rows = copy.deepcopy(load_gods())
    gift = next(row for row in rows if row["god_id"] == "kindra")["layer_1_gift"]
    (gift["mechanics"] if field == "requires" else gift)[field] = value
    monkeypatch.setattr(patron_gifts, "load_gods", lambda: rows)


def test_inactive_bond_grants_nothing(monkeypatch):
    solo = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=False, hearing_only=False
    )
    _with_kindra_gift(monkeypatch, "status", "awaits_binding")
    dormant = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
    )
    assert dormant.total == solo.total
    assert dormant.gift_name is None


def test_unknown_bond_requirement_fails_loud(monkeypatch):
    _with_kindra_gift(monkeypatch, "requires", "ally_in_combat")
    with pytest.raises(ValueError, match="ally_in_combat"):
        check_resolution._resolve_skill_check_impl(
            player("kindra"), "athletics", 13, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
        )


def test_beyond_tier_check_does_not_name_unapplied_bond():
    result = check_resolution._resolve_skill_check_impl(
        player("kindra"), "athletics", 28, ToolRng(10), natural_terrain=False, ally_present=True, hearing_only=False
    )
    assert result.gift_name is None


@pytest.mark.parametrize(
    "resolver,args",
    [
        (check_resolution._resolve_skill_check_impl, (player("kindra"), "athletics", 13)),
        (check_resolution.resolve_skill_check, (player("kindra"), "athletics", "moderate")),
        (check_resolution.resolve_skill_check_dc, (player("kindra"), "athletics", 13)),
    ],
)
def test_ally_keyword_is_required(resolver, args):
    with pytest.raises(TypeError, match="ally_present"):
        resolver(*args)


@pytest.mark.asyncio
async def test_ally_presence_tracks_live_roster_and_present_companion():
    session = SessionData(player_id="host", location_id="hall")
    room = MagicMock()
    room.remote_participants = {}
    handlers = {}
    room.on.side_effect = lambda event, handler: handlers.setdefault(event, handler)
    queries = MagicMock(get_player=AsyncMock(return_value={"player_id": "guest"}))
    resonance = MagicMock(
        read_player_resonance=AsyncMock(return_value={"current": 0, "flickering_bonus": 0, "state": "stable"})
    )
    concentration = MagicMock(read_player_concentration=AsyncMock(return_value={"spell_id": None}))
    lifecycle = PartyLifecycle(room, session, queries=queries, resonance_mod=resonance, concentration_mod=concentration)
    session.multiplayer_owner = GameplayInputOwner(lifecycle=lifecycle, transcriber=MagicMock(), input=MagicMock())
    assert not session.ally_present_for("host")
    session.companion = CompanionState(id="companion", name="Companion", is_present=False)
    assert not session.ally_present_for("host")
    session.companion.is_present = True
    assert session.ally_present_for("host")
    session.companion = None
    guest = SimpleNamespace(identity="guest")
    handlers["participant_connected"](guest)
    await lifecycle.authorize("guest")
    assert session.ally_present_for("host")
    assert not session.ally_present_for("guest")
    handlers["participant_disconnected"](guest)
    assert session.party.contains("guest")
    assert not session.ally_present_for("host")
    host = SimpleNamespace(identity="host")
    handlers["participant_connected"](host)
    assert session.ally_present_for("guest")
    await lifecycle.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("producer", ["skill", "discover_empty", "discover_candidate", "gather", "social", "travel"])
@pytest.mark.parametrize("enhanced", [False, True])
async def test_tool_response_names_bond_only_with_present_ally(producer, enhanced):
    async def invoke(present):
        guest_mode = present in ("host_live", "host_dropped")
        ctx = make_context(
            companion_id="ally" if present is True or present == "absent" else None,
            party_member_ids=["guest"] if guest_mode else None,
        )
        if present == "absent":
            ctx.userdata.companion.is_present = False
        ctx.userdata.event_bus = MagicMock()
        actor = contextlib.nullcontext()
        if guest_mode:
            lifecycle = _live_party(ctx.userdata, "guest", *(["player_1"] if present == "host_live" else []))
            actor = ctx.userdata._bind_authenticated_actor("guest", 1, lambda _pid, _gen: None)
        if enhanced and present is True:
            ctx.userdata.party.members.append(copy.deepcopy(ctx.userdata.party.primary))
            ctx.userdata.party.members[-1].player_id = "other"
            lifecycle = _live_party(ctx.userdata, "player_1", "other")
        row = {"class": "bard", **player("kindra"), "player_id": "guest" if guest_mode else "player_1", "flags": {}}
        queries = MagicMock(
            get_player_inventory=AsyncMock(return_value=[]),
            get_inventory_snapshot=snapshot_query([]),
            get_player=AsyncMock(return_value=row),
            get_players_for_update=AsyncMock(side_effect=lambda ids, **_: {pid: row for pid in ids}),
        )
        mutations = MagicMock(
            update_skill_advancement=AsyncMock(),
            set_player_flag=AsyncMock(),
            set_npc_disposition=AsyncMock(),
            add_inventory_item=AsyncMock(),
            update_player_location=AsyncMock(),
            upsert_map_progress=AsyncMock(),
        )
        db_mod, _ = make_db_mod()
        with actor:
            if producer == "skill":
                queries.get_single_skill_advancement = AsyncMock(
                    return_value={"tier": "untrained", "use_counter": 0, "narrative_moment_ready": False}
                )
                with patch("check_resolution.dice_roll", return_value=_roll(10)):
                    raw = await _check_skill_impl(
                        ctx, "athletics", "moderate", "climb", queries=queries, mutations=mutations
                    )
            elif producer.startswith("discover"):
                hidden = (
                    []
                    if producer == "discover_empty"
                    else [{"id": "secret", "discover_skill": "perception", "dc": 18, "description": "Door"}]
                )
                content = MagicMock(
                    get_item=AsyncMock(return_value=None),
                    get_location=AsyncMock(return_value={"hidden_elements": hidden}),
                )
                with patch("check_resolution.dice_roll", return_value=_roll(2)):
                    raw = await _check_discover_impl(
                        ctx,
                        "perception",
                        "wall",
                        content=content,
                        queries=queries,
                        quest_queries=queries,
                        relationship_queries=queries,
                        mutations=mutations,
                    )
            elif producer == "gather":
                content = MagicMock(
                    get_location=AsyncMock(return_value={"region": "greyvale", "resource_table": {"common": ["herb"]}}),
                    get_gathering_nodes_at_location=AsyncMock(return_value=[]),
                    get_material_definition=AsyncMock(return_value={"name": "Herb"}),
                )
                raw = await _check_gather_impl(
                    ctx, "", queries=queries, mutations=mutations, content=content, db_mod=db_mod, rng=ToolRng(10)
                )
            elif producer == "social":
                queries.get_npcs_at_location = AsyncMock(return_value=[{"id": "merchant"}])
                queries.get_npc_disposition = AsyncMock(return_value="neutral")
                content = MagicMock(
                    get_npc=AsyncMock(return_value={"name": "Merchant", "default_disposition": "neutral"})
                )
                raw = await _check_social_impl(
                    ctx,
                    "merchant",
                    "persuasion",
                    "moderate",
                    queries=queries,
                    relationship_queries=queries,
                    mutations=mutations,
                    content=content,
                    rng=ToolRng(10),
                )
            else:
                ctx.userdata.location_id = "hall"
                row["location_id"] = ctx.userdata.location_id
                content = fake_location_content(
                    {"id": ctx.userdata.location_id}, {"id": "dest", "navigation": "dense_forest"}
                )
                travel_mutations = MagicMock(update_player_travel_state=AsyncMock(), add_travel_hours=AsyncMock())
                raw = await _travel_impl(
                    ctx,
                    "dest",
                    "compressed",
                    queries=queries,
                    quest_queries=queries,
                    relationship_queries=queries,
                    mutations=mutations,
                    travel_mutations=travel_mutations,
                    content=content,
                    db_mod=db_mod,
                    rng=ToolRng(2),
                )
        if guest_mode or (enhanced and present is True):
            await lifecycle.aclose()
        return json.loads(raw)

    with_ally = await invoke(True)
    alone = await invoke(False)
    absent_companion = await invoke("absent")
    assert with_ally["gift_name"] == "Builder's Bond"
    assert "gift_name" not in alone
    assert "gift_name" not in absent_companion
    assert with_ally["total"] - alone["total"] == (2 if enhanced else 1)
    assert absent_companion["total"] == alone["total"]
    assert (await invoke("host_live"))["gift_name"] == "Builder's Bond"
    assert "gift_name" not in await invoke("host_dropped")


@pytest.mark.asyncio
async def test_guest_deescalation_uses_guest_presence_when_host_drops():
    session = SessionData(player_id="host", location_id="hall")
    session.event_bus = MagicMock()
    session.party.members.append(
        PartyMember(
            player_id="guest",
            resonance=session.party.primary.resonance,
            concentration=session.party.primary.concentration,
        )
    )
    room = MagicMock(remote_participants={})
    handlers = {}
    room.on.side_effect = lambda event, handler: handlers.setdefault(event, handler)
    lifecycle = PartyLifecycle(
        room, session, queries=MagicMock(), resonance_mod=MagicMock(), concentration_mod=MagicMock()
    )
    session.multiplayer_owner = GameplayInputOwner(lifecycle=lifecycle, transcriber=MagicMock(), input=MagicMock())
    host = SimpleNamespace(identity="host")
    handlers["participant_connected"](host)
    persistence = MagicMock(update_player_resources=AsyncMock())

    async def invoke():
        state = _make_group_state()
        state.participants[0].id = "guest"
        place_actors(state)
        guest = {**player("kindra"), "class": "diplomat", "focus": {"current": 20}}
        return await _resolve_deescalation_packet(
            session,
            state.participants[0],
            _decl(),
            state=state,
            conn=None,
            player=guest,
            persistence=persistence,
            queries=MagicMock(get_player=AsyncMock(return_value=guest)),
            rng=ToolRng(10),
        )

    assert (await invoke())["gift_name"] == "Builder's Bond"
    handlers["participant_disconnected"](host)
    assert "gift_name" not in await invoke()
    await lifecycle.aclose()


@pytest.fixture(autouse=True)
def isolated_patron_ability_entry():
    with (
        patch("session_hydration.hydrate_patron_ability_session", new_callable=AsyncMock),
        patch("session_hydration.apply_session_favor_decay", new_callable=AsyncMock, return_value=None),
        patch("db_session_queries.get_session_init_payload", new_callable=AsyncMock, return_value={"world_state": {}}),
        patch("game_events.publish_game_event", new_callable=AsyncMock),
    ):
        yield
