"""Database target and remote admission for operator scripts."""

import os
from urllib.parse import urlsplit

_MISPARSED_URL = "DATABASE_URL does not parse; percent-encode reserved characters in the password"


def database_target(database_url: str) -> str:
    # A reserved character left unencoded in the password misparses the URL, and the refusal must
    # not print it: the parse's ValueError quotes what it misread (`from None` drops that from the
    # traceback), and an unencoded '/' can parse cleanly with the user read as the host, the digits
    # before the '/' as the port, and the rest of the password stranded, '@' and all, after the netloc
    # (in the path, or the query or fragment when it also holds a '?' or '#').
    try:
        parsed = urlsplit(database_url)
        port = parsed.port
    except ValueError:
        raise RuntimeError(_MISPARSED_URL) from None
    if "@" in parsed.path + parsed.query + parsed.fragment:
        raise RuntimeError(_MISPARSED_URL)
    database = parsed.path.lstrip("/")
    if not parsed.hostname or port is None or not database:
        raise RuntimeError("DATABASE_URL must include an explicit host, port, and database")
    return f"host={parsed.hostname} port={port} database={database}"


def database_mode() -> str:
    mode = os.environ.get("SEED_PRODUCTION", "")
    if mode not in ("", "1", "0"):
        raise ValueError("Use SEED_PRODUCTION=1 for production or SEED_PRODUCTION=0 for fixtures. Empty is local only.")
    return mode


def admitted_database(mode: str, *, action: str) -> tuple[str, str]:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError(f"DATABASE_URL must be set to {action}")
    target = database_target(database_url)
    host = urlsplit(database_url).hostname
    if not mode and host not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError(
            f"Refusing to {action.split()[0]} remote host {host} without SEED_PRODUCTION=1 (production) or SEED_PRODUCTION=0 (fixtures)"
        )
    return database_url, target
