import sys
import traceback
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import seed_content  # type: ignore[import-not-found]  # noqa: E402
import seed_policy  # type: ignore[import-not-found]  # noqa: E402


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


def test_row_without_primary_key_is_refused_by_name():
    snapshot = {"items.json": [{"id": "rope"}, {"name": "Nameless"}]}
    with pytest.raises(seed_policy.InvalidContent, match=r"items.json row 1 has no 'id'"):
        seed_policy.catalog_rows(snapshot, "items.json", "items")
