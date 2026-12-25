"""Host process and socket inspection shared by the manual and owned emulators."""

import os
import re
import subprocess
from pathlib import Path

ENV = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
AVD = re.compile(r"(?:^|\s)(?:-avd\s+|@)([\w.-]+)(?=\s|$)")
PORT = re.compile(r"(?:^|\s)-port\s+(\d+)(?=\s|$)")


def capture(*argv: str, empty_exit: bool = False) -> str:
    result = subprocess.run(argv, check=False, capture_output=True, text=True, env=ENV)
    if result.returncode and not (empty_exit and result.returncode == 1 and not result.stderr and not result.stdout):
        raise RuntimeError(f"{argv[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def birth(pid: int) -> str | None:
    value = capture("ps", "-o", "lstart=", "-p", str(pid), empty_exit=True).strip()
    if value:
        return value
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    raise RuntimeError(f"cannot determine birth of live PID {pid}")


def executable_name(value: str) -> bool:
    name = Path(value).name
    return name == "emulator" or name.startswith("qemu-system-")


def emulators(avd: str) -> list[tuple[int, int | None]]:
    candidates = capture("ps", "-ww", "-axo", "uid=,pid=,comm=")
    matches = []
    for line in candidates.splitlines():
        uid, pid, executable = line.split(maxsplit=2)
        if int(uid) != os.getuid() or not executable_name(executable):
            continue
        command = capture("ps", "-ww", "-o", "command=", "-p", pid, empty_exit=True)
        if AVD.findall(command) != [avd]:
            continue
        ports = PORT.findall(command)
        matches.append((int(pid), int(ports[0]) if len(ports) == 1 else None))
    return matches


def require_identity(pid: int, started: str, avd: str, port: int) -> None:
    if birth(pid) != started:
        raise RuntimeError(f"recorded emulator PID {pid} exited")
    if emulators(avd) != [(pid, port)]:
        raise RuntimeError(f"emulator PID {pid} does not match {avd} and port {port}")


def listeners(pid: int | None = None) -> set[int]:
    scope = ["-a", "-p", str(pid)] if pid is not None else []
    output = capture("lsof", "-nP", *scope, "-iTCP", "-sTCP:LISTEN", "-Fn", empty_exit=True)
    return {int(match[1]) for line in output.splitlines() if (match := re.fullmatch(r"n[^ ]+:(\d+)", line))}


def manual_port(avd: str) -> int | None:
    candidates = emulators(avd)
    if len(candidates) != 1:
        return None
    pid, explicit = candidates[0]
    started = birth(pid)
    ports = listeners(pid)
    pairs = [
        port
        for port in ports
        if 5554 <= port <= 5682 and port % 2 == 0 and port + 1 in ports and (explicit is None or explicit == port)
    ]
    if len(pairs) == 1 and started and birth(pid) == started and emulators(avd) == candidates:
        return pairs[0]
    return None
