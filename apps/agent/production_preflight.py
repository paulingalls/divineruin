"""Production startup checks run before LiveKit registration or worker polling."""

import asyncio
import importlib
import logging
import os
import sys
from contextlib import nullcontext

import asyncpg

import db
from world_schema import ContentSchemaError

logger = logging.getLogger("divineruin.preflight")
DEADLINE = 15
CATALOGS = (
    ("world_regions", "load_regions"),
    ("world_cultures", "load_cultures"),
    ("archetypes", "load_archetypes"),
    ("_gods_content", "load_god_catalog"),
    ("aethos_clock", "load_world_clock"),
    ("action_sound_content", "load_sound_catalogs"),
    ("creature_loot_catalog", "load_loot_ids"),
    ("encounter_registry_catalog", "load_encounter_families"),
    ("unbound_autonomy", "load_unbound_catalog"),
    ("ability_registry_catalog", "load_ability_modules"),
    ("scene_encounter_registry_catalog", "load_scene_encounters"),
    ("spells", "load_spells"),
    ("racial_resonance", "load_racial_resonance"),
    ("creation_subset", "load_creation_offer"),
    ("abilities", "load_abilities"),
    ("milestones", "load_milestones"),
    ("ability_variants", "load_ability_variants"),
    ("role_archetypes", "load_role_archetypes"),
    ("settlement_templates", "load_settlement_templates"),
    ("npcs", "load_npcs"),
    ("companion_profiles", "load_companion_profiles"),
    ("voices", "load_voices"),
    ("prompt_world", "load_prompt_world"),
)


class PreflightError(RuntimeError):
    """Safe startup diagnostic; its cause can contain credentials from a malformed URL."""


def is_production() -> bool:
    return os.getenv("AGENT_ENV", "development") == "production"


def validate_production_env() -> None:
    if not is_production():
        return
    missing = [
        name
        for name in (
            "SERVER_URL",
            "DATABASE_URL",
            "REDIS_URL",
            "INTERNAL_SECRET",
            "ANTHROPIC_API_KEY",
            "INWORLD_API_KEY",
        )
        if not os.getenv(name, "").strip()
    ]
    if missing:
        raise OSError("Missing required production environment variables: " + ", ".join(missing))


async def load_catalogs(command: str, *, require_nonempty: bool = False) -> None:
    catalogs = list(CATALOGS)
    if command == "world":
        catalogs = [row for row in catalogs if row[0] == "aethos_clock"]
    elif command == "worker":
        catalogs = [("training_rules", "load_training_activity_types")] + [
            row for row in catalogs if row[0] != "settlement_templates"
        ]
    for name, loader in catalogs:
        await load_catalog(name, loader, require_nonempty=require_nonempty)
    if require_nonempty:
        logger.info("Preflight content validated: %s", command)


async def load_catalog(name: str, loader: str, *, require_nonempty: bool) -> None:
    try:
        module = importlib.import_module(name)
        async with asyncio.timeout(DEADLINE) if require_nonempty else nullcontext():
            await getattr(module, loader)()
        if require_nonempty:
            loaded = bool(module.TRAINING_ACTIVITY_CONFIG) if name == "training_rules" else module.is_loaded()
            if not loaded:
                raise ValueError("required catalog is empty")
    except PreflightError:
        raise
    except ContentSchemaError as exc:
        raise PreflightError(f"Content preflight failed: {exc}") from exc
    except Exception as exc:
        catalog = getattr(sys.modules.get(name), "CATALOG_TABLE", name)
        raise PreflightError(f"Content preflight failed: {catalog}") from exc


async def production_preflight(command: str) -> None:
    try:
        await _production_preflight(command)
    except PreflightError as exc:
        logger.error("%s", exc)
        raise SystemExit(1) from None


async def _production_preflight(command: str) -> None:
    validate_production_env()
    logger.info("Preflight environment validated")
    try:
        try:
            async with asyncio.timeout(DEADLINE):
                if command == "agent":
                    release_id = await db.pin_content_release()
                else:
                    pool = await db.get_pool()
                    release_id = await pool.fetchval("SELECT public.admit_content_release()")
                if is_production() and release_id is None:
                    raise PreflightError("Production preflight requires a recorded release in content_releases")
        except asyncpg.InvalidSchemaNameError as exc:
            raise PreflightError(str(exc)) from exc
        except PreflightError:
            raise
        except Exception as exc:
            raise PreflightError("Postgres preflight failed") from exc
        logger.info("Preflight Postgres query succeeded")
        await load_catalogs(command, require_nonempty=True)
        try:
            async with asyncio.timeout(DEADLINE):
                redis = await db.get_redis()
                await redis.ping()
        except Exception as exc:
            raise PreflightError("Valkey preflight failed") from exc
        logger.info("Preflight Valkey PING succeeded")
    finally:
        try:
            async with asyncio.timeout(DEADLINE):
                await db.close_all()
        except Exception as exc:
            raise PreflightError("Preflight resource cleanup failed") from exc
    logger.info("Preflight resources closed; preflight complete")
