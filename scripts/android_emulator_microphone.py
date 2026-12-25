"""Inject PCM through the SDK controller of one owned, running emulator."""

import array
import json
import shutil
import subprocess
import wave
from pathlib import Path
from typing import TypedDict

from android_emulator_process import capture, require_identity


class EmulatorMicrophone(TypedDict):
    avd: str
    serial: str
    pid: int
    birth: str
    port: int


def require_microphone_listener(pid: int, port: int) -> None:
    output = capture(
        "lsof",
        "-nP",
        "-a",
        "-p",
        str(pid),
        f"-iTCP:{port}",
        "-sTCP:LISTEN",
        "-Fn",
        empty_exit=True,
    )
    if [line[1:] for line in output.splitlines() if line.startswith("n")] != [f"127.0.0.1:{port}"]:
        raise RuntimeError(f"emulator PID {pid} does not own the loopback microphone listener on {port}")


def microphone_token(target: EmulatorMicrophone) -> str:
    pid = target["pid"]
    grpc_port = target["port"]
    console_port = int(target["serial"].removeprefix("emulator-"))
    require_identity(pid, target["birth"], target["avd"], console_port)
    require_microphone_listener(pid, grpc_port)
    discovery = Path.home() / f"Library/Caches/TemporaryItems/avd/running/pid_{pid}.ini"
    fields = dict(line.split("=", 1) for line in discovery.read_text().splitlines() if "=" in line)
    if (fields.get("grpc.port"), fields.get("avd.name"), fields.get("port.serial")) != (
        str(grpc_port),
        target["avd"],
        str(console_port),
    ):
        raise RuntimeError(f"microphone discovery does not match owned emulator PID {pid}")
    if not (token := fields.get("grpc.token")):
        raise RuntimeError(f"missing microphone token for emulator PID {pid}")
    return token


def inject_audio(
    target: EmulatorMicrophone,
    sdk: Path,
    waveform: Path,
    gain: float,
    run_id: str,
    artifacts: Path,
) -> None:
    import grpc
    from google.protobuf import (
        descriptor_pb2,
        descriptor_pool,
        empty_pb2,
        message_factory,
    )

    if not (protoc := shutil.which("protoc")):
        raise RuntimeError("Android microphone injection requires protoc")
    proto = sdk / "emulator/lib"
    result = subprocess.run(
        [
            protoc,
            f"-I{proto}",
            "--include_imports",
            "--descriptor_set_out=/dev/stdout",
            "emulator_controller.proto",
        ],
        capture_output=True,
        check=True,
        timeout=10,
    )
    pool = descriptor_pool.DescriptorPool()
    pool.AddSerializedFile(empty_pb2.DESCRIPTOR.serialized_pb)
    for descriptor in descriptor_pb2.FileDescriptorSet.FromString(result.stdout).file:
        if descriptor.name != empty_pb2.DESCRIPTOR.name:
            pool.Add(descriptor)
    controller = pool.FindServiceByName("android.emulation.control.EmulatorController")
    method = controller.FindMethodByName("injectAudio")
    packet = message_factory.GetMessageClass(method.input_type)

    def frames():
        with wave.open(str(waveform), "rb") as wav:
            while pcm := wav.readframes(960):
                samples = array.array("h", pcm)
                scaled = array.array("h", (int(value * gain) for value in samples))
                frame = packet(audio=scaled.tobytes())
                frame.format.samplingRate = wav.getframerate()
                frame.format.format = 1  # AUD_FMT_S16
                yield frame.SerializeToString()

    token = microphone_token(target)
    receipt = artifacts / "stimulus-injection.json"
    try:
        with grpc.insecure_channel(f"127.0.0.1:{target['port']}") as channel:
            stream = channel.stream_unary(f"/{controller.full_name}/{method.name}")
            stream(frames(), metadata=[("authorization", f"Bearer {token}")], timeout=20)
    except grpc.RpcError as error:
        receipt.write_text(json.dumps({**target, "run_id": run_id, "status": error.code().name}) + "\n")
        raise RuntimeError(f"emulator microphone stream failed: {error.code().name}") from None
    receipt.write_text(json.dumps({**target, "run_id": run_id, "status": "OK"}) + "\n")
