"""Build live state with independently distinguishable planner references."""

import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
from pack_files import edit_plain_words

import ability_persistence
import character_spells
import db_mutations
import mentor_variant_progress
from db_mutations_companion import insert_companion_relationship_if_absent
from db_mutations_reputation import adjust_player_faction_reputation

ROOT = Path(__file__).resolve().parents[4]


PLAN_LABEL_WORDS = ("plan", "region", "location", "culture")


def removable_rows(content: Path) -> dict[str, list[dict]]:
    originals = {
        kind: read_catalog(content, kind)
        for kind in (
            "action_sounds",
            "combat_sounds",
            "cultures",
            "regions",
            "voice_registry",
            "locations",
        )
    }
    extras = {
        "action_sounds": dict(originals["action_sounds"][0], id="action_plan_probe", export="ACTION_PLAN_PROBE"),
        "combat_sounds": dict(originals["combat_sounds"][0], id="combat_plan_probe", export="SOUND_PLAN_PROBE"),
        "cultures": dict(originals["cultures"][0], id="fixture_plan_culture", tie_order=900),
        "regions": dict(originals["regions"][0], id="fixture_plan_region", name="Plan Region"),
        "voice_registry": dict(
            originals["voice_registry"][0],
            character_id="PLAN_PROBE",
            voice_id="PLAN_PROBE",
            inworld_voice="PlanProbe",
            prompt_order=900,
        ),
        "locations": dict(
            originals["locations"][0],
            id="fixture_plan_location",
            exits={},
            name="Plan Location",
            map_position=dict(originals["locations"][0]["map_position"], x=97),
        ),
    }
    for kind, original in originals.items():
        write_catalog(content, kind, [*original, extras[kind]])
    edit_plain_words(content, *PLAN_LABEL_WORDS)
    return originals


def plan_command(release_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "scripts/content_release.py", "plan", str(release_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def release(content: Path, artifact: Path) -> Path:
    from content_release import build, write  # type: ignore[import-not-found]

    write(build(content.parent, artifact.stem), artifact)
    return artifact


def read_catalog(content: Path, catalog: str) -> list[dict]:
    return json.loads((content / f"{catalog}.json").read_text())


def write_catalog(content: Path, catalog: str, rows: list[dict] | dict) -> None:
    (content / f"{catalog}.json").write_text(json.dumps(rows))


async def snapshot(conn: asyncpg.Connection) -> dict[str, list[dict]]:
    tables = await conn.fetch("SELECT quote_ident(tablename) AS name FROM pg_tables WHERE schemaname = 'public'")
    return {
        name: [
            json.loads(row["value"])
            for row in await conn.fetch(f"SELECT to_jsonb(t)::text AS value FROM {name} AS t ORDER BY value")
        ]
        for (name,) in tables
    }


def catalog_lines(report: str) -> dict[str, dict[str, str]]:
    _, _, section = report.partition("Catalog changes:\n")
    section = section.split("Seed side effects:")[0]
    catalogs: dict[str, dict[str, str]] = {}
    for line in section.splitlines():
        if not line.startswith(" "):
            catalogs[line.removesuffix(":")] = entries = {}
        elif not line.startswith("    "):
            identity, description = line.strip().split(": ", 1)
            entries[identity] = description.split(" | ")[0]
    return catalogs


def comparable_delta(
    before: dict[str, list[dict]], after: dict[str, list[dict]], catalog_keys: dict[str, str]
) -> dict[str, dict[str, str]]:
    result = {}
    for table, key in catalog_keys.items():
        old = {row[key]: row for row in before[table]}
        new = {row[key]: row for row in after[table]}
        changes = {identity: "added" for identity in new.keys() - old.keys()}
        changes.update({identity: "removed" for identity in old.keys() - new.keys()})
        for identity in old.keys() & new.keys():
            if old[identity] != new[identity]:
                previous, current = old[identity]["data"], new[identity]["data"]
                fields = sorted(
                    field
                    for field in previous.keys() | current.keys()
                    if previous.get(field, ()) != current.get(field, ())
                )
                changes[identity] = f"changed [{', '.join(fields)}]"
        if changes:
            result[table] = changes
    return result


class PlanState:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self.players: dict[str, set[str]] = defaultdict(set)
        self.rows: dict[str, Counter[str]] = defaultdict(Counter)

    def expect(self, entity: str, table: str, player: str | None = None) -> None:
        self.rows[entity][table] += 1
        if player:
            self.players[entity].add(player)

    async def player(self, name: str, **data: object) -> str:
        await self.conn.execute("INSERT INTO players (player_id, data) VALUES ($1, $2)", name, json.dumps(data))
        return name

    def assert_impact(self, report: str, entity: str) -> None:
        players = ", ".join(sorted(self.players[entity]))
        tables = ", ".join(f"{table}: {count}" for table, count in sorted(self.rows[entity].items()))
        line = next(line for line in report.splitlines() if line.startswith(f"  {entity}: "))
        assert line.endswith(f" | players ({len(self.players[entity])}) [{players}] | rows [{tables}]"), line

    async def inventory(self, item: str, npc: str, other_item: str) -> None:
        holder = await self.player("holder")
        for tainted in (False, True):
            await db_mutations.add_inventory_item(holder, item, 1, tainted=tainted, conn=self.conn)
            self.expect(item, "player_inventory", holder)
        source = await self.player("theft")
        await db_mutations.add_inventory_item(source, other_item, 1, tainted=False, stolen_from=npc, conn=self.conn)
        self.expect(npc, "player_inventory", source)

    async def player_fields(self, ids: dict[str, str]) -> None:
        item, location, god, companion, spell = (ids[key] for key in ("item", "location", "god", "companion", "spell"))
        fields = (
            ("at_location", location, {"location_id": location}),
            ("rest_anchor", location, {"last_rested_settlement_id": location}),
            ("travel_end", location, {"travel_state": {"destination": location}}),
            ("archetype", ids["archetype"], {"class": ids["archetype"]}),
            ("race", ids["race"], {"race": ids["race"]}),
            ("culture", ids["culture"], {"culture": ids["culture"]}),
            ("deity", god, {"deity": god}),
            ("patron", god, {"divine_favor": {"patron": god}}),
            ("assigned", companion, {"companion": {"assigned_id": companion}}),
            ("refusal", companion, {"flags": {"companion_refusal": {"companion_id": companion, "kind": "hard"}}}),
            ("initiative", companion, {"flags": {"companion_player_initiated": companion}}),
            *(
                (f"equipment_{slot}", item, {"equipment": {slot: {"id": item}}})
                for slot in ("main_hand", "armor", "shield")
            ),
            ("infusion", item, {"weapon_infusions": {item: {"element": "fire"}}}),
            ("concentration", spell, {"concentration": {"spell_id": spell}}),
        )
        for name, entity, data in fields:
            self.expect(entity, "players", await self.player(name, **data))

    async def relationships(self, ids: dict[str, str]) -> None:
        npc, location, recipe, god, faction, companion = (
            ids[key] for key in ("npc", "location", "recipe", "god", "faction", "companion")
        )
        related = await self.player("npc_disposition")
        await db_mutations.set_npc_disposition(npc, related, "friendly", "met", conn=self.conn)
        self.expect(npc, "npc_dispositions", related)
        related = await self.player("companion_relationship")
        assert await insert_companion_relationship_if_absent(related, companion, conn=self.conn)
        self.expect(companion, "companion_relationships", related)
        related = await self.player("faction_reputation")
        await adjust_player_faction_reputation(related, faction, 1, "helped", conn=self.conn)
        self.expect(faction, "player_reputation", related)
        related = await self.player("recipe_known")
        assert await db_mutations.add_player_known_recipe(related, recipe, "training", conn=self.conn)
        self.expect(recipe, "player_known_recipes", related)
        for name, at, connections in (
            ("discovered", location, []),
            ("connected", ids["other_location"], [location]),
        ):
            related = await self.player(name)
            await db_mutations.upsert_map_progress(related, at, connections, conn=self.conn)
            self.expect(location, "player_map_progress", related)
        now = datetime.now(UTC)
        for name, expiry, active in (
            ("standing_rental", None, True),
            ("open_rental", now + timedelta(days=1), True),
            ("expired_rental", now - timedelta(days=1), False),
        ):
            related = await self.player(name)
            source = "standing" if expiry is None else "rental"
            await db_mutations.create_workspace_rental(related, location, "forge", source, expiry, conn=self.conn)
            if active:
                self.expect(location, "workspace_rentals", related)
        for status in ("pending", "played"):
            related = await self.player(f"whisper_{status}")
            await self.conn.execute(
                "INSERT INTO god_whispers (id, player_id, data) VALUES ($1, $1, $2)",
                related,
                json.dumps({"status": status, "deity_id": god}),
            )
            if status == "pending":
                self.expect(god, "god_whispers", related)

    async def abilities(self, ids: dict[str, str]) -> None:
        spell, ability, variant = (ids[key] for key in ("spell", "ability", "variant"))
        player = await self.player("spell_learned")
        for learned in (spell, ids["other_spell"]):
            await character_spells.record_learned(player, learned, "discovery", conn=self.conn)
            self.expect(learned, "character_spells", player)
        player = await self.player("spell_learning")
        await character_spells.advance_learning_cycle(player, spell, 3, conn=self.conn)
        self.expect(spell, "spell_learning_progress", player)
        player = await self.player("ability_learned")
        await ability_persistence.set_elective_equipped(player, ability, False, conn=self.conn)
        self.expect(ability, "character_abilities", player)
        player = await self.player("variant_learned")
        await mentor_variant_progress.record_unlocked(player, variant, conn=self.conn)
        self.expect(variant, "character_mentor_variants", player)
        player = await self.player("variant_learning")
        await mentor_variant_progress.seed_progress(player, variant, 3, conn=self.conn)
        self.expect(variant, "mentor_variant_learning_progress", player)
        player = await self.player("active_variant")
        await ability_persistence.set_active_variant(player, ability, variant, conn=self.conn)
        self.expect(variant, "character_active_variants", player)
        self.expect(ability, "character_active_variants", player)

    async def activities(self, ids: dict[str, str]) -> None:
        item, npc, god, recipe, errand, location = (
            ids[key] for key in ("item", "npc", "god", "recipe", "errand", "location")
        )
        cases = (
            ("crafting", "recipe", recipe, {"recipe_id": recipe}, {}),
            ("crafting", "artisan", npc, {"npc_id": npc}, {}),
            ("crafting", "result", item, {"result_item_id": item}, {}),
            ("crafting", "materials", item, {"required_materials": [item]}, {}),
            ("crafting", "blessing", god, {"craft_blessing": {"patron": god}}, {}),
            ("purification", "dirty_item", item, {"item_id": item}, {}),
            ("purification", "provenance", npc, {"sources": [{"stolen_from": npc, "quantity": 1}]}, {}),
            ("errand", "destination", location, {"destination": location}, {}),
            ("errand", "errand_type", errand, {"errand_type": errand}, {}),
            ("errand", "errand_result", errand, {}, {"errand_type": errand}),
            ("purification", "clean_item", item, {}, {"item_id": item}),
            ("crafting", "crafted_item", item, {}, {"crafted_item_id": item}),
            ("crafting", "consumed_items", item, {}, {"materials_consumed": [item]}),
            ("crafting", "returned_items", item, {}, {"materials_returned": [item]}),
        )
        for kind, name, entity, parameters, outcome in cases:
            player = await self.player(name)
            await self.activity(player, kind, "resolved" if outcome else "in_progress", parameters, outcome)
            self.expect(entity, "async_activities", player)
        await self.activity(await self.player("collected"), "crafting", "collected", {"result_item_id": item}, {})

    async def activity(self, player: str, kind: str, status: str, parameters: dict, outcome: dict) -> None:
        data = {"activity_type": kind, "status": status, "parameters": parameters, "outcome": outcome}
        await self.conn.execute(
            "INSERT INTO async_activities (id, player_id, data) VALUES ($1, $1, $2)", player, json.dumps(data)
        )

    async def training(self, ids: dict[str, str]) -> None:
        for field, key in (
            ("program_id", "program"),
            ("mentor_id", "npc"),
            ("spell_id", "spell"),
            ("variant_id", "variant"),
            ("ability_id", "ability"),
        ):
            player = await self.player(f"training_{field}")
            await self.conn.execute(
                "INSERT INTO training_activities (id, player_id, activity_type, data) VALUES ($1, $1, $2, $3)",
                player,
                ids["other_training_type"],
                json.dumps({field: ids[key]}),
            )
            self.expect(ids[key], "training_activities", player)
        for state in ("initiated", "complete"):
            player = await self.player(f"training_{state}")
            await self.conn.execute(
                "INSERT INTO training_activities (id, player_id, activity_type, state, data) VALUES ($1, $1, $2, $3, $4)",
                player,
                ids["training_type"],
                state,
                json.dumps({"spell_id": ids["spell"]} if state == "complete" else {}),
            )
            if state == "initiated":
                self.expect(ids["training_type"], "training_activities", player)

    async def merchant(self, item: str, merchants: list[str]) -> None:
        consignor = await self.player("consigning")
        returnee = await self.player("return_due")
        cases = (
            ({"current_inventory": {item: 1}}, None),
            ({"buyback_history": {item: 1}}, None),
            ({"feature_item": {"item_id": item}}, None),
            ({"consigned_items": [{"item_id": item, "consignor_id": consignor}]}, consignor),
            ({"unreported_returns": [{"item_id": item, "consignor_id": returnee}]}, returnee),
        )
        for npc, (shelf, player) in zip(merchants, cases, strict=True):
            await self.conn.execute("INSERT INTO merchant_state (npc_id, data) VALUES ($1, $2)", npc, json.dumps(shelf))
            self.expect(item, "merchant_state", player)
            self.expect(npc, "merchant_state", player)
