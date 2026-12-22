import contextlib
import sys
import traceback
from pathlib import Path

import pytest
from pack_files import pack_file, scratch_pack

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import seed_catalogs  # type: ignore[import-not-found]  # noqa: E402
import seed_content  # type: ignore[import-not-found]  # noqa: E402


async def _connect_must_not_run(_database_url):
    pytest.fail("seed connected before refusing its target")


@pytest.mark.parametrize("database_url", [None, ""])
async def test_main_requires_nonempty_database_url(monkeypatch, database_url):
    if database_url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(seed_content.asyncpg, "connect", _connect_must_not_run)

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        await seed_content.main()


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql:///worktree_world",
        "postgresql://seed-db.example/worktree_world",
        "postgresql://seed-db.example:6543",
    ],
)
async def test_main_requires_explicit_target_components(monkeypatch, database_url):
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setattr(seed_content.asyncpg, "connect", _connect_must_not_run)

    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        await seed_content.main()


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("Xy7/rest", "Xy7"),
        ("Xy7#rest", "Xy7"),
        ("Xy7?rest", "Xy7"),
        ("Xy7[rest", "Xy7"),
        ("12345/rest", "12345"),
        ("12345/re?st", "12345"),
        ("12345/re#st", "12345"),
    ],
)
async def test_unencoded_password_refusal_does_not_echo_it(monkeypatch, capsys, password, fragment):
    monkeypatch.setenv("DATABASE_URL", f"postgresql://seed_operator:{password}@seed-db.example:6543/worktree_world")
    monkeypatch.setattr(seed_content.asyncpg, "connect", _connect_must_not_run)

    with pytest.raises(RuntimeError, match="DATABASE_URL") as refused:
        await seed_content.main()

    reported = "".join(traceback.format_exception(refused.value)) + capsys.readouterr().out
    assert fragment not in reported
    assert "rest" not in reported


async def test_success_names_target_and_closes_connection(monkeypatch, capsys):
    database_url = "postgresql://seed_operator:swordfish@seed-db.example:6543/worktree_world"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("SEED_PRODUCTION", "0")

    class FakeConnection:
        def __init__(self):
            self.closed = False

        def transaction(self):
            return contextlib.nullcontext()

        async def execute(self, *_args):
            return None

        async def close(self):
            self.closed = True

    connection = FakeConnection()

    async def connect(actual_database_url):
        assert actual_database_url == database_url
        return connection

    async def seed(_connection, *, production, snapshot):
        return {"locations": 2, "npcs": 3}

    async def seed_map_progress(_connection, _snapshot=None):
        return None

    async def validate(_connection, _snapshot):
        return []

    async def validate_runtime_catalogs(_connection, _tables, _pk_columns):
        return None

    monkeypatch.setattr(seed_content.asyncpg, "connect", connect)
    monkeypatch.setattr(seed_content, "seed", seed)
    monkeypatch.setattr(seed_content, "seed_map_progress", seed_map_progress)
    monkeypatch.setattr(seed_content, "validate", validate)
    monkeypatch.setattr(seed_catalogs, "validate_runtime_catalogs", validate_runtime_catalogs)

    await seed_content.main()

    done_line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("Done:"))
    assert "host=seed-db.example" in done_line
    assert "port=6543" in done_line
    assert "database=worktree_world" in done_line
    assert connection.closed


@pytest.mark.asyncio
async def test_row_without_primary_key_is_refused_by_name(monkeypatch, tmp_path):
    authored = {name: pack_file(name).read_text() for name in ("encounter_templates.json", "creatures.json")}
    pack = scratch_pack(tmp_path, monkeypatch, copy=False)
    for name, text in authored.items():
        (pack / name).write_text(text)
    (pack / "items.json").write_text('[{"id": "rope"}, {"name": "Nameless"}]')
    monkeypatch.setattr(seed_content, "TABLE_MAP", {"items.json": "items"})

    class Conn:
        async def execute(self, *_args):
            raise AssertionError("no row is written before the file is checked")

    with pytest.raises(seed_content.InvalidContent, match=r"items.json row 1 has no 'id'"):
        await seed_content.seed(Conn())
