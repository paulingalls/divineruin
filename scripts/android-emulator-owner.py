"""Serialize emulator ownership across native runs and checkout teardown."""

import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from android_emulator_microphone import require_microphone_listener
from android_emulator_process import (
    birth,
    capture,
    emulators,
    listeners,
    manual_port,
    require_identity,
)

REGISTRY = Path.home() / "Library/Application Support/divineruin-native/emulators"
AVDS = Path.home() / ".android/avd"
PREFIX = "divineruin-native-"
IDENTITY = re.compile(r"[0-9a-f]{12}")


def avd_name(checkout: str) -> str:
    if not IDENTITY.fullmatch(checkout):
        raise ValueError(f"invalid checkout ID: {checkout}")
    return PREFIX + checkout


def identity(clone: str, checkout: str, root: str) -> dict:
    if not IDENTITY.fullmatch(clone) or not Path(root).is_absolute() or str(Path(root).resolve()) != root:
        raise ValueError("invalid clone ID or physical checkout path")
    return {
        "clone": clone,
        "checkout": checkout,
        "root": root,
        "avd": avd_name(checkout),
    }


def store(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=REGISTRY, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    expected = identity(record["clone"], record["checkout"], record["root"])
    if record["avd"] != expected["avd"] or path.name != f"{expected['avd']}.json":
        raise ValueError(f"{path}: invalid AVD identity")
    active = record.get("active")
    if active is not None:
        port = active["port"]
        if type(port) is not int or not 5554 <= port <= 5682 or port % 2 or active["serial"] != f"emulator-{port}":
            raise ValueError(f"{path}: invalid emulator port or serial")
        for process in (active["owner"], active["emulator"]):
            if (
                type(process["pid"]) is not int
                or process["pid"] < 1
                or not isinstance(process["birth"], str)
                or not process["birth"]
            ):
                raise ValueError(f"{path}: invalid process identity")
    return record


@contextmanager
def lock(name: str, holder: str) -> Iterator[None]:
    REGISTRY.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = REGISTRY / f"{name}.lock"
    with path.open("a+") as file:
        deadline = time.monotonic() + 30
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    file.seek(0)
                    raise RuntimeError(f"{name} busy; lock holder: {file.read().strip()}") from None
                time.sleep(0.25)
        file.seek(0)
        file.truncate()
        file.write(holder)
        file.flush()
        yield


def same_process(process: dict) -> bool:
    return birth(process["pid"]) == process["birth"]


def validate_avd(name: str) -> None:
    directory = AVDS / f"{name}.avd"
    descriptor = AVDS / f"{name}.ini"
    if AVDS.resolve() != AVDS or directory.is_symlink() or descriptor.is_symlink():
        raise RuntimeError(f"unsafe AVD path for {name}")
    if descriptor.exists():
        paths = re.findall(r"^path=(.*)$", descriptor.read_text(), re.MULTILINE)
        if paths != [str(directory)]:
            raise RuntimeError(f"{descriptor}: expected AVD path {directory}")
    elif directory.exists():
        raise RuntimeError(f"{directory}: AVD descriptor is missing")


def verify(record: dict, *, require_listeners: bool) -> bool:
    active = record["active"]
    target = active["emulator"]
    require_identity(target["pid"], target["birth"], record["avd"], active["port"])
    return not require_listeners or {active["port"], active["port"] + 1} <= listeners(target["pid"])


def refuse_occupants(avd: str) -> None:
    occupants = emulators(avd)
    if occupants:
        raise RuntimeError(f"{avd} has an unrecorded emulator PID {occupants[0][0]}")


def reap(
    path: Path,
    record: dict,
    owner: dict | None = None,
    launcher: subprocess.Popen | None = None,
) -> None:
    active = record.get("active")
    if active:
        if active["owner"] != owner and same_process(active["owner"]):
            raise RuntimeError(f"{path}: recorded owner PID {active['owner']['pid']} is alive")
        target = active["emulator"]
        for sig, timeout in ((signal.SIGTERM, 8), (signal.SIGKILL, 3)):
            if launcher:
                launcher.poll()
            if not same_process(target):
                break
            verify(record, require_listeners=False)
            try:
                os.kill(target["pid"], sig)
            except ProcessLookupError:
                break
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and same_process(target):
                if launcher and launcher.poll() is not None:
                    break
                time.sleep(0.1)
        if same_process(target):
            raise RuntimeError(f"{path}: PID {target['pid']} did not stop; keeping its AVD and record")
        refuse_occupants(record["avd"])
        del record["active"]
        store(path, record)
    else:
        refuse_occupants(record["avd"])


def port_for(adb: str) -> int:
    output = capture(adb, "devices")
    serials = {int(value) for value in re.findall(r"^emulator-(\d+)\s", output, re.MULTILINE)}
    occupied = listeners()
    for port in range(5554, 5683, 2):
        if port not in serials and not {port, port + 1} & occupied:
            return port
    raise RuntimeError("no free Android emulator console and adb port pair")


def report(**result: object) -> None:
    print(json.dumps(result), flush=True)


def launch(
    path: Path,
    record: dict,
    owner: dict,
    adb: str,
    emulator: str,
    log: str,
    *,
    microphone: bool,
) -> subprocess.Popen:
    with (
        lock("ports", f"PID {owner['pid']} {owner['birth']} {record['root']}"),
        open(log, "ab") as output,
    ):
        port = port_for(adb)
        command = [
            emulator,
            "-avd",
            record["avd"],
            "-port",
            str(port),
            "-no-window",
            "-gpu",
            "host",
            "-no-snapshot",
        ]
        grpc_port = None
        if microphone:
            with socket.socket() as binding:
                binding.bind(("127.0.0.1", 0))
                grpc_port = binding.getsockname()[1]
            command.extend(["-grpc", str(grpc_port), "-grpc-use-token"])
        # The launcher cannot exec until the durable record contains its birth identity.
        launcher = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import os,sys; sys.stdin.buffer.read(1) == b'y' and os.execv(sys.argv[1],sys.argv[1:])",
                *command,
            ],
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=output,
        )
        try:
            started = birth(launcher.pid)
            if not started:
                raise RuntimeError("emulator launcher exited before ownership was recorded")
            record["active"] = {
                "owner": owner,
                "emulator": {"pid": launcher.pid, "birth": started},
                "port": port,
                "serial": f"emulator-{port}",
                "grpc_port": grpc_port,
            }
            store(path, record)
            launcher.stdin.write(b"y")
            launcher.stdin.close()
        except BaseException:
            launcher.stdin.close()
            launcher.wait(timeout=10)
            raise
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if launcher.poll() is not None:
                    raise RuntimeError(f"emulator exited with {launcher.returncode}; see {log}")
                candidates = emulators(record["avd"])
                if (
                    candidates
                    and verify(record, require_listeners=True)
                    and (grpc_port is None or grpc_port in listeners(launcher.pid))
                ):
                    if grpc_port is not None:
                        require_microphone_listener(launcher.pid, grpc_port)
                    return launcher
                if os.getppid() != owner["pid"]:
                    raise RuntimeError("owning run exited during emulator startup")
                time.sleep(0.25)
            raise RuntimeError(f"emulator PID {launcher.pid} never bound its ports; see {log}")
        except BaseException:
            reap(path, record, owner, launcher)
            raise


def session(clone: str, checkout: str, root: str, adb: str, emulator: str, log: str) -> None:
    record = identity(clone, checkout, root)
    if not Path(root).is_dir():
        raise RuntimeError(f"physical checkout does not exist: {root}")
    pid = os.getppid()
    started = birth(pid)
    if started is None:
        raise RuntimeError(f"emulator run PID {pid} exited before acquiring its lock")
    owner = {"pid": pid, "birth": started}
    path = REGISTRY / f"{record['avd']}.json"
    with lock(record["avd"], f"PID {pid} {owner['birth']} {root}"):
        validate_avd(record["avd"])
        previous = read(path)
        if previous:
            if any(previous[key] != value for key, value in record.items()):
                raise RuntimeError(f"{path}: recorded identity belongs to another checkout")
            reap(path, previous)
        else:
            refuse_occupants(record["avd"])
            if (AVDS / f"{record['avd']}.ini").exists():
                raise RuntimeError(f"{record['avd']} exists without a checkout record")
            store(path, record)
        report(avd=record["avd"])
        launcher = None
        try:
            for line in sys.stdin:
                match line.strip():
                    case ("boot" | "boot-microphone") as request if launcher is None:
                        validate_avd(record["avd"])
                        refuse_occupants(record["avd"])
                        launcher = launch(
                            path,
                            record,
                            owner,
                            adb,
                            emulator,
                            log,
                            microphone=request == "boot-microphone",
                        )
                        active = record["active"]
                        binding = None
                        if active["grpc_port"] is not None:
                            binding = {
                                **active["emulator"],
                                "avd": record["avd"],
                                "serial": active["serial"],
                                "port": active["grpc_port"],
                            }
                        report(
                            port=active["port"],
                            serial=active["serial"],
                            microphone=binding,
                        )
                    case "verify" if launcher is not None:
                        if not verify(record, require_listeners=True):
                            raise RuntimeError("recorded emulator no longer owns both ports")
                        report(ok=True)
                    case "close":
                        break
                    case _:
                        raise RuntimeError("invalid emulator ownership request")
        finally:
            reap(path, record, owner, launcher)
        report(closed=True)


def retire(
    path: Path,
    record: dict,
    manager: str,
    *,
    delete: bool,
    allowed: Callable[[dict], bool],
) -> None:
    with lock(record["avd"], f"teardown PID {os.getpid()} {record['root']}"):
        current = read(path)
        if current is None:
            return
        for key in ("clone", "checkout", "root", "avd"):
            if current[key] != record[key]:
                raise RuntimeError(f"{path}: ownership changed while waiting for the lock")
        if not allowed(current):
            return
        name = current["avd"]
        validate_avd(name)
        try:
            reap(path, current)
        except (OSError, RuntimeError) as error:
            raise RuntimeError(f"{path}: keeping AVD {name}: {error}") from error
        if delete:
            descriptor = AVDS / f"{name}.ini"
            if descriptor.exists():
                capture(manager, "delete", "avd", "-n", name)
            if descriptor.exists() or (AVDS / f"{name}.avd").exists():
                raise RuntimeError(f"{path}: AVD {name} was not deleted")
            path.unlink()
            print(f"removed checkout-owned AVD {name}")


def main() -> None:
    action, *args = sys.argv[1:]
    if action == "manual":
        report(port=manual_port(args[0]))
    elif action == "run":
        session(*args)
    elif action == "teardown":
        clone, checkout, root, manager, delete = args
        expected = identity(clone, checkout, root)
        path = REGISTRY / f"{expected['avd']}.json"
        retire(path, expected, manager, delete=delete == "delete", allowed=lambda _: True)
    elif action == "sweep":
        clone, manager, git_root, *live = args

        def stale(record: dict) -> bool:
            # Recheck physical presence and current registrations under the AVD lock.
            registered = capture("git", "-C", git_root, "worktree", "list", "--porcelain", "-z")
            roots = {os.path.realpath(field[9:]) for field in registered.split("\0") if field.startswith("worktree ")}
            return (
                record["clone"] == clone
                and record["checkout"] not in live
                and record["root"] not in roots
                and not Path(record["root"]).exists()
            )

        failures = []
        for path in sorted(REGISTRY.glob(f"{PREFIX}*.json")):
            try:
                record = read(path)
                if record and stale(record):
                    retire(path, record, manager, delete=True, allowed=stale)
            except (OSError, ValueError, KeyError, RuntimeError) as error:
                failures.append(f"{path}: {error}")
        if failures:
            raise RuntimeError("\n".join(failures))
    else:
        raise ValueError(f"unknown ownership operation: {action}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        sys.exit(str(error))
