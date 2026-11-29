"""Pure admission and restore planning for Unravel Fate."""

from collections.abc import Sequence, Set
from copy import deepcopy
from dataclasses import dataclass

GIFT = "zhael_unravel_fate"
NO_FIGHT = "Unravel Fate requires an active fight."
_UNTOUCHED = "Use Unravel Fate at an untouched declaration beat."
_RESONANCE_COST = 8


InventoryKey = tuple[str, bool, str | None]


@dataclass(frozen=True)
class PlayerRestore:
    fields: dict
    removed: list[str]
    data: dict
    session_flags: dict[str, bool]
    inventory_removed: list[InventoryKey]
    inventory_changed: list[dict]


@dataclass(frozen=True)
class RestorePlan:
    combat: dict
    players: dict[str, PlayerRestore]
    resonance_cost: int
    resonance_total: int


def opening_refusal(
    *,
    outcome: str | None,
    beat: str,
    open_window: dict | None,
    held_actions: Sequence,
    ally_continuation: dict | None,
    wrap_continuation: dict | None,
    legendary_continuation: dict | None,
    inner_fire_continuation: dict | None,
) -> str | None:
    if outcome is not None:
        return NO_FIGHT
    if beat != "declaration":
        return _UNTOUCHED
    if open_window is not None:
        return "Close the reaction window before using Unravel Fate."
    if (
        held_actions
        or ally_continuation is not None
        or wrap_continuation is not None
        or legendary_continuation is not None
        or inner_fire_continuation is not None
    ):
        return "Finish held work before using Unravel Fate."
    return None


def previous_opening(round_number: int, history: Sequence[dict], member_ids: Set[str]) -> dict | str:
    if [entry["round_number"] for entry in history] != [round_number - 1, round_number]:
        return "Unravel Fate has no restorable checkpoint for the previous round."
    previous = history[0]
    if member_ids - previous["players"].keys():
        return "Unravel Fate cannot rewind this round. Someone joined the fight after it began."
    return previous


def _rewindable(player: dict) -> dict:
    data = dict(player["data"])
    if gifts := {key: value for key, value in data.pop("patron_gifts", {}).items() if key != GIFT}:
        data["patron_gifts"] = gifts
    return {"data": data, "inventory": player["inventory"]}


def _opening_image(image: dict, unspent: dict) -> dict:
    # A refused declaration can reopen with the unspent reaction grants it made.
    return {
        **image,
        "reactions_available": {pid: entry for pid, entry in image["reactions_available"].items() if entry != unspent},
    }


def _enemy_pockets(image: dict) -> dict:
    return {p["id"]: p["carried_items"] for p in image["participants"] if p["type"] == "enemy" and p["carried_items"]}


def restore_refusal(
    *,
    committed: dict,
    opening: dict,
    saved_party: dict[str, dict],
    current_party: dict[str, dict],
    unspent: dict,
    previous: dict,
    excluded_players: Set[str],
) -> str | None:
    if _opening_image(opening, unspent) != _opening_image(committed, unspent):
        return _UNTOUCHED
    if any(_rewindable(player) != _rewindable(saved_party[pid]) for pid, player in current_party.items()):
        return _UNTOUCHED
    if excluded_players and _enemy_pockets(committed) != _enemy_pockets(previous):
        return (
            "Unravel Fate cannot rewind this round. The enemy pockets changed"
            " and some fighters' inventory would stay as it is."
        )
    return None


def _restore_fields(current: dict, saved: dict, spent: dict, keys: Set[str], flags: Set[str]) -> dict:
    fields = {key: saved[key] for key in keys & saved.keys()}
    current_gifts = current.get("patron_gifts", {})
    if "patron_gifts" in fields or GIFT in current_gifts:
        gifts = dict(fields.get("patron_gifts", {}))
        gifts.pop(GIFT, None)
        if GIFT in current_gifts:
            gifts[GIFT] = spent
        fields["patron_gifts"] = gifts
    if "flags" in current or "flags" in saved:
        fields["flags"] = {
            **{key: value for key, value in (current.get("flags") or {}).items() if key not in flags},
            **saved.get("flags", {}),
        }
    return fields


def _inventory_diff(current: list[dict], saved: list[dict]) -> tuple[list[InventoryKey], list[dict]]:
    before = {(slot["item_id"], slot["tainted"], slot["stolen_from"]): slot for slot in current}
    after = {(slot["item_id"], slot["tainted"], slot["stolen_from"]): slot for slot in saved}
    removed = sorted(before.keys() - after.keys(), key=lambda key: (key[0], key[1], key[2] is not None, key[2] or ""))
    return removed, [slot for key, slot in after.items() if before.get(key) != slot]


def plan_restore(
    *,
    actor: str,
    roster: Set[str],
    combat: dict,
    saved: dict[str, dict],
    current: dict[str, dict],
    inventory: dict[str, list[dict]],
    spends: dict[str, dict],
    restore_keys: Set[str],
    restore_flags: Set[str],
) -> RestorePlan:
    players = {}
    for pid in sorted(roster):
        player = current[pid]
        point = saved[pid]
        fields = _restore_fields(player, point["data"], spends[pid], restore_keys, restore_flags)
        removed, changed = _inventory_diff(inventory[pid], point["inventory"])
        players[pid] = PlayerRestore(
            fields=fields,
            removed=sorted(restore_keys - fields.keys()),
            data={**{key: value for key, value in player.items() if key not in restore_keys}, **fields},
            session_flags=point["session_flags"],
            inventory_removed=removed,
            inventory_changed=changed,
        )
    actor_data = players[actor].data if actor in players else current[actor]
    resonance_total = (actor_data.get("resonance") or {}).get("current", 0) + _RESONANCE_COST
    return RestorePlan(deepcopy(combat), players, _RESONANCE_COST, resonance_total)
