"""The refusal a training start gets when the player's training slot is taken."""

import abilities
import db_activity_queries
import db_training
import mentor_variants


async def slot_full_reason(
    exc: db_activity_queries.ActivitySlotFull, player_id: str, db_training_mod=db_training
) -> str:
    """Name the cycle holding the slot, so the DM can tell the player without querying for it.

    A crafting job borrowing an Artificer's training slot has no training row, so the
    reason stays unnamed for it.
    """
    reason = f"{exc}."
    active = await db_training_mod.get_player_active_training_activities(player_id)
    if active:
        data = active[0]["data"]
        if "program_id" in data:
            name = data["program_name"]
        else:
            variant = mentor_variants.get_mentor_variant(data["variant_id"])
            name = f"{abilities.get_ability(variant.ability_id).name}, {variant.cultural_attribution}"
        reason += f" {name} is already in progress."
    return f"{reason} {db_activity_queries.TRAINING_SLOT_GUIDANCE}"
