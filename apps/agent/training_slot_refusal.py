"""Name active training cycles and explain why their slot is occupied."""

import abilities
import ability_variants
import db_activity_queries
import db_training


def training_cycle_name(row: dict) -> str:
    data = row["data"]
    if row["activity_type"] == "technique_mentor_variant":
        variant = ability_variants.get_ability_variant(data["variant_id"])
        return f"{abilities.get_ability(variant.ability_id).name}, {variant.cultural_attribution}"
    return data["program_name"]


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
        reason += f" {training_cycle_name(active[0])} is already in progress."
    return f"{reason} {db_activity_queries.TRAINING_SLOT_GUIDANCE}"
