"""Drive Wild Shape through the registered combat tools."""

import json
from unittest.mock import AsyncMock

from acceptance.mawling_harness import MawlingHarness
from acceptance.seeds import seed_known_spells

import db_queries
import event_types

SPELL = "primal_wild_shape"
ABILITY = "druid_wild_shape"
FORM = "grey_wolf"
DISMISS = "dismiss_wild_shape"


async def prepare(walk: MawlingHarness, archetype: str, level: int = 5, focus: int = 4, stamina: int = 3) -> str:
    pid = walk.players[0]
    row = await db_queries.get_player(pid)
    assert row is not None
    row["class"] = archetype
    row.update(level=level, focus={"current": focus, "max": 10}, stamina={"current": stamina, "max": 10})
    await walk.pool.execute("UPDATE players SET data=$2 WHERE player_id=$1", pid, json.dumps(row))
    if archetype != "druid":
        await seed_known_spells(walk.pool, pid, (SPELL,))
    return pid


async def enter(walk: MawlingHarness) -> None:
    await walk.command("enter_mode", {"mode": "combat", "encounter_id": walk.encounter_id})


async def declare(walk: MawlingHarness, action: str, form: str, *, error: bool = False):
    state = await walk.reload()
    pid = walk.players[0]
    return await walk.command(
        "declare_phase",
        {
            "declarations": [
                {
                    "kind": "ability",
                    "actor_id": pid,
                    "action": action,
                    "targets": [],
                    "argument_type": form,
                    "reshape": [],
                },
                *({"kind": "defend", "actor_id": p.id, "reshape": []} for p in state.participants if p.id != pid),
            ]
        },
        error=error,
    )


def updates(walk: MawlingHarness) -> list[dict]:
    room = walk.sd.room
    assert room is not None
    publish = room.local_participant.publish_data
    assert isinstance(publish, AsyncMock)
    return [
        event
        for call in publish.call_args_list
        if (event := json.loads(call.args[0]))["type"] == event_types.COMBAT_UI_UPDATE
    ]


async def player_declaration(walk: MawlingHarness, decl: dict, *, error: bool = False) -> dict | str:
    state = await walk.reload()
    return await walk.command(
        "declare_phase",
        {
            "declarations": [
                decl,
                *(
                    {"kind": "defend", "actor_id": p.id, "reshape": []}
                    for p in state.participants
                    if p.id != decl["actor_id"]
                ),
            ]
        },
        error=error,
    )
