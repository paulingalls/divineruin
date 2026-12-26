"""Death, resurrection, and stabilization during combat settlement."""

import resurrection
from combat_down import is_terminally_down
from session_data import CombatState


async def settle_lives(
    cs: CombatState,
    outcome: str,
    primary_id: str,
    combat_cleared: bool,
    queries,
    mutations,
    conn,
    *,
    primary_regenerated: bool,
) -> tuple[dict | None, list[dict], dict[str, tuple[int, int]]]:
    """Settle lives and return the primary context, all player revivals, and HUD HP changes."""

    # A destroyed Hollowed echo is already dead and must return through Mortaen on ANY outcome;
    # scoping this to victory/defeat would strand an echo on a fled or deescalated end.
    def _is_truly_dead(p) -> bool:
        return (p.type == "player" and is_terminally_down(p)) or p.type == "temporary_hollowed"

    def _fallen_savable(p) -> bool:
        return p.type == "player" and p.is_fallen and not is_terminally_down(p)

    death_context: dict | None = None
    death_contexts: list[dict] = []
    settled_hp: dict[str, tuple[int, int]] = {}
    # On defeat and fled nobody is left to drag the merely-fallen clear (M15 decision 498f0df12b14).
    dead_lives = [
        p for p in cs.participants if _is_truly_dead(p) or (outcome in ("defeat", "fled") and _fallen_savable(p))
    ]
    fight = {
        "combat_id": cs.combat_id,
        "encounter_id": cs.encounter_id or None,
        "fight_levels": {p.id: p.level for p in cs.participants},
    }
    if dead_lives:
        # A missing row is corruption, not a skip: skipping would strand the character (concern 2a646ecf0b4b).
        rows = [(p.id, await queries.get_player(p.id, conn=conn)) for p in dead_lives]
        missing = [pid for pid, row in rows if row is None]
        if missing:
            raise RuntimeError(f"Dead player participant(s) {missing} have no players.data row")
        contexts = await resurrection.resurrect_party_on_defeat(
            [{**row, "player_id": pid} for pid, row in rows], combat_cleared=combat_cleared, conn=conn, **fight
        )
        for participant, context in zip(dead_lives, contexts, strict=True):
            # Only players and destroyed echoes (player ids) reach here; a settled echo is a revived player again.
            death_contexts.append({"player_id": participant.id, **context})
            maximum = context["revive_hp"]
            settled_hp[participant.id] = (maximum, maximum)
            if participant.id == primary_id:
                death_context = context

    # A declared defeat sends even a standing primary through Mortaen, unless Regenerate was still healing
    # them, standing or down (human 2026-11-19).
    if outcome == "defeat" and death_context is None and not primary_regenerated:
        primary_row = await queries.get_player(primary_id, conn=conn)
        if primary_row is None:
            raise RuntimeError(f"Primary player {primary_id!r} has no players.data row on defeat")
        death_context = await resurrection.resurrect_on_defeat(
            {**primary_row, "player_id": primary_id}, combat_cleared=combat_cleared, conn=conn, **fight
        )
        death_contexts.append({"player_id": primary_id, **death_context})
        maximum = death_context["revive_hp"]
        settled_hp[primary_id] = (maximum, maximum)

    # The party holds the field, so a savable ally comes to at 1 HP; combat already wrote their HP to 0.
    if outcome in ("victory", "deescalated"):
        for p in cs.participants:
            if _fallen_savable(p):
                if await queries.get_player(p.id, conn=conn) is None:
                    raise RuntimeError(f"Fallen player {p.id!r} has no players.data row to stabilize")
                await mutations.update_player_hp(p.id, 1, conn=conn)
                settled_hp[p.id] = (1, p.hp_max)

    return death_context, death_contexts, settled_hp
