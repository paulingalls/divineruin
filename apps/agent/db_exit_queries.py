"""Read only the admission facts named by the relevant gates."""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

import asyncpg

import db
import scene_state
import world_flags
from db_quest_queries import ACTIVE_QUEST, QUEST_PROGRESS_JOIN
from exit_policy import ExitFacts, GateFacts, Requirement, requirement_leaves
from media_prefetch import media_candidates, order_media

Connection = asyncpg.Connection | asyncpg.Pool


async def _load(
    requirements: Iterable[Requirement],
    member_ids: Sequence[str],
    *,
    conn: Connection | None = None,
    art_release: int | None = None,
) -> tuple[GateFacts, set[str]]:
    demand: dict[str, set[str]] = defaultdict(set)
    for requirement in requirements:
        for _, kind, value in requirement_leaves(requirement):
            if kind in ("quest_stage", "quest_stage_exact"):
                demand[kind].add(value["quest"])
            elif kind == "scene_state":
                demand[kind].add(value["scene"])
            elif kind == "faction_tier":
                demand[kind].add(value["faction"])
            else:
                demand[kind].add(str(value))

    arguments: list = []
    members = []
    projections = []

    def bind(value: object) -> str:
        arguments.append(value)
        return f"${len(arguments)}"

    if member_ids:
        if flags := demand.get("player_flag"):
            keys = bind(sorted(flags))
            members.append(f"""(SELECT jsonb_agg(key) FROM jsonb_each(p.data->'flags')
                WHERE key = ANY({keys}::text[]) AND value IN ('true'::jsonb, '"true"'::jsonb)) AS flags""")
        if items := demand.get("item"):
            keys = bind(sorted(items))
            members.append(f"""(SELECT jsonb_agg(item->>'id')
                FROM jsonb_array_elements(inventory_snapshot(p.player_id)->'inventory') item
                WHERE item->>'id' = ANY({keys}::text[])
                AND COALESCE((item->'slot_info'->>'quantity')::integer, 1) > 0) AS items""")
        if scenes := demand.get("scene_state"):
            members.append(scene_state.gate_projection(bind(sorted(scenes))))
        if "no_active_quest" in demand:
            members.append(
                f"EXISTS (SELECT 1 FROM public.player_quests pq {QUEST_PROGRESS_JOIN} "
                f"WHERE pq.player_id=p.player_id AND {ACTIVE_QUEST}) AS has_active_quest"
            )
        if "level_at_least" in demand:
            members.append("p.data->'level' AS level")
        if quests := {
            quest for kind in ("quest_stage", "quest_completed", "quest_stage_exact") for quest in demand[kind]
        }:
            keys = bind(sorted(quests))
            members.append(f"""(SELECT jsonb_object_agg(quest_id, data) FROM public.player_quests
                WHERE player_id = p.player_id AND quest_id = ANY({keys}::text[])) AS quests""")
        if quests := demand.get("quest_stage"):
            keys = bind(sorted(quests))
            projections.append(f"""(SELECT jsonb_object_agg(id, data->'stages') FROM quests
                WHERE id = ANY({keys}::text[])) AS stages""")
        if factions := demand.get("faction_tier"):
            keys = bind(sorted(factions))
            members.append(f"""(SELECT jsonb_object_agg(faction_id, data->'value') FROM public.player_reputation
                WHERE player_id = p.player_id AND faction_id = ANY({keys}::text[])) AS reputation""")
            projections.append(f"""(SELECT jsonb_object_agg(id, data->'reputation_tiers') FROM factions
                WHERE id = ANY({keys}::text[])) AS tiers""")
        if members:
            roster = bind(member_ids)
            projections.append(
                f"(SELECT jsonb_agg(r) FROM (SELECT p.player_id, {', '.join(members)} "
                f"FROM public.players p WHERE p.player_id = ANY({roster}::text[])) r) AS members"
            )
    world = {world_flags.flag_key(key) for key in demand.get("world_flag", ())}
    beats = {world_flags.flag_key(key, beat=True): key for key in demand.get("beat", ())}
    if world or beats:
        keys = bind(sorted(world | beats.keys()))
        projections.append(f"({world_flags.READ_FLAGS.format(keys=keys)}) AS world")
    if art_release is not None:
        release = bind(art_release)
        projections.append(f"""(SELECT CASE WHEN json_typeof(catalogs->'location_art.json') = 'array'
            THEN jsonb_path_query_array((catalogs->'location_art.json')::jsonb, '$[*].id') END
            FROM public.content_releases WHERE id = {release}) AS art""")
    if not projections:
        return GateFacts(), set()

    connection = conn or await db.get_pool()
    raw = await connection.fetchrow("SELECT " + ", ".join(projections), *arguments)
    assert raw is not None
    row = {key: json.loads(value) for key, value in raw.items() if value is not None}
    if art_release is not None and "art" not in row:
        raise ValueError(f"Content release {art_release} has no location art catalog")
    active = set(row.get("world", []))
    return (
        GateFacts(
            members={
                member["player_id"]: ExitFacts(
                    set(member.get("flags") or ()),
                    set(member.get("items") or ()),
                    member.get("level") or 0,
                    member.get("quests") or {},
                    member.get("reputation") or {},
                    member.get("scenes") or {},
                    member.get("has_active_quest", False),
                )
                for member in row.get("members", [])
            },
            world=active & world,
            beats={beats[key] for key in active & beats.keys()},
            quest_stages={key: [stage["id"] for stage in stages] for key, stages in row.get("stages", {}).items()},
            faction_tiers=row.get("tiers", {}),
        ),
        set(row.get("art", [])),
    )


async def load_exit_facts(
    member_ids: Sequence[str], requirements: Iterable[Requirement], *, conn: Connection | None = None
) -> GateFacts:
    facts, _ = await _load(requirements, member_ids, conn=conn)
    return facts


async def load_media_prefetch(
    location_id: str | None, locations: Mapping[str, dict], member_ids: Sequence[str], *, conn: Connection | None = None
) -> list[str]:
    release = db.pinned_content_release()
    if release is None or not location_id:
        return []
    facts, art = await _load(media_candidates(location_id, locations), member_ids, conn=conn, art_release=release)
    return order_media(location_id, locations, art, facts)
