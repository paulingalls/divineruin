"""Player references for release previews and catalog removal."""

from collections import defaultdict
from dataclasses import dataclass, field

import asyncpg
from seed_policy import PK_COLUMN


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
    history_selectors: tuple[str, ...] = ()
    history_players: str | None = None
    holding_where: str = "TRUE"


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


def consignors(item_filter: str, *, include_history: bool = False) -> str:
    returns = f"UNION ALL SELECT * FROM {entries('unreported_returns')}" if include_history else ""
    return f"""ARRAY(
        SELECT entry->>'consignor_id' FROM (
            SELECT * FROM {entries("consigned_items")}
            {returns}
        ) AS ledger(entry)
        WHERE {item_filter}
    )"""


OPEN_ASYNC = "s.data->>'status' <> 'collected'"
OPEN_TRAINING = "s.state <> 'complete'"
# Quest advancement records the detour anchor in completed_stages.
QUEST_STAGE = """(target.stage IS NULL OR s.data->>'stage_id' = target.stage
                 OR (s.data->'completed_stages') ? target.stage)"""

ACTIVITY_MATERIALS = tuple(
    map(
        contains,
        (
            "parameters,required_materials",
            "outcome,materials_consumed",
            "outcome,materials_returned",
        ),
    )
)

REFERENCES = (
    Reference("player_inventory", "items", (column("item_id"),)),
    Reference("player_inventory", "materials_catalog", (column("item_id"),)),
    Reference("player_inventory", "npcs", (column("stolen_from"),)),
    Reference(
        "player_quests",
        "quests",
        (column("quest_id"),),
        QUEST_STAGE,
        holding_where="s.data->>'status' IS DISTINCT FROM 'completed'",
    ),
    Reference(
        "players",
        "locations",
        tuple(
            map(
                scalar,
                (
                    "location_id",
                    "last_rested_settlement_id",
                    "travel_state,destination",
                ),
            )
        ),
    ),
    Reference("players", "archetypes", (scalar("class"),)),
    Reference("players", "racial_resonance_bonuses", (scalar("race"),)),
    Reference("players", "cultures", (scalar("culture"),)),
    Reference("players", "gods", (scalar("deity"), scalar("divine_favor,patron"))),
    Reference(
        "players",
        "companions",
        tuple(
            map(
                scalar,
                (
                    "companion,assigned_id",
                    "flags,companion_refusal,companion_id",
                    "flags,companion_player_initiated",
                ),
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
    Reference("character_spells", "spells", (column("spell_id"),)),
    Reference("spell_learning_progress", "spells", (column("spell_id"),)),
    Reference("character_abilities", "archetype_abilities", (column("ability_id"),)),
    Reference("character_mentor_variants", "mentor_variants", (column("variant_id"),)),
    Reference("mentor_variant_learning_progress", "mentor_variants", (column("variant_id"),)),
    Reference("character_active_variants", "mentor_variants", (column("variant_id"),)),
    Reference("character_active_variants", "archetype_abilities", (column("ability_id"),)),
    Reference("player_known_recipes", "recipes", (column("recipe_id"),)),
    Reference("companion_relationships", "companions", (column("companion_id"),)),
    Reference("player_reputation", "factions", (column("faction_id"),)),
    Reference("async_activities", "recipes", (scalar("parameters,recipe_id"),), OPEN_ASYNC),
    Reference(
        "async_activities",
        "npcs",
        (
            scalar("parameters,npc_id"),
            entry_matches("parameters.sources", "stolen_from"),
        ),
        OPEN_ASYNC,
    ),
    Reference(
        "async_activities",
        "items",
        (
            scalar("parameters,result_item_id"),
            scalar("parameters,item_id"),
            scalar("outcome,crafted_item_id"),
            *ACTIVITY_MATERIALS,
            scalar("outcome,item_id"),
        ),
        OPEN_ASYNC,
    ),
    Reference("async_activities", "materials_catalog", ACTIVITY_MATERIALS, OPEN_ASYNC),
    Reference(
        "async_activities",
        "gods",
        (scalar("parameters,craft_blessing,patron"),),
        OPEN_ASYNC,
    ),
    Reference(
        "async_activities",
        "errand_templates",
        (scalar("parameters,errand_type"), scalar("outcome,errand_type")),
        OPEN_ASYNC,
    ),
    Reference("async_activities", "locations", (scalar("parameters,destination"),), OPEN_ASYNC),
    Reference(
        "training_activities",
        "training_activity_types",
        (column("activity_type"),),
        OPEN_TRAINING,
    ),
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
    Reference(
        "merchant_state",
        "npcs",
        (column("npc_id"),),
        players=consignors("TRUE"),
        history_players=consignors("TRUE", include_history=True),
    ),
    Reference(
        "merchant_state",
        "items",
        (
            contains("current_inventory"),
            contains("buyback_history"),
            scalar("feature_item,item_id"),
            entry_matches("consigned_items", "item_id"),
        ),
        players=consignors("entry->>'item_id' = target.id"),
        history_selectors=(entry_matches("unreported_returns", "item_id"),),
        history_players=consignors("entry->>'item_id' = target.id", include_history=True),
    ),
    Reference("scene_state", "scenes", (column("scene_id"),), holding_where="NOT s.closed"),
)


HISTORY_REFERENCES = (
    Reference("event_occurrences", "events", (column("event_id"),)),
    Reference(
        "player_map_progress",
        "locations",
        (column("location_id"), contains("connections")),
    ),
    Reference("npc_dispositions", "npcs", (column("npc_id"),)),
)


def reference_tables(catalogs: set[str]) -> set[str]:
    return {reference.state for reference in REFERENCES if reference.catalog in catalogs}


async def player_impacts(
    conn: asyncpg.Connection, targets: list[Target], *, holdings_only: bool = False
) -> dict[Target, Impact]:
    by_catalog: dict[str, list[Target]] = defaultdict(list)
    for target in targets:
        by_catalog[target.table].append(target)
    impacts: dict[Target, Impact] = defaultdict(Impact)
    for ref in REFERENCES if holdings_only else (*REFERENCES, *HISTORY_REFERENCES):
        if not (selected := by_catalog[ref.catalog]):
            continue
        match = " OR ".join(ref.selectors if holdings_only else (*ref.selectors, *ref.history_selectors))
        players = ref.players if holdings_only or ref.history_players is None else ref.history_players
        where = ref.holding_where if holdings_only else ref.where
        if holdings_only:
            where = f"({ref.where}) AND ({where})"
        rows = await conn.fetch(
            f"""
            SELECT target.id, target.stage, {players} AS players
            FROM unnest($1::text[], $2::text[]) AS target(id, stage)
            JOIN public.{ref.state} AS s ON ({match})
            WHERE {where}
            """,
            [target.id for target in selected],
            [target.stage for target in selected],
        )
        for row in rows:
            impact = impacts[Target(ref.catalog, row["id"], row["stage"])]
            impact.counts[ref.state] = impact.counts.get(ref.state, 0) + 1
            impact.players.update(player for player in row["players"] if player is not None)
    return impacts


CascadeRelations = dict[str, dict[str, list[str]]]


async def cascade_relations(conn: asyncpg.Connection, tables: set[str]) -> CascadeRelations:
    relations: CascadeRelations = {}
    for table in sorted(tables):
        foreign_keys = await conn.fetch(
            """
            SELECT format('%I.%I', ns.nspname, child.relname) AS relation, quote_ident(source.attname) AS column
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
            f"public.{table}",
            PK_COLUMN.get(table, "id"),
        )
        by_child: dict[str, list[str]] = defaultdict(list)
        for fk in foreign_keys:
            by_child[fk["relation"]].append(fk["column"])
        relations[table] = by_child
    return relations


async def cascade_impacts(
    conn: asyncpg.Connection, targets: list[Target], relations: CascadeRelations
) -> dict[Target, Impact]:
    impacts: dict[Target, Impact] = defaultdict(Impact)
    for table, by_child in relations.items():
        ids = [target.id for target in targets if target.table == table]
        for relation, columns in by_child.items():
            match = " OR ".join(f"s.{column} = target.id" for column in columns)
            for row in await conn.fetch(
                f"""
                SELECT target.id, count(*) AS rows,
                       array_agg(DISTINCT s.player_id::text) FILTER (WHERE s.player_id IS NOT NULL) AS players
                FROM unnest($1::text[]) AS target(id)
                JOIN {relation} AS s ON ({match})
                GROUP BY target.id
                """,
                ids,
            ):
                impact = impacts[Target(table, row["id"])]
                impact.counts[relation.removeprefix("public.")] = row["rows"]
                impact.players.update(row["players"] or ())
    return impacts
