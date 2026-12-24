"""Scene encounter admission and arbitration through the seeded combat entry."""

import importlib
import json
import logging
from dataclasses import replace
from pathlib import Path

import asyncpg
import pytest
from acceptance.choir_harness import HOME, ChoirFight
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.first_episode_settlement_harness import fragment_player as fragment_player
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS
from acceptance.test_architect_fight import fight as fight
from acceptance.test_lost_scout import scout as scout
from pack_files import pack_file

import architect_scene
import choir_scene
import db_activity_queries
import db_queries
import db_quest_queries
import scene_encounter_registry as scenes
from combat_end import end_combat
from production_preflight import production_preflight
from scene_encounter_registry_catalog import load_scene_encounters

pytestmark = pytest.mark.pack_acceptance


async def test_scene_finish_surfaces_facts_and_its_own_cue(fight: GnasherHarness) -> None:
    cue = "The scene is quiet now."
    facts = {"resolved": True}

    def finish(session, pending):
        return scenes.SceneFinish(facts=facts, cue=cue)

    try:
        scenes.install(
            {"custom": scenes.SceneEncounter("custom", owns=lambda state: True, content_ids={}, finish=finish)}
        )
        receipt = await fight.command("end_combat", {"outcome": "fled"})
        assert receipt["scene_encounters"] == {"custom": facts}
        summary = " ".join(message.text_content or "" for message in fight.session.current_agent.chat_ctx.messages())
        assert cue in summary
    finally:
        await load_scene_encounters()


async def test_rider_settlement_requires_registration(fragment_player) -> None:
    ctx = await fragment_player()
    player_id = ctx.userdata.player_id
    try:
        scenes.install({})
        _, receipt = await end_combat(ctx, "fled")
        result = json.loads(receipt)
        assert result["scene_encounters"] == {}
        assert "first_episode" not in result
        player = await db_queries.get_player(player_id)
        assert player is not None and player["flags"]["first_episode"] == "rider"
        assert await db_quest_queries.get_player_quest(player_id, "greyvale_anomaly") is None
        inventory = await db_queries.get_player_inventory(player_id)
        assert not any(row["id"] == "greyvale_veil_fragment" for row in inventory)
    finally:
        await load_scene_encounters()


@pytest.mark.parametrize(
    "key, role, ids, tags, diagnostic",
    [
        ("first_episode", "arrival", (), (), "requires a place selector"),
        ("first_episode", "hint", (), (), "requires a place selector"),
        ("lost_scout", "discovery", (), (), "requires a place selector"),
        ("lost_scout", "departure", (), (), "requires a place selector"),
        ("lost_scout", "scene_facts", (), (), "requires a place selector"),
        ("first_episode", "arrival", (), ("market",), "scene tags are not allowed"),
        ("first_episode", "arrival", (" ",), (), "expected tuples of nonblank place selectors"),
        ("first_episode", "arrival", "market", (), "expected tuples of nonblank place selectors"),
    ],
)
async def test_admission_refuses_invalid_scene_places(
    reset_db_pool, caplog, capsys, monkeypatch, key, role, ids, tags, diagnostic
):
    module = json.loads(pack_file("scene_encounters.json").read_text())[key]
    provider = importlib.import_module(module)
    registration = provider.register()
    binding = replace(getattr(registration, role), ids=ids, tags=tags)
    monkeypatch.setattr(provider, "register", lambda: replace(registration, **{role: binding}))
    expected = f"registration {key!r} from module {module!r}.{role}: {diagnostic}"
    with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
        await production_preflight("agent")
    assert refusal.value.code == 1
    assert expected in caplog.text
    assert "preflight complete" not in caplog.text
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    assert importlib.import_module("content_check").main() == 1
    assert expected in capsys.readouterr().out


def write_provider(directory: Path, module: str, key: str, *, owns: str = "lambda state: True") -> None:
    (directory / f"{module}.py").write_text(
        "from scene_encounter_registry import SceneEncounter\n"
        "async def start(session, state, *, mutations, queries, conn):\n"
        "    await mutations.set_player_flag(session.primary_player_id, 'concealed', True, conn=conn)\n"
        "def register():\n"
        f"    return SceneEncounter({key!r}, owns={owns}, content_ids={{}}, start=start)\n"
    )


@pytest.mark.parametrize("family,location", [("architect", WORKS), ("still", "ashmark_still"), ("choir", HOME)])
async def test_entry_prefers_before_family_then_scene_then_after_family(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    family: str,
    location: str,
) -> None:
    module = f"overlapping_{family}_scene"
    write_provider(tmp_path, module, "overlap", owns=f"lambda state: state.location_id == {location!r}")
    monkeypatch.syspath_prepend(str(tmp_path))
    harness = ChoirFight() if family == "choir" else GnasherHarness()
    try:
        if isinstance(harness, ChoirFight):
            await harness.setup()
        else:
            await harness.prepare((20,), companion=None, location=location)
        scenes.install(scenes.admit_scene_encounters({"overlap": module}))
        offered = await harness.command("enter_location", {"location_id": location})
        entry = await harness.command("enter_mode", {"mode": "combat", "encounter_id": offered[family]["encounter_id"]})
        state = await harness.reload()
        player = await db_queries.get_player(harness.players[0])
        assert player is not None
        flags = player.get("flags", {})
        checkpoint = state.round_checkpoints[-1]
        assert checkpoint["combat"]["family_records"] == state.family_records
        captured = checkpoint["players"][harness.players[0]]["data"].get("flags", {})
        if family == "architect":
            assert json.loads(flags[architect_scene.key(location)])["combat_id"] == state.combat_id
            assert entry["architect"]
            assert "concealed" not in flags and "concealed" not in captured
        elif family == "still":
            assert entry.get("still")
            assert "still" in state.family_records
            assert "concealed" not in flags and "concealed" not in captured
        else:
            assert "concealed" in flags and captured["concealed"] is True
            assert choir_scene.key(location) not in flags
            assert entry.get("choir") is None
    finally:
        await load_scene_encounters()
        await harness.close()


@pytest.mark.parametrize("defect", ["unknown", "wrong_key", "missing_owns"])
async def test_seeded_startup_refuses_invalid_scene_registration(
    reset_db_pool: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    defect: str,
) -> None:
    module = f"scene_{defect}_provider"
    if defect == "wrong_key":
        write_provider(tmp_path, module, "other_key")
    elif defect == "missing_owns":
        write_provider(tmp_path, module, "invalid_scene", owns="None")
    monkeypatch.syspath_prepend(str(tmp_path))
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval("SELECT data FROM scene_encounters WHERE id = 'scene_encounters'")
        try:
            await connection.execute(
                "UPDATE scene_encounters SET data = $1 WHERE id = 'scene_encounters'",
                json.dumps({"invalid_scene": module}),
            )
            with caplog.at_level(logging.INFO, logger="divineruin.preflight"), pytest.raises(SystemExit) as refusal:
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert "'invalid_scene'" in caplog.text and repr(module) in caplog.text
            assert "preflight complete" not in caplog.text
        finally:
            await connection.execute("UPDATE scene_encounters SET data = $1 WHERE id = 'scene_encounters'", original)
            await load_scene_encounters()
    finally:
        await connection.close()


async def test_dispatch_refuses_two_owners_of_the_entered_fight(
    reset_db_pool: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fight = GnasherHarness()
    monkeypatch.syspath_prepend(str(tmp_path))
    manifest = {"first_scene": "first_scene_provider", "second_scene": "second_scene_provider"}
    for key, module in manifest.items():
        write_provider(tmp_path, module, key)
    try:
        await fight.prepare((20,), companion=None, location=WORKS)
        offered = await fight.command("enter_location", {"location_id": WORKS})
        scenes.install(scenes.admit_scene_encounters(manifest))
        refusal = await fight.command(
            "enter_mode", {"mode": "combat", "encounter_id": offered["architect"]["encounter_id"]}, error=True
        )
        assert "first_scene, second_scene" in refusal
    finally:
        await load_scene_encounters()
        await fight.close()


async def test_phase_settlement_surfaces_scene_cue_when_held_actions_drain(
    scout, rolls, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "held_scene_provider.py").write_text(
        "from scene_encounter_registry import SceneEncounter\n"
        "async def residue(session, state, **dependencies):\n"
        "    return None if state.held_actions else 'The last echo fades.'\n"
        "def register():\n"
        "    return SceneEncounter('held_scene', lambda state: True, {}, residue=residue)\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        await scout.start_scout()
        scenes.install(scenes.admit_scene_encounters({"held_scene": "held_scene_provider"}))
        state = await scout.position_by_scout()
        foe = state.get_participant("hollowed_scout_1")
        assert foe is not None
        foe.hp_current = 2
        await scout.persist()
        await scout.declare_scout(scout.attack_action(), scout.attack_action(scout_attacks=True))
        with rolls({20: 19, 8: 5, 10: 5}):
            continuing = await scout.command("resolve_phase", {})
        assert "scene_residue" not in continuing
        assert (await scout.reload()).held_actions
        terminal = await scout.command("resolve_phase", {})
        assert terminal["outcome"] == "victory"
        assert terminal["scene_residue"] == {"held_scene": "The last echo fades."}
    finally:
        await load_scene_encounters()


async def test_worker_eligibility_requires_scene_registration(reset_db_pool: str, caplog) -> None:
    from uuid import uuid4

    from acceptance.first_episode_harness import prepare_persisted_player
    from acceptance.first_episode_whisper_harness import Worker, cleanup, observe

    import db_mutations

    player_id = f"disabled-scene-{uuid4()}"
    connection = await asyncpg.connect(reset_db_pool)
    try:
        original = await connection.fetchval("SELECT data FROM scene_encounters WHERE id = 'scene_encounters'")
        try:
            await prepare_persisted_player(player_id, beat=0)
            await db_mutations.set_player_flag(player_id, "first_episode", "complete")
            await connection.execute(
                "UPDATE scene_encounters SET data = $1 WHERE id = 'scene_encounters'",
                json.dumps({"lost_scout": "lost_scout_registration"}),
            )
            await Worker().poll(caplog)
            await observe(player_id, [], pending=[], receipt=False, last=0)
        finally:
            await connection.execute("UPDATE scene_encounters SET data = $1 WHERE id = 'scene_encounters'", original)
            await load_scene_encounters()
            await cleanup(player_id)
    finally:
        await connection.close()


async def test_worker_retries_unconsumed_scene_whisper(reset_db_pool: str, caplog, monkeypatch) -> None:
    from uuid import uuid4

    from acceptance.first_episode_harness import prepare_persisted_player
    from acceptance.first_episode_whisper_harness import Worker, cleanup, observe

    import db_mutations

    player_id = f"retry-scene-{uuid4()}"

    async def fail_generation(player_id: str, deity_id: str) -> str:
        raise RuntimeError("owned generation failure")

    try:
        await prepare_persisted_player(player_id, beat=0)
        await db_mutations.set_player_flag(player_id, "first_episode", "complete")
        worker = Worker()
        with monkeypatch.context() as patch:
            patch.setattr(worker, "generate", fail_generation)
            await worker.poll(caplog, expected_errors=(f"Failed to generate god whisper for {player_id}",))
        await observe(player_id, [], pending=[], receipt=False, last=0)
        await worker.poll(caplog)
        (whisper,) = await db_activity_queries.get_pending_god_whispers(player_id)
        await observe(player_id, [whisper["id"]], pending=[whisper["id"]], receipt=True, last=0)
    finally:
        await cleanup(player_id)


async def test_scout_routes_roles_by_requested_room_and_movement_source(scout, monkeypatch, rolls):
    from acceptance.lost_scout_harness import ENTRANCE, INNER, TOKEN

    registration = scenes.installed()["lost_scout"]
    assert registration.discovery and registration.scene_facts and registration.departure

    def probe(binding, owned):
        async def observed(session, *args, **kwargs):
            assert owned(session, *args)
            return await binding.callback(session, *args, **kwargs)

        return replace(binding, callback=observed)

    monkeypatch.setattr(
        scenes,
        "_installed",
        {
            **scenes.installed(),
            "lost_scout": replace(
                registration,
                discovery=probe(registration.discovery, lambda session, *_: session.location_id == ENTRANCE),
                scene_facts=probe(registration.scene_facts, lambda _, room: room == INNER),
                departure=probe(
                    registration.departure, lambda session, source, dest, *_: source == INNER and dest != INNER
                ),
            ),
        },
    )
    assert (await scout.search())["element_id"] == TOKEN
    assert (await scout.enter(INNER))["scene_encounters"]["lost_scout"]["entry"]
    await scout.pool.execute(
        "UPDATE locations SET data = jsonb_set(data, '{exits,loop}', $2::jsonb) WHERE id = $1",
        INNER,
        json.dumps({"destination": INNER}),
    )
    assert (await scout.enter(INNER))["moved"]
    assert "lost_scout" not in await scout.flags()
    with rolls({20: 20}):
        assert TOKEN not in json.dumps(await scout.search("something else"))
    assert "lost_scout" not in (await scout.enter(ENTRANCE))["scene_encounters"]
    assert json.loads((await scout.flags())["lost_scout"])["outcome"] == "withdrew"
