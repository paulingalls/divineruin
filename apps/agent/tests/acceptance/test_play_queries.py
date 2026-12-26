# proof-family: sessions
import asyncio
import csv
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import asyncpg
import pytest
from acceptance._postgres_fixtures import migrated_database
from acceptance._seed_snapshot import seed_content
from acceptance.seeds import player_seed_data, seed_player

import play_events
import play_fights
import session_ledger
from db_mutations import create_player
from db_mutations_progress import update_player_xp
from session_lifetime import SessionLifetime
from session_versions import SessionVersions

ROOT = Path(__file__).resolve().parents[4]
MILESTONE = Path("docs/milestones/17_live_world.md")
CHOICES = ("session", "encounters", "stalls", "leveling", "gold", "latency", "endings", "tools", "locations")
EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
Timeline = list[tuple[str, str, str, dict[str, str | None]]]
History = tuple[str, Timeline]


def query(*args: str, dsn: str | None = None, root: Path = ROOT, mode: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "SEED_PRODUCTION": mode}
    env.pop("DATABASE_URL", None)
    if dsn is not None:
        env["DATABASE_URL"] = dsn
    return subprocess.run(
        [sys.executable, "scripts/play_query.py", *args], cwd=root, env=env, capture_output=True, text=True, timeout=15
    )


def table(result: subprocess.CompletedProcess[str]) -> list[tuple[str, ...]]:
    assert result.returncode == 0, result.stderr
    return [tuple(row) for row in csv.reader(result.stdout.splitlines(), delimiter="\t")]


def test_lists_every_operator_question_without_database() -> None:
    milestone = (ROOT / MILESTONE).read_text()
    section = milestone.split("### Operator questions\n", 1)[1].split("\n### ", 1)[0]
    documented = [
        tuple(cell.strip() for cell in row.strip("|").split("|"))
        for row in section.splitlines()
        if row.startswith("| ") and not row.startswith(("| Name ", "| ---"))
    ]
    listing = table(query())
    assert listing == [("Name", "Parameter", "Question", "SQL"), *documented]
    assert len({row[2] for row in documented}) == 10
    assert tuple(row[0] for row in documented) == (*CHOICES, "cost")
    assert documented[-1][3] == "Unanswered until the cost sprint"
    sql = {path.relative_to(ROOT).as_posix() for path in (ROOT / "scripts/play_queries").glob("*.sql")}
    assert len(sql) == 9
    assert {row[3] for row in documented[:-1]} == sql


@pytest.mark.parametrize(
    "args,message",
    [
        (("missing",), "Unknown query 'missing'"),
        (("cost",), "Unanswered until the cost sprint"),
        (("session",), "Usage: play:query session <session_id>"),
        (("gold", "extra"), "Usage: play:query gold"),
    ],
)
def test_invalid_query_names_and_arguments_fail_before_connecting(args: tuple[str, ...], message: str) -> None:
    result = query(*args, dsn="unusable")
    assert result.returncode != 0
    assert message in result.stderr
    assert f"Available queries: {', '.join(CHOICES)}" in result.stderr


@pytest.mark.parametrize(
    "mode,message",
    [("", "Refusing to query remote host localhost.example"), ("true", "Use SEED_PRODUCTION=1")],
)
def test_remote_query_refuses_before_connecting(mode: str, message: str) -> None:
    result = query(
        "gold", dsn="postgresql://query-fixture-user:query-fixture-secret@localhost.example:6543/history", mode=mode
    )
    assert result.returncode != 0
    assert message in result.stderr
    assert "query-fixture-user" not in result.stderr
    assert "query-fixture-secret" not in result.stderr


async def record_movements(pool: asyncpg.Pool) -> None:
    # A second session can leave a player in place without writing any location event.
    visits: tuple[tuple[str, tuple[str, ...], session_ledger.EndReason], ...] = (
        ("host", ("b", "a"), "idle"),
        ("guest", (), "idle"),
        ("mover", ("b",), "idle"),
        ("startup", (), "startup_failed"),
        ("quiet", (), "idle"),
    )
    for player, second, reason in visits:
        for visit, moves in enumerate((("b", "a") if player not in ("quiet", "startup") else (), second)):
            sid = f"{player}-{visit}"
            await session_ledger.register(pool, sid, player, SessionVersions())
            async with pool.acquire() as conn, play_events.bind(SessionLifetime(pool, sid)):
                old = None if visit == 0 else "a"
                for location in moves:
                    await play_events.location(cast(asyncpg.Connection, conn), player, old, location)
                    old = location
                await play_events.quest(cast(asyncpg.Connection, conn), player, "errand", None, "started")
            if sid == "mover-1":
                # A rejoin opens a second interval after the move, in the same session.
                for joining in (False, True):
                    await session_ledger.record_membership(pool, sid, player, joining=joining)
            await session_ledger.close(pool, sid, reason if visit else "idle")


async def record_fights(conn: asyncpg.Connection, sid: str) -> None:
    ledger = play_fights.FightSession(sid, "host")
    for combat, source, members, deaths in (
        ("one", {"encounter_id": "ruins"}, [play_fights.FightMember("host", 2, 0, 1, True)], {"host"}),
        (
            "two",
            {"encounter_id": "ruins"},
            [play_fights.FightMember("host", 2, 8, 0, False), play_fights.FightMember("guest", 3, 9, 0, False)],
            set(),
        ),
        (
            "three",
            {"generated_family": "generated_standard"},
            [play_fights.FightMember("guest", 3, 9, 0, False)],
            set(),
        ),
    ):
        async with conn.transaction():
            await play_fights.start(conn, ledger, combat, 1, source)
            await play_fights.end(conn, sid, combat, 2, "defeat" if deaths else "victory", members, deaths)


async def record_progress(conn: asyncpg.Connection, pool: asyncpg.Pool) -> None:
    await create_player(
        "host", None, player_seed_data("skirmisher", "accord_guild_hall"), conn=conn, record_opening=True
    )
    await conn.execute("UPDATE play_events SET created_at=$1 WHERE player_id='host' AND kind='gold'", EPOCH)
    for seconds, before, after, session in (
        (300, 1, 2, "host-0"),
        (450, 2, 2, "host-0"),
        (900, 2, 3, "host-1"),
        (1800, 3, 5, "host-1"),
    ):
        async with play_events.bind(SessionLifetime(pool, session)):
            await update_player_xp("host", seconds * 100, after, conn=conn, award=("combat", 100, before))
        await conn.execute(
            "UPDATE play_events SET created_at=$1 WHERE id=(SELECT max(id) FROM play_events)",
            EPOCH + timedelta(seconds=seconds),
        )
    await update_player_xp("guest", 5000, 2, conn=conn, award=("combat", 5000, 1))


async def record_gold(conn: asyncpg.Connection) -> None:
    await play_events.gold(conn, "host", Decimal("2.25"), "sale", Decimal("32.25"))
    # A sale between two level-ups must not restart the leveling clock.
    await conn.execute(
        "UPDATE play_events SET created_at=$1 WHERE id=(SELECT max(id) FROM play_events)",
        EPOCH + timedelta(seconds=600),
    )
    await play_events.gold(conn, "host", -1, "repair", 31)
    await play_events.gold(
        conn,
        "guest",
        -2,
        "merchant_purchase",
        28,
        purchase={
            "item_id": "rations",
            "sink_category": "supplies",
            "amount_sp": 20,
            "context": {"npc_id": "merchant", "location_id": "a", "quantity": 1},
        },
    )
    # The migration's output is separately exercised by test_play_events.
    await play_events.append(
        conn,
        "guest",
        "historical_sink",
        {
            "sink_type": "merchant_purchase",
            "sink_category": "supplies",
            "item_id": "rations",
            "amount_sp": 7,
            "context": {},
        },
    )


async def record_observations(lifetime: SessionLifetime) -> None:
    writer = lifetime.play_event_writer
    for ms in (1499, 1500, 1501):
        writer.submit("host", "latency", {"outcome": "spoken", "duration_ms": ms, "agent_type": "dm", "stages_ms": {}})
    for outcome in ("interrupted", "unmeasured", "unmeasured"):
        writer.submit("host", "latency", {"outcome": outcome, "agent_type": "dm", "stages_ms": {}})
    for name, outcome in (
        ("move", "refused"),
        ("move", "refused"),
        ("move", "raised"),
        ("move", "ok"),
        ("attack", "raised"),
        ("attack", "raised"),
        ("wait", "ok"),
    ):
        writer.submit("host", "tool", {"name": name, "outcome": outcome, "duration_ms": 5})
    await writer.close()


async def populate(dsn: str) -> Timeline:
    async with asyncpg.create_pool(dsn, min_size=1, max_size=2) as pool:
        async with pool.acquire() as conn:
            await seed_content.seed(conn)
        for player in ("host", "guest", "quiet", "mover", "startup"):
            await seed_player(pool, player_id=player)
        await record_movements(pool)
        await session_ledger.register(pool, "observed", "host", SessionVersions())
        await session_ledger.register(pool, "timeline", "host", SessionVersions())
        await session_ledger.record_membership(pool, "timeline", "guest", joining=True)
        async with pool.acquire() as checkout:
            conn = cast(asyncpg.Connection, checkout)
            await record_fights(conn, "observed")
            await record_progress(conn, pool)
            await record_gold(conn)
            await play_events.location(conn, "fixture_player", None, "a")
            timeline = [
                ("guest", "guest-first", EPOCH),
                ("host", "host-second", EPOCH),
                ("host", "backdated", EPOCH - timedelta(seconds=1)),
            ]
            receipts: Timeline = []
            async with play_events.bind(SessionLifetime(pool, "timeline")):
                for player, quest, instant in timeline:
                    await play_events.quest(conn, player, quest, None, "started")
                    event_id = await conn.fetchval("SELECT max(id) FROM play_events")
                    await conn.execute("UPDATE play_events SET created_at=$1 WHERE id=$2", instant, event_id)
                    receipts.append(
                        (
                            str(event_id),
                            instant.isoformat(),
                            player,
                            {
                                "quest_id": quest,
                                "old_stage": None,
                                "new_stage": "started",
                            },
                        )
                    )
        await record_observations(SessionLifetime(pool, "observed"))
        await session_ledger.register(pool, "lost", "fixture_player", SessionVersions())
        await pool.execute("UPDATE sessions SET started_at=$1, last_alive_at=$1 WHERE session_id='lost'", EPOCH)
        await pool.execute("UPDATE session_members SET joined_at=$1 WHERE session_id='lost'", EPOCH)
        await session_ledger.close(pool, "lost", "lost", stale_before=EPOCH + timedelta(seconds=1))
    return [receipts[2], receipts[0], receipts[1]]


@pytest.fixture(scope="module")
def history(postgres_container: str) -> Iterator[History]:
    with migrated_database(postgres_container) as dsn:
        yield dsn, asyncio.run(populate(dsn))


def test_session_timeline_orders_both_members_and_keeps_empty_lost_session(history: History) -> None:
    dsn, events = history
    header = ("session_id", "end_reason", "event_id", "created_at", "player_id", "kind", "data")
    columns, *rows = table(query("session", "timeline", dsn=dsn))
    assert columns == header
    assert [(*row[:-1], json.loads(row[-1])) for row in rows] == [
        ("timeline", "", event_id, instant, player, "quest", payload) for event_id, instant, player, payload in events
    ]
    assert table(query("session", "lost", dsn=dsn)) == [header, ("lost", "lost", "", "", "", "", "")]
    assert table(query("session", "absent", dsn=dsn)) == [header]


@pytest.mark.parametrize(
    "name,expected",
    [
        (
            "encounters",
            [
                ("source", "encounter", "level", "exposures", "deaths"),
                ("authored", "ruins", "2", "2", "1"),
                ("authored", "ruins", "3", "1", "0"),
                ("generated", "generated_standard", "3", "1", "0"),
            ],
        ),
        ("stalls", [("location", "players"), ("a", "2"), ("accord_guild_hall", "1")]),
        (
            "leveling",
            [
                ("player_id", "intervals", "mean_seconds"),
                ("fixture_player", "0", ""),
                ("guest", "0", ""),
                ("host", "3", "600.00"),
                ("mover", "0", ""),
                ("quiet", "0", ""),
                ("startup", "0", ""),
            ],
        ),
        (
            "gold",
            [
                ("unit", "source", "earned", "spent"),
                ("gold", "merchant_purchase", "0", "2"),
                ("gold", "repair", "0", "1"),
                ("gold", "sale", "2.25", "0"),
                ("silver", "merchant_purchase", "0", "7"),
            ],
        ),
        (
            "latency",
            [
                ("over_budget", "measured", "percent_over_budget", "unmeasured", "interrupted"),
                ("1", "3", "33.33", "2", "1"),
            ],
        ),
        ("endings", [("end_reason", "sessions"), ("idle", "9"), ("lost", "1"), ("startup_failed", "1")]),
        ("tools", [("tool", "refusals", "errors"), ("move", "2", "1"), ("attack", "0", "2")]),
        ("locations", [("location", "entries"), ("a", "5"), ("b", "5")]),
    ],
)
def test_report_values_and_order(history: History, name: str, expected: list[tuple[str, ...]]) -> None:
    dsn, _ = history
    assert table(query(name, dsn=dsn)) == expected


async def test_runner_cannot_write_in_postgresql(history: History, tmp_path: Path) -> None:
    dsn, _ = history
    assert table(query("session", "lost", dsn=dsn))[1][:2] == ("lost", "lost")
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("play_query.py", "operator_database.py"):
        shutil.copy(ROOT / "scripts" / name, scripts)
    shutil.copytree(ROOT / "scripts/play_queries", scripts / "play_queries")
    milestone = tmp_path / MILESTONE
    milestone.parent.mkdir(parents=True)
    shutil.copy(ROOT / MILESTONE, milestone)
    (scripts / "play_queries/session.sql").write_text(
        "UPDATE sessions SET end_reason='error' WHERE session_id=$1 RETURNING session_id"
    )
    result = query("session", "lost", dsn=dsn, root=tmp_path)
    conn = await asyncpg.connect(dsn)
    try:
        reason = await conn.fetchval("SELECT end_reason FROM sessions WHERE session_id='lost'")
    finally:
        await conn.close()
    assert (result.returncode != 0, result.stderr.strip(), reason) == (
        True,
        "cannot execute UPDATE in a read-only transaction",
        "lost",
    )
