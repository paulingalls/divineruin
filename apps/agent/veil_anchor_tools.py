"""Deploy a crafted Veil Anchor as an artificer-sourced location ward.

An artificer deploys a crafted item. Its cost was paid at the workbench, so deployment
spends no Focus or Stamina. Each anchor owns its own clock and consumption policy.
"""

import json
import logging
from datetime import UTC, datetime

from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import db
import db_mutations_inventory
import db_mutations_veil_ward
import db_queries
import veil_ward_events
import ward_resolution
from action_sound_content import publish_action_sound
from session_data import SessionData
from veil_ward import ANCHOR_SOURCE, VEIL_ANCHORS, WardScope, location_expires_at

logger = logging.getLogger("divineruin.tools")


async def _deploy_veil_anchor_impl(
    context: RunContext[SessionData],
    item_id: str,
    *,
    db_mod=db,
    queries_mod=db_queries,
    inventory_mutations_mod=db_mutations_inventory,
    ward_mutations_mod=db_mutations_veil_ward,
    resolution_mod=ward_resolution,
) -> str:
    context.disallow_interruptions()
    session: SessionData = context.userdata
    player_id = session.acting_player_id
    logger.info("deploy_veil_anchor called: item_id=%s player=%s", item_id, player_id)

    # item_id is untrusted LLM input. Fail loud on anything that is not an anchor rather than
    # silently warding nothing, or warding on behalf of an item that has no ward to give.
    anchor = VEIL_ANCHORS.get(item_id)
    if anchor is None:
        raise ToolError(f"'{item_id}' is not a Veil Anchor.")

    scope = WardScope.location(session.location_id)
    expires_at = location_expires_at(anchor.duration, datetime.now(UTC))

    async with db_mod.transaction() as conn:
        # Lock the stack before reading it, the same for_update read inventory_tools._lose does:
        # two concurrent deploys of one small anchor must not both consume it.
        slot = await queries_mod.first_consumable_stack(player_id, item_id, conn=conn, for_update=True)
        if slot is None:
            raise ToolError(f"Item '{item_id}' not in inventory.")

        # A ward already covering the party makes this deploy buy nothing — the same question
        # activate_veil_ward's gate asks, through the same resolver (§3's covering-scope OR).
        # It also bounds the large anchor: it is NOT consumed, so an ungated redeploy would write
        # unbounded permanent, non-dismissible rows that dismiss_ward can never remove.
        if await resolution_mod.resolve_scope_ward(session, conn=conn, ward_mutations_mod=ward_mutations_mod):
            raise ToolError("A Veil Ward is already active.")

        session.validate_acting_player(player_id)
        await ward_mutations_mod.write_ward(scope, ANCHOR_SOURCE, expires_at, dismissible=anchor.dismissible, conn=conn)
        if anchor.consumed:
            session.validate_acting_player(player_id)
            await inventory_mutations_mod.transact_inventory(player_id, item_id, -1, stolen_from=slot[0], conn=conn)

    # Committed — NOW sync the in-memory mirror and push, so a rolled-back deploy leaves the session
    # pristine and publishes nothing (story-005's phantom-ward contract).
    ward = {"source": ANCHOR_SOURCE, "expires_at": expires_at, "dismissible": anchor.dismissible}
    session.location_ward = ward
    await veil_ward_events.publish_veil_ward_changed(session, ward, scope)
    await publish_action_sound(session, "action_veil_anchor")
    return json.dumps(
        {
            "active": True,
            "source": ANCHOR_SOURCE,
            "scope": scope.kind.value,
            "consumed": anchor.consumed,
            "dismissible": anchor.dismissible,
            "deducted": {"focus": 0, "stamina": 0},
        }
    )
