import json

from acceptance.seeds import neutral_attributes


async def configure(w, patron, archetype, *, index=0, **fields):
    if "attributes" in fields:
        fields["attributes"] = neutral_attributes(**fields["attributes"])
    await w.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
        w.ids[index],
        json.dumps(
            {
                "class": archetype,
                "divine_favor": {"patron": patron, "level": 40, "max": 100},
                **fields,
            }
        ),
    )
    w.ctx.userdata.party.members[index].patron_id = patron
