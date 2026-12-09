import asyncio
import json
import logging
import os
import re
import sys
import time
from collections.abc import MutableMapping
from pathlib import Path

from livekit import agents
from livekit.agents import AgentServer, AgentSession
from livekit.agents.__main__ import main as livekit_main

import db
import db_content_queries
import db_mutations
import db_queries
import session_outcome
from error_line import install as install_error_lines
from gameplay_llm import gameplay_llm_api_key
from leave_request_handler import LeaveRequestHandler
from media_dir import validate_media_dir
from participant_lifecycle import _setup_reconnection
from production_preflight import is_production, production_preflight, validate_production_env
from region_types import REGION_CITY
from session_data import CreationState, SessionData
from session_startup import _make_agent_session, start_gameplay_session, start_session
from speech_delivery import deliver_speech
from voices import NONVERBAL_VOICE_KEYS, ROLE_VOICE_KEYS, VOICES

logging.basicConfig(level=logging.INFO)
install_error_lines("agent")
logger = logging.getLogger("divineruin.dm")

REQUIRED_ENV_VARS = [
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "ANTHROPIC_API_KEY",
    "DEEPGRAM_API_KEY",
    "INWORLD_API_KEY",
    "DATABASE_URL",
    "REDIS_URL",
    "INTERNAL_SECRET",
]


def validate_env() -> None:
    """Fail loud on missing env; warn on an unset authored voice, RAISE on an unset role voice.

    An empty-but-registered VOICES value resolves to DM_NARRATOR (voices.get_voice_config),
    so an unset role voice is not a degraded deploy, it is a silent all-narrator one: every
    generated townsfolk speaks as the DM. Non-role voices keep the warning — COMPANION_SABLE
    is deliberately empty (she is non-verbal) and other authored characters may be too.

    Two populated keys resolving to the SAME voice id raises last: the checks above are
    "cannot boot at all", this one is "boots wrong". Nothing on the committed files can catch
    it — .env.example is correct and has its own guard, while the live .env nothing reads is
    where the EMRIS/LIRA collision actually sat.
    """
    try:
        provider_api_key = gameplay_llm_api_key()
    except ValueError as exc:
        raise OSError(str(exc)) from exc
    required = dict.fromkeys((*REQUIRED_ENV_VARS, provider_api_key))
    missing = [v for v in required if not os.getenv(v)]
    unwarned = set(ROLE_VOICE_KEYS) | NONVERBAL_VOICE_KEYS
    empty_voices = [k for k, v in VOICES.items() if not v and k not in unwarned]
    if empty_voices:
        logger.warning("Voice IDs not set for: %s", ", ".join(empty_voices))
    if missing:
        raise OSError(f"Missing required environment variables: {', '.join(missing)}")
    unset_roles = [k for k in ROLE_VOICE_KEYS if not VOICES.get(k)]
    if unset_roles:
        raise OSError(
            "Role voices not configured — generated townsfolk would all speak in the DM's "
            f"voice. Set INWORLD_VOICE_<KEY> for: {', '.join(unset_roles)}"
        )

    by_voice: dict[str, list[str]] = {}
    for key, voice in VOICES.items():
        if voice:
            by_voice.setdefault(voice, []).append(key)
    collisions = {v: ks for v, ks in sorted(by_voice.items()) if len(ks) > 1}
    if collisions:
        detail = "; ".join(f"{v} shared by {', '.join(ks)}" for v, ks in collisions.items())
        raise OSError(f"Two characters would sound identical — one Inworld voice per VOICES key: {detail}")


START_LOCATION = "accord_guild_hall"


server = AgentServer()


def _livekit_cli_argv(argv: list[str], entrypoint: Path, environ: MutableMapping[str, str]) -> list[str]:
    if argv[:1] == ["dev"]:
        # The deprecated `dev` command set this and `start --dev` does not. livekit's is_dev_mode()
        # selects the full v1 turn detector and enables adaptive interruption off LiveKit Cloud.
        environ["LIVEKIT_DEV_MODE"] = "1"
        return ["start", str(entrypoint), "--dev", "--log-format", "colored", "--log-level", "DEBUG", *argv[1:]]
    if argv[:1] == ["start"]:
        return ["start", str(entrypoint), *argv[1:]]
    return argv


def _extract_player_id(ctx: agents.JobContext) -> str:
    """Extract player_id from dispatch metadata.

    Falls back to 'player_1' in development; raises ValueError in production.
    """
    metadata = ctx.job.metadata if ctx.job else None
    if metadata:
        try:
            data = json.loads(metadata)
            pid = data.get("player_id")
            if isinstance(pid, str) and pid:
                if not re.match(r"^[a-zA-Z0-9_-]+$", pid) or len(pid) > 64:
                    logger.warning("Invalid player_id in metadata: %r", pid)
                else:
                    return pid
        except (json.JSONDecodeError, TypeError):
            pass
    env = os.getenv("AGENT_ENV", "development")
    if env == "production":
        raise ValueError("Missing or invalid player_id in dispatch metadata (production)")
    logger.warning("No player_id in dispatch metadata — falling back to 'player_1' (env=%s)", env)
    return "player_1"


def _build_recap_instruction(last_summary: dict | None) -> str:
    """Build a recap instruction from the previous session's summary."""
    if not last_summary:
        return ""

    parts: list[str] = []

    summary_text = last_summary.get("summary", "")
    if summary_text:
        parts.append(f"Last session: {summary_text.strip()}")

    key_events = last_summary.get("key_events", [])
    if key_events:
        events_str = "; ".join(key_events[:5])
        parts.append(f"Key events: {events_str}.")

    next_hooks = last_summary.get("next_hooks", [])
    if next_hooks:
        hooks_str = "; ".join(next_hooks[:2])
        parts.append(f"Unresolved threads to weave in: {hooks_str}.")

    decisions = last_summary.get("decisions", [])
    if decisions:
        dec_str = "; ".join(decisions[:3])
        parts.append(f"Player choices that matter: {dec_str}.")

    if not parts:
        return ""

    return " " + " ".join(parts)


def _session_with_listeners(model: str, userdata: SessionData) -> AgentSession:
    session = _make_agent_session(model, userdata)
    session_outcome.watch_close(session, userdata)
    assert userdata.room is not None
    handler = LeaveRequestHandler(userdata.room, session, userdata)
    handler.start()
    session.on("close", handler.stop)
    return session


async def _join_session_end(ctx: agents.JobContext) -> None:
    """Wait for the end-of-session recap to finish publishing before the room goes away.

    The job runner awaits this AFTER AgentSession.aclose() and BEFORE room.disconnect()
    (ipc/job_proc_lazy_main.py:437-479) — the only awaitable point in between. The close
    event that spawns the recap is emitted synchronously (rtc/event_emitter.py), so the
    handler can only start a task; unjoined, that task races room.disconnect() and
    publish_game_event drops the recap with "Room disconnected, skipping".
    """
    try:
        sd = ctx.primary_session.userdata
    except RuntimeError:
        return  # no AgentSession was ever started for this job
    if sd.limits is not None:
        await sd.limits.aclose()
    tasks = [task for task in (sd.session_end_task, sd.multiplayer_close_task) if task is not None]
    results = await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)
    failures = [result for result in results if isinstance(result, BaseException)]
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise BaseExceptionGroup("session end cleanup failed", failures)


@server.rtc_session(agent_name="divineruin-dm", on_session_end=_join_session_end)
async def dm_session(ctx: agents.JobContext) -> None:
    player_id = _extract_player_id(ctx)
    # Like _extract_player_id, a job-less console session (development) falls back to the room.
    room_name = ctx.job.room.name if ctx.job else ctx.room.name
    async with session_outcome.startup(player_id, room_name) as (session_id, predecessor):
        if session_id is None:
            return
        await _start_dm_session(ctx, player_id, session_id, predecessor)


async def _start_dm_session(ctx, player_id, session_id, predecessor) -> None:
    # Load the archetype chassis once per agent process. The XP Resolve / update_quest
    # call calculate_max_hp -> get_archetype_chassis, which needs the chassis
    # populated (M2.1 folded the old module-level HP/resource constants into the
    # DB-loaded SSOT). The async worker loads it separately at its own startup.
    from archetypes import is_loaded, load_archetypes

    if not is_loaded():
        await load_archetypes()

    # Load the spell catalog once per agent process (M3.3 casting SSOT). activate (spell
    # path) / get_spell_info read it, and spell-backed caster CORE abilities compose their
    # cast DATA from it (Try 2) — so it MUST load before abilities below.
    from spells import is_loaded as spells_is_loaded
    from spells import load_spells

    if not spells_is_loaded():
        await load_spells()

    # Load the racial Resonance bonus table once per agent process (M3.4 — story-001).
    # The M3.4 racial cast-time wiring reads it via get_racial_resonance_modifier.
    from racial_resonance import is_loaded as racial_resonance_is_loaded
    from racial_resonance import load_racial_resonance

    if not racial_resonance_is_loaded():
        await load_racial_resonance()

    # Load the archetype abilities once per agent process (M2.2). The DM voices
    # ability activations via activate (ability path), which reads this map.
    from abilities import is_loaded as abilities_is_loaded
    from abilities import load_abilities

    if not abilities_is_loaded():
        await load_abilities()

    # Load the archetype milestones once per agent process (M2.3). The XP Resolve's
    # auto-grant loop and the `select` verb both read this map.
    from milestones import is_loaded as milestones_is_loaded
    from milestones import load_milestones

    if not milestones_is_loaded():
        await load_milestones()

    # Load the mentor variant catalog once per agent process (M9). activate() resolves a
    # variant id against this map, so an unloaded catalog makes every variant unroutable.
    from mentor_variants import is_loaded as mentor_variants_is_loaded
    from mentor_variants import load_mentor_variants

    if not mentor_variants_is_loaded():
        await load_mentor_variants()

    # Load the role archetype catalog once per agent process (M6.1). NPC stat-block
    # templates (services, combat stats, disposition baselines) consumed by
    # create_npc_from_archetype and settlement generation (M6.2).
    from role_archetypes import is_loaded as role_archetypes_is_loaded
    from role_archetypes import load_role_archetypes

    if not role_archetypes_is_loaded():
        await load_role_archetypes()

    # Settlement population templates (content/settlement_templates.json) — per-tier role
    # counts + personality modifiers consumed by settlement NPC generation (M6.2, story-003).
    # Guarded so the seed_settlement_templates test fixture skips the DB fetch.
    from settlement_templates import is_loaded as settlement_templates_is_loaded
    from settlement_templates import load_settlement_templates

    if not settlement_templates_is_loaded():
        await load_settlement_templates()

    # Authored NPC catalog (content/npcs.json) for synchronous narration consumers —
    # activity_templates derives crafting/training personas from it (story-004 shim
    # consolidation). Guarded so the seed_npcs test fixture skips the DB fetch.
    from npcs import is_loaded as npcs_is_loaded
    from npcs import load_npcs

    if not npcs_is_loaded():
        await load_npcs()

    # Companion catalog (content/companions.json) — typed combat profiles + scaling_rules for
    # the 4 companions. Guarded so the seed_companion_profiles test fixture skips the DB fetch.
    from companion_profiles import is_loaded as companion_profiles_is_loaded
    from companion_profiles import load_companion_profiles

    if not companion_profiles_is_loaded():
        await load_companion_profiles()

    import world_cultures
    import world_regions

    if not world_cultures.is_loaded():
        await world_cultures.load_cultures()
    if not world_regions.is_loaded():
        await world_regions.load_regions()

    # Determine session type: new player (creation) vs returning
    player = None
    last_summary = predecessor.summary
    try:
        player = await db_queries.get_player(player_id)
    except Exception:
        logger.warning("Failed to load player/session data", exc_info=True)

    needs_creation = player is None or not player.get("name")

    # Both paths link RoomIO to the primary player, which reads room.local_participant while
    # session.start sets up — before LiveKit's own auto-connect. Connect first.
    await ctx.connect()

    if needs_creation:
        # --- Character creation mode ---
        # PrologueAgent plays audio, hands off to CreationAgent,
        # which guides creation; finalize_character hands off to OnboardingAgent.
        from prologue_agent import PrologueAgent

        userdata = SessionData(
            player_id=player_id,
            session_id=session_id,
            location_id="",
            room=ctx.room,
            creation_state=CreationState(),
        )
        session = _session_with_listeners("claude-sonnet-4-20250514", userdata)
        prologue_agent = PrologueAgent()
        await start_session(ctx.room, session, prologue_agent, userdata)
        _setup_reconnection(ctx.room, session, userdata, prologue_agent)
    else:
        # --- Existing gameplay flow ---
        assert player is not None  # guaranteed by needs_creation check
        if player.get("location_id") or predecessor.prior_summary is not None:
            location_id = player.get("location_id") or START_LOCATION
            is_first_session = False
        else:
            location_id = "accord_market_square"
            is_first_session = True

        # Extract patron deity from player data
        divine_favor = player.get("divine_favor", {})
        patron_id = divine_favor.get("patron", "none") if divine_favor else "none"

        userdata = SessionData(
            player_id=player_id,
            session_id=session_id,
            location_id=location_id,
            room=ctx.room,
            patron_id=patron_id,
        )

        # Fresh session: rehydrate persisted resonance/concentration from players.data and the
        # veil ward from the session's location scope (M24: the ward is scope-owned, not per-player),
        # increment the player session_count once, and set+persist the gated Thessyn flickering_bonus
        # (M3.5 / story-004). dm_session runs once per fresh session (reconnects reuse SessionData via
        # _setup_reconnection), so the counter ticks exactly once.
        from session_hydration import hydrate_session_state

        await hydrate_session_state(userdata, player)

        if player.get("flags", {}).get("companion_met"):
            from companion_relationship_queries import hydrate_assigned_companion_state

            companion = await hydrate_assigned_companion_state(player_id, player)
            if companion is not None:
                companion.last_speech_time = time.time()
                userdata.companion = companion
                logger.info("Companion %s loaded for returning player", companion.name)

        # Check for mid-onboarding reconnection
        onboarding_beat = player.get("flags", {}).get("onboarding_beat")
        from onboarding_tools import FINAL_BEAT, ONBOARDING_COMPLETE

        if isinstance(onboarding_beat, int) and onboarding_beat > FINAL_BEAT:
            await db_mutations.set_player_flag(player_id, "onboarding_beat", ONBOARDING_COMPLETE)
            onboarding_beat = ONBOARDING_COMPLETE
        if isinstance(onboarding_beat, int):
            from companion_profiles import select_companion_for_archetype
            from onboarding_agent import OnboardingAgent

            userdata.onboarding_beat = onboarding_beat
            session = _session_with_listeners("claude-haiku-4-5-20251001", userdata)
            # Resolve the companion from the archetype, NOT from userdata.companion: that is
            # written only when the companion_met flag is already set, so a player reconnecting
            # AT beat 3 has None there — and beat 3 is where the companion is staged.
            onboarding_agent = OnboardingAgent(
                onboarding_beat=onboarding_beat,
                companion_id=select_companion_for_archetype(player["class"]),
                publish_session_init=True,
            )
            await start_session(ctx.room, session, onboarding_agent, userdata)
            _setup_reconnection(ctx.room, session, userdata, onboarding_agent)
            if userdata.favor_loss:
                patron, loss = userdata.favor_loss
                await deliver_speech(
                    session,
                    instructions=(
                        f"{patron}'s displeasure has cost the player {loss} favor. "
                        "Let the player hear that displeasure now, then resume the current onboarding beat."
                    ),
                    logger=logger,
                    description=f"Onboarding return favor loss for player {player_id}",
                    failure_level=logging.ERROR,
                )
            return

        # Dispatch correct gameplay agent based on location's region_type
        from gameplay_agent import create_gameplay_agent

        location_data = await db_content_queries.get_location(location_id)
        region_type = location_data.get("region_type", REGION_CITY) if location_data else REGION_CITY
        gameplay_agent = create_gameplay_agent(region_type, location_id, companion=userdata.companion)

        session = _session_with_listeners("claude-haiku-4-5-20251001", userdata)

        await start_gameplay_session(ctx.room, session, gameplay_agent, userdata)

        _setup_reconnection(ctx.room, session, userdata, gameplay_agent)

        if predecessor.skip_reason:
            logger.warning(
                "Recap skipped for player %s predecessor %s: %s",
                player_id,
                predecessor.session_id,
                predecessor.skip_reason,
            )

        # --- Initial greeting ---
        favor_instruction = ""
        if userdata.favor_loss:
            patron, loss = userdata.favor_loss
            favor_instruction = (
                f" {patron}'s displeasure has cost the player {loss} favor. "
                "Let the player hear that displeasure in the opening narration."
            )
        if is_first_session:
            await deliver_speech(
                session,
                instructions=(
                    f"Call enter_location with '{location_id}' to get the full scene context. "
                    "Do NOT tell the player you are looking anything up or setting a scene. "
                    "Do NOT use meta-language like 'setting the scene' or 'let me describe'. "
                    "Just BE the narrator — start directly with what the player experiences. "
                    "The player steps into the market square of the Accord of Tides. It's evening. "
                    "The market is winding down — vendors packing stalls, the smell of salt and fried fish. "
                    f"Describe the atmosphere with one vivid sensory detail.{favor_instruction} "
                    "End with something that invites the player to look around or explore."
                ),
                logger=logger,
                description=f"First-session greeting for player {player_id}",
                failure_level=logging.ERROR,
            )
        else:
            recap = _build_recap_instruction(last_summary)
            await deliver_speech(
                session,
                instructions=(
                    f"Call enter_location with '{location_id}' to get the full scene context. "
                    "Do NOT tell the player you are looking anything up or setting a scene. "
                    "Just BE the narrator — start directly with what the player experiences. "
                    f"The player returns to the world.{recap}{favor_instruction} "
                    "Describe where they are now with one atmospheric sentence. "
                    "Remind them of their current situation through narration, not summary. "
                    "End with something that invites action."
                ),
                logger=logger,
                description=f"Returning-session greeting for player {player_id}",
                failure_level=logging.ERROR,
            )


if __name__ == "__main__":
    validate_production_env()
    validate_env()
    validate_media_dir()
    if is_production():
        asyncio.run(production_preflight("agent"))
    import atexit

    def _cleanup_db() -> None:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(db.close_all())  # noqa: RUF006
            else:
                loop.run_until_complete(db.close_all())
        except Exception:
            pass

    atexit.register(_cleanup_db)
    raise SystemExit(livekit_main(_livekit_cli_argv(sys.argv[1:], Path(__file__).resolve(), os.environ)))
