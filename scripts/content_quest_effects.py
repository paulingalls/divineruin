"""Check effect targets and collect the flags live quests can produce."""

from collections.abc import Callable
from functools import partial

from world_content_references import RequiredRow, admit_reference

from content_retirement import is_retired
from event_rows import active
from npc_moves import move_kind_refusal
from world_effect_parser import parse_world_effect
from world_effect_targets import COMPANION_SHORTHAND, unlock_flag


def check_quest_effects(
    indexes: dict,
    aliases: dict[str, str],
    report: Callable[[str, str, str, str], None],
    requirements: list[RequiredRow] | None,
) -> tuple[set[str], set[str]]:
    groups = (
        ("events", row["id"], row, "world_effects", row["world_effects"])
        for row in (indexes["events"] or {}).values()
        if active(row) and "world_effects" in row
    )
    return check_effect_groups(indexes, aliases, report, requirements, (*quest_effect_groups(indexes), *groups))


def quest_effect_groups(indexes: dict):
    for identity, quest in (indexes["quests"] or {}).items():
        for i, stage in enumerate(quest["stages"]):
            groups = [
                (
                    f"stages[{i}].on_complete.world_effects",
                    stage["on_complete"].get("world_effects", []),
                )
            ]
            groups.extend(
                (
                    f"stages[{i}].completion_conditions.options.{key}.effects",
                    option.get("effects", []),
                )
                for key, option in stage["completion_conditions"].get("options", {}).items()
            )
            for field, effects in groups:
                yield "quests", identity, quest, field, effects


def check_effect_groups(indexes, aliases, report, requirements, groups) -> tuple[set[str], set[str]]:
    player_flags: set[str] = set()
    world_flags: set[str] = set()
    moves: dict[str, list[tuple[str, str, str, str]]] = {}
    for source, identity, row, field, effects in groups:
        for j, raw in enumerate(effects):
            try:
                effect = parse_world_effect(raw)
                if (
                    row.get("scope") == "per_world"
                    and source == "events"
                    and effect[0] not in ("world_flag", "unlock_location", "move_npc")
                ):
                    raise ValueError("per_world events require shared effects")
                if effect[0] in ("start_quest", "grant_item") and source != "events":
                    raise ValueError(f"{effect[0]} requires an authored event")
                target = effect[1]
                path = f"{field}[{j}]"

                reference = partial(
                    admit_reference,
                    indexes,
                    report,
                    source,
                    identity,
                    path,
                    requirements=requirements,
                )
                flag = None
                match effect:
                    case ("player_flag", name, True):
                        if not is_retired(row):
                            player_flags.add(name)
                    case ("player_flag", _, _) | ("event", _):
                        pass
                    case ("disposition", _, _):
                        npc_id = aliases.get(target, target)
                        npcs, companions = (
                            indexes["npcs"],
                            indexes["companions"],
                        )
                        if npcs is not None and npc_id in npcs:
                            reference(npc_id, "npcs", "disposition target")
                        elif (
                            npcs is not None
                            and companions is not None
                            and not (target in companions or (target == COMPANION_SHORTHAND and companions))
                        ):
                            raise ValueError(f"unknown disposition target {target!r}")
                    case ("move_npc", npc_id, location_id):
                        if npc_id in (indexes["companions"] or {}):
                            raise ValueError(f"cannot move companion {npc_id!r}")
                        if reference(npc_id, "npcs", "NPC") and (reason := move_kind_refusal(indexes["npcs"][npc_id])):
                            raise ValueError(f"cannot move NPC {npc_id!r}: {reason}")
                        reference(location_id, "locations", "location")
                        moves.setdefault(npc_id, []).append((location_id, source, identity, path))
                    case ("reputation", _, _, _):
                        reference(target, "factions", "faction")
                    case ("offer_quest" | "start_quest", _):
                        reference(target, "quests", "quest")
                    case ("grant_item", _):
                        reference(target, "items", "item")
                    case ("world_flag", _):
                        flag = target
                    case ("unlock_location", _):
                        if reference(target, "locations", "location"):
                            flag = unlock_flag(indexes["locations"][target])
                    case _:
                        raise ValueError(f"Unhandled world effect kind: {effect[0]!r}")
                if flag is not None and not is_retired(row):
                    world_flags.add(flag)
            except ValueError as error:
                report(source, identity, f"{field}[{j}]", f"{raw!r}: {error}")
    # Every party that reaches a stage replays its move, so a late party would undo a later one.
    for npc_id, sites in moves.items():
        destinations = sorted({location_id for location_id, _, _, _ in sites})
        if len(destinations) > 1:
            for _, source, identity, path in sites:
                report(
                    source,
                    identity,
                    path,
                    f"NPC {npc_id!r} has more than one move destination: {destinations}",
                )
    return player_flags, world_flags
