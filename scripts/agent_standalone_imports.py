"""Import every top-level agent module in a fresh Python interpreter."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "apps/agent"
IMPORT_TIMEOUT = 120
IMPORT_MODULE = """
import importlib
import sys

def refuse_network(event, args):
    if event in {
        "socket.connect", "socket.getaddrinfo", "socket.gethostbyaddr",
        "socket.gethostbyname", "socket.getnameinfo", "socket.sendmsg", "socket.sendto",
    }:
        raise RuntimeError(f"import attempted network operation {event}")

sys.addaudithook(refuse_network)
sys.path.insert(0, sys.argv[1])
importlib.import_module(sys.argv[2])
"""


def check_import(module: str, env: dict[str, str]) -> str | None:
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", IMPORT_MODULE, str(AGENT), module],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=IMPORT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"{module}: import timed out after {IMPORT_TIMEOUT}s"
    if result.returncode == 0:
        return None
    last_line = result.stdout.rstrip().splitlines()
    diagnostic = last_line[-1] if last_line else f"interpreter exited with status {result.returncode}"
    return f"{module}: {diagnostic}"


def main() -> int:
    start = monotonic()
    modules = sorted(path.stem for path in AGENT.glob("*.py") if path.is_file())
    if not modules:
        raise SystemExit(f"no top-level Python modules in {AGENT}")
    workers = min(10, os.cpu_count() or 1)
    env = {**os.environ, "ALLOW_PAID_TESTS": "", "REQUIRE_REAL_LLM": ""}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        failures = [error for error in pool.map(lambda module: check_import(module, env), modules) if error]
    for error in failures:
        print(error, file=sys.stderr)
    print(
        f"{len(modules) - len(failures)} imported, {len(failures)} failed "
        f"({workers} workers, {monotonic() - start:.2f}s)"
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
