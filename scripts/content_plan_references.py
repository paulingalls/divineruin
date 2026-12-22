"""Live state selectors for the content release preview."""

from collections import defaultdict
from dataclasses import dataclass, field

import asyncpg


@dataclass(frozen=True, order=True)
class Target:
    table: str
    id: str
    stage: str | None = None


@dataclass
class Impact:
    players: set[str] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Reference:
    state: str
    catalog: str
    selectors: tuple[str, ...]
    where: str = "TRUE"
    players: str = "ARRAY[s.player_id]"


def column(name: str) -> str:
    return f"s.{name} = target.id"


def scalar(path: str) -> str:
    return f"s.data #>> '{{{path}}}' = target.id"


def contains(path: str) -> str:
    return f"(s.data #> '{{{path}}}') ? target.id"


def entries(path: str) -> str:
    return f"jsonb_path_query(s.data, 'strict $.{path}[*]', '{{}}', true)"


def entry_matches(path: str, key: str) -> str:
    return f"EXISTS (SELECT FROM {entries(path)} AS entry WHERE entry->>'{key}' = target.id)"


def consignors(item_filter: str) -> str:
    return f"""ARRAY(
        SELECT entry->>'consignor_id' FROM (
            SELECT * FROM {entries("consigned_items")}
            UNION ALL
            SELECT * FROM {entries("unreported_returns")}
        ) AS ledger(entry)
        WHERE {item_filter}
    )"""


OPEN_ASYNC = "s.data->>'activity_type' IS NOT NULL AND s.data->>'status' <> 'collected'"
OPEN_TRAINING = "s.state <> 'complete'"
# Quest advancement records the detour anchor in completed_stages.
QUEST_STAGE = """(target.stage IS NULL OR s.data->>'stage_id' = target.stage
                 OR (s.data->'completed_stages') ? target.stage)"""

REFERENCES = (
    Reference("player_inventory", "items", (column("item_id"),)),
    Reference("player_inventory", "npcs", (column("stolen_from"),)),
    Reference("player_quests", "quests", (column("quest_id"),), QUEST_STAGE),
    Reference(
        "players",
        "locations",
        tuple(map(scalar, ("location_id", "last_rested_settlement_id", "travel_state,destination"))),
    ),
    Reference("players", "archetypes", (scalar("class"),)),
    Reference("players", "racial_resonance_bonuses", (scalar("race"),)),
    Reference("players", "cultures", (scalar("culture"),)),
    Reference("players", "gods", (scalar("deity"), scalar("divine_favor,patron")), "target.id <> 'none'"),
    Reference(
        "players",
        "companions",
        tuple(
            map(
                scalar,
                ("companion,assigned_id", "flags,companion_refusal,companion_id", "flags,companion_player_initiated"),
            )
        ),
    ),
    Reference(
        "players",
        "items",
        (
            *(scalar(f"equipment,{slot},id") for slot in ("main_hand", "armor", "shield")),
            contains("weapon_infusions"),
        ),
    ),
    Reference("players", "spells", (scalar("concentration,spell_id"),)),
    Reference("god_whispers", "gods", (scalar("deity_id"),), "s.data->>'status' = 'pending'"),
    Reference("player_map_progress", "locations", (column("location_id"), contains("connections"))),
    Reference("character_spells", "spells", (column("spell_id"),)),
    Reference("spell_learning_progress", "spells", (column("spell_id"),)),
    Reference("character_abilities", "archetype_abilities", (column("ability_id"),)),
    Reference("character_mentor_variants", "mentor_variants", (column("variant_id"),)),
    Reference("mentor_variant_learning_progress", "mentor_variants", (column("variant_id"),)),
    Reference("character_active_variants", "mentor_variants", (column("variant_id"),)),
    Reference("character_active_variants", "archetype_abilities", (column("ability_id"),)),
    Reference("player_known_recipes", "recipes", (column("recipe_id"),)),
    Reference("npc_dispositions", "npcs", (column("npc_id"),)),
    Reference("companion_relationships", "companions", (column("companion_id"),)),
    Reference("player_reputation", "factions", (column("faction_id"),)),
    Reference("async_activities", "recipes", (scalar("parameters,recipe_id"),), OPEN_ASYNC),
    Reference(
        "async_activities",
        "npcs",
        (scalar("parameters,npc_id"), entry_matches("parameters.sources", "stolen_from")),
        OPEN_ASYNC,
    ),
    Reference(
        "async_activities",
        "items",
        (
            scalar("parameters,result_item_id"),
            contains("parameters,required_materials"),
            scalar("parameters,item_id"),
            scalar("outcome,crafted_item_id"),
            contains("outcome,materials_consumed"),
            contains("outcome,materials_returned"),
            scalar("outcome,item_id"),
        ),
        OPEN_ASYNC,
    ),
    Reference("async_activities", "gods", (scalar("parameters,craft_blessing,patron"),), OPEN_ASYNC),
    Reference(
        "async_activities",
        "errand_templates",
        (scalar("parameters,errand_type"), scalar("outcome,errand_type")),
        OPEN_ASYNC,
    ),
    Reference("async_activities", "locations", (scalar("parameters,destination"),), OPEN_ASYNC),
    Reference("training_activities", "training_activity_types", (column("activity_type"),), OPEN_TRAINING),
    *(
        Reference("training_activities", kind, (scalar(key),), OPEN_TRAINING)
        for kind, key in (
            ("training_programs", "program_id"),
            ("npcs", "mentor_id"),
            ("spells", "spell_id"),
            ("mentor_variants", "variant_id"),
            ("archetype_abilities", "ability_id"),
        )
    ),
    Reference(
        "workspace_rentals",
        "locations",
        (column("location_id"),),
        "(s.expires_at IS NULL OR s.expires_at > now())",
    ),
    Reference("merchant_state", "npcs", (column("npc_id"),), players=consignors("TRUE")),
    Reference(
        "merchant_state",
        "items",
        (
            contains("current_inventory"),
            contains("buyback_history"),
            scalar("feature_item,item_id"),
            entry_matches("consigned_items", "item_id"),
            entry_matches("unreported_returns", "item_id"),
        ),
        players=consignors("entry->>'item_id' = target.id"),
    ),
)


async def player_impacts(conn: asyncpg.Connection, targets: list[Target]) -> dict[Target, Impact]:
    by_catalog: dict[str, list[Target]] = defaultdict(list)
    for target in targets:
        by_catalog[target.table].append(target)
    impacts: dict[Target, Impact] = defaultdict(Impact)
    for ref in REFERENCES:
        if not (selected := by_catalog[ref.catalog]):
            continue
        match = " OR ".join(ref.selectors)
        rows = await conn.fetch(
            f"""
            SELECT target.id, target.stage, {ref.players} AS players
            FROM unnest($1::text[], $2::text[]) AS target(id, stage)
            JOIN {ref.state} AS s ON ({match})
            WHERE {ref.where}
            """,
            [target.id for target in selected],
            [target.stage for target in selected],
        )
        for row in rows:
            impact = impacts[Target(ref.catalog, row["id"], row["stage"])]
            impact.counts[ref.state] = impact.counts.get(ref.state, 0) + 1
            impact.players.update(player for player in row["players"] if player is not None)
    return impacts


async def cascade_counts(
    conn: asyncpg.Connection, targets: list[Target], pk_columns: dict[str, str]
) -> dict[Target, dict[str, int]]:
    counts = {}
    for table in sorted({target.table for target in targets}):
        foreign_keys = await conn.fetch(
            """
            SELECT format('%I.%I', ns.nspname, child.relname) AS relation,
                   child.relname AS name, quote_ident(source.attname) AS column
            FROM pg_constraint AS fk
            JOIN pg_class AS child ON child.oid = fk.conrelid
            JOIN pg_namespace AS ns ON ns.oid = child.relnamespace
            JOIN pg_attribute AS source ON source.attrelid = child.oid AND ARRAY[source.attnum] = fk.conkey
            JOIN pg_attribute AS target ON target.attrelid = fk.confrelid AND ARRAY[target.attnum] = fk.confkey
            WHERE fk.contype = 'f' AND fk.confdeltype = 'c' AND fk.confrelid = to_regclass($1)
              AND target.attname = $2 AND ns.nspname = 'public'
              AND EXISTS (
                  SELECT FROM pg_attribute WHERE attrelid = child.oid AND attname = 'player_id' AND NOT attisdropped
              )
            """,
            table,
            pk_columns.get(table, "id"),
        )
        breakdown: dict[tuple[str, str], list[str]] = defaultdict(list)
        for fk in foreign_keys:
            breakdown[fk["relation"], fk["name"]].append(fk["column"])
        ids = [target.id for target in targets if target.table == table]
        for (relation, name), columns in breakdown.items():
            match = " OR ".join(f"s.{column} = target.id" for column in columns)
            for row in await conn.fetch(
                f"""
                SELECT target.id, count(s.*) AS rows FROM unnest($1::text[]) AS target(id)
                LEFT JOIN {relation} AS s ON ({match})
                GROUP BY target.id
                """,
                ids,
            ):
                counts.setdefault(Target(table, row["id"]), {})[name] = row["rows"]
    return counts
