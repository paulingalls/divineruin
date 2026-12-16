"""Own the Still's combat pointer and retained anchor state at a location."""

import json

from livekit.agents.llm import ToolError

import ability_combat_registry
import combat_round_checkpoint
import combat_spatial
import still_charm
import still_encounter
from combat_state import load_snapshot
from encounter_registry import EncounterFamily, scene_template_id


def key(location_id):
    return f"still_scene:{location_id}"


def read(player, location_id):
    if player is None:
        raise ValueError("Missing Still scene owner player")
    raw = player.get("flags", {}).get(key(location_id))
    if raw is None:
        return None
    record = json.loads(raw)
    fields = {"combat": {"combat_id"}, "dormant": {"snapshot"}, "destroyed": set()}
    if (
        not isinstance(record, dict)
        or record.get("location_id") != location_id
        or record.get("status") not in fields
        or set(record) != {"location_id", "status"} | fields[record["status"]]
    ):
        raise ValueError("Invalid Still scene receipt")
    if record["status"] == "combat" and not isinstance(record["combat_id"], str):
        raise ValueError("Invalid Still combat pointer")
    if record["status"] == "dormant" and not isinstance(record["snapshot"], dict):
        raise ValueError("Invalid dormant Still snapshot")
    return record


async def preflight(session, *, queries) -> dict | None:
    record = read(await queries.get_player(session.primary_player_id), session.location_id)
    if record is not None and record["status"] != "dormant":
        raise ToolError("The Still is already destroyed or owned by an active combat.")
    return record


async def write(session, state, status, *, mutations, conn, **data):
    record = {"location_id": state.location_id, "status": status, **data}
    await mutations.set_player_flag(session.primary_player_id, key(state.location_id), json.dumps(record), conn=conn)


def restore(state, record):
    retained = load_snapshot(record["snapshot"])
    spatial = combat_spatial.require_spatial(retained)
    old = still_encounter.read_record(retained)
    new = still_encounter.read_record(state)
    if (
        old is None
        or new is None
        or old["phase"] != "active"
        or retained.location_id != state.location_id
        or retained.encounter_id != state.encounter_id
        or new["owner_id"] != old["owner_id"]
        or new["anchor_ids"] != old["anchor_ids"]
    ):
        raise ValueError("Invalid retained Still encounter")
    ids = {old["owner_id"], *old["anchor_ids"]}
    for index, participant in enumerate(state.participants):
        if participant.id in ids:
            previous = retained.get_participant(participant.id)
            assert previous is not None
            previous.initiative = participant.initiative
            state.participants[index] = previous
            state.spatial["positions"][participant.id] = spatial["positions"][participant.id]
    state.family_records[still_encounter.KEY] = {**old, "illusion": None}
    ability_combat_registry.restore_scene_records(state, retained)
    state.round_number = retained.round_number
    state.encounter_facts["party_aggressors"] = retained.encounter_facts["party_aggressors"]
    combat_spatial.require_spatial(state)
    still_encounter.validate(state)


async def start(session, state, retained, *, mutations, queries, conn) -> None:
    player_ids = {session.primary_player_id, *(p.id for p in state.participants if p.type == "player")}
    players = await still_charm.lock_players(sorted(player_ids), queries=queries, conn=conn)
    if read(players[session.primary_player_id], state.location_id) != retained:
        raise ToolError("The Still changed during entry. Reload the scene.")
    if retained is not None:
        restore(state, retained)
    record = still_encounter.read_record(state)
    assert record is not None
    still_charm.project(state, record["owner_id"], players)
    await write(session, state, "combat", combat_id=state.combat_id, mutations=mutations, conn=conn)


async def end(session, state, outcome, *, mutations, queries, conn):
    record = still_encounter.read_record(state)
    if record is None:
        return
    still_encounter.validate(state)
    destroyed = record["phase"] == "destroyed"
    if outcome == "victory" and not destroyed:
        raise ToolError("All six Still anchors must be destroyed before victory.")
    player = await queries.get_player(session.primary_player_id, conn=conn, for_update=True)
    record = read(player, state.location_id)
    if record is None or record.get("combat_id") != state.combat_id:
        raise ValueError("Still lifecycle lost its authoritative combat pointer")
    if destroyed:
        await write(session, state, "destroyed", mutations=mutations, conn=conn)
    else:
        await write(
            session,
            state,
            "dormant",
            snapshot=combat_round_checkpoint.combat_image(state),
            mutations=mutations,
            conn=conn,
        )


async def facts(session, *, queries, location_id, location):
    if session.combat_state is not None and session.combat_state.location_id == location_id:
        details = still_encounter.facts(session.combat_state)
        if details is not None:
            return details
    owner = await queries.get_player(session.primary_player_id)
    record = read(owner, location_id)
    details = {}
    if "still" in location.get("tags", []) and (record is None or record["status"] == "dormant"):
        encounter_id = scene_template_id(still_encounter.KEY)
        details.update(encounter_id=encounter_id, entry=f'enter_mode(mode="combat", encounter_id="{encounter_id}")')
    if record is not None and record["status"] != "destroyed":
        if record["status"] == "combat":
            raise ValueError("Active Still combat must be hydrated before scene narration")
        retained = still_encounter.facts(load_snapshot(record["snapshot"]))
        if retained is None or retained["phase"] != "active":
            raise ValueError("Invalid dormant Still encounter")
        retained.pop("charmed_player_ids")
        details.update(retained)
    charmed = []
    for player_id in session.party.member_ids:
        player = owner if player_id == session.primary_player_id else await queries.get_player(player_id)
        if player is not None and still_charm.read(player, player_id, location_id) is not None:
            charmed.append({"player_id": player_id, "cue": still_charm.unwilling(player, player_id)})
    if charmed:
        details["charmed_players"] = charmed
    return details or None


async def arrival(session, *, queries, location_id: str, location: dict) -> dict[str, dict | None]:
    if still_encounter.KEY not in location.get("tags", []):
        return {}
    return {still_encounter.KEY: await facts(session, queries=queries, location_id=location_id, location=location)}


def register(*, owner_id: str, template_ids: tuple[str, ...]) -> EncounterFamily:
    import still_actions
    import still_illusions
    from action_contracts_still import STILL_ZONE_KINDS
    from encounter_action_registry import EncounterActions, EncounterSearch
    from encounter_effect_registry import EncounterEffects
    from encounter_turn_registry import EncounterTurns

    return EncounterFamily(
        key=still_encounter.KEY,
        effects=EncounterEffects(
            guard_target=still_encounter.guard_target,
            record_attack=still_encounter.record_attack,
            preserves_charm=still_encounter.is_owner,
            extra_vulnerability=still_encounter.extra_vulnerability,
            after_damage=still_encounter.after_damage,
            protected_ids=still_encounter.protected_ids,
            hidden_ids=still_encounter.hidden_ids,
        ),
        turns=EncounterTurns(round_wrap=still_illusions.generate),
        actions=EncounterActions(
            actions_hidden=still_encounter.dormant,
            recharge_eligible=still_encounter.recharge_eligible,
            priority=10,
            early_declaration=still_encounter.guard_declaration,
            special_kinds=(*STILL_ZONE_KINDS, "attack"),
            ability_kinds=STILL_ZONE_KINDS,
            targetless_kinds=STILL_ZONE_KINDS,
            non_executable_kinds=("illusion",),
            special=still_actions.resolve_special,
            search=EncounterSearch(
                tuple(still_encounter.SEARCH_ACTIONS), still_encounter.SEARCH_TARGET, still_encounter.resolve_search
            ),
            range_check=still_actions.owner_range_refusal,
        ),
        owner_id=owner_id,
        template_ids=template_ids,
        lifecycle_priority=30,
        legacy_keys=("still_encounter",),
        legacy_participant_keys={"still_dormant": "096"},
        validate_participant_mark=still_encounter.validate_mark,
        preflight=preflight,
        initialize=still_encounter.initialize,
        initialize_priority=20,
        start=start,
        start_stage="before_scene",
        start_priority=10,
        end=end,
        end_stage="before_settlement",
        facts=still_encounter.facts,
        arrival=arrival,
        settlement_facts=still_encounter.settlement_facts,
        settlement_cue_required=True,
        declare_facts=True,
        summary_label="Still encounter",
        summary_priority=20,
        validate=(still_encounter.validate,),
    )
