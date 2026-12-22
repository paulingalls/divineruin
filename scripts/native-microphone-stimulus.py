"""Play native transport loopback and standalone Choir certification stimuli."""

import argparse
import array
import json
import re
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path

VOICE = "Samantha"
RATE = 180
GAIN = 0.6


def select_speaker(listing):
    matches = re.findall(r"\[(\d+)\][ \t]+([^\n]+, BuiltInSpeakerDevice)[ \t]*$", listing, re.MULTILINE)
    if len(matches) != 1:
        raise RuntimeError("exactly one BuiltInSpeakerDevice output is required")
    return matches[0]


def status_endpoint(control, run_id):
    url = urllib.parse.urlsplit(control["fixture_url"])
    if (
        control.get("run_id") != run_id
        or url.scheme != "http"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.username
        or url.password
        or url.path != "/fixture"
    ):
        raise RuntimeError("control is stale or is not the owned loopback fixture")
    return urllib.parse.urlunsplit(
        (
            url.scheme,
            url.netloc,
            "/status",
            urllib.parse.urlencode({"run_id": run_id}),
            "",
        )
    )


def inspect_waveform(path):
    with wave.open(str(path), "rb") as source:
        rate, channels, width = (
            source.getframerate(),
            source.getnchannels(),
            source.getsampwidth(),
        )
        samples = array.array("h", source.readframes(source.getnframes()))
    if (rate, channels, width) != (48000, 1, 2) or not samples or max(map(abs, samples)) < 500:
        raise RuntimeError("waveform must contain voiced 48kHz mono PCM16")
    duration = len(samples) / rate
    if not 1 <= duration <= 25:
        raise RuntimeError("waveform has invalid duration")
    return {
        "sample_rate": rate,
        "channels": channels,
        "pcm_bits": 16,
        "duration_seconds": duration,
        "peak_pcm": max(map(abs, samples)),
    }


def generate_speech(directory, run_id, speaker, turns=(1, 2)):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/agent/tests"))
    from acceptance.choir_acoustic_source import marker_pcm

    aiff = directory / "local-speech.aiff"
    pcm = directory / "local-speech.wav"
    waveform = directory / "microphone-two-bursts.wav"
    if not pcm.exists():
        voices = subprocess.run(["say", "-v", "?"], check=True, capture_output=True, text=True).stdout
        if not any(line.startswith(VOICE + " ") for line in voices.splitlines()):
            raise RuntimeError(f"required local speech voice {VOICE} unavailable")
        subprocess.run(
            [
                "say",
                "-v",
                VOICE,
                "-r",
                str(RATE),
                "-o",
                str(aiff),
                "Your command reaches me.",
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(aiff),
                "-ar",
                "48000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(pcm),
            ],
            check=True,
        )
    inspect_waveform(pcm)
    with wave.open(str(pcm), "rb") as source:
        speech = source.readframes(source.getnframes())
    with wave.open(str(waveform), "wb") as output:
        output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0" * 48000 + speech + b"\0" * 48000)
        for turn in turns:
            output.writeframes(marker_pcm(run_id, turn) + speech + b"\0" * 48000 * 3)
    metadata = {
        **inspect_waveform(waveform),
        "voice": VOICE,
        "speech_rate": RATE,
        "gain": GAIN,
        "speaker": speaker,
        "speech": "Your command reaches me.",
    }
    (directory / "stimulus-waveform-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    return waveform


def wait_for_microphone(endpoint, run_id, fetch=None, timeout=20):
    def request():
        with urllib.request.urlopen(endpoint, timeout=1) as response:
            return json.load(response)

    fetch = fetch or request
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = fetch()
        if current.get("run_id") != run_id:
            raise RuntimeError("microphone status belongs to another run")
        frames = current.get("microphone_frames")
        if isinstance(frames, int) and not isinstance(frames, bool) and frames >= 5:
            return
        time.sleep(0.05)
    raise TimeoutError("actual native microphone frames never became ready")


def capture_statistics(path: Path, device_uid: str) -> dict[str, str | int]:
    pcm = path.read_bytes()
    stereo_frame = struct.Struct("<hh")
    if not pcm or len(pcm) % stereo_frame.size:
        raise RuntimeError("expected nonempty, frame-aligned stereo PCM16")
    noise_floor = 500
    peak = loud_frames = 0
    for left, right in stereo_frame.iter_unpack(pcm):
        level = max(abs(left), abs(right))
        peak = max(peak, level)
        loud_frames += level > noise_floor
    statistics: dict[str, str | int] = {
        "device_uid": device_uid,
        "sample_rate": 48000,
        "channels": 2,
        "pcm_bits": 16,
        "noise_floor_pcm": noise_floor,
        "peak_pcm": peak,
        "loud_frames": loud_frames,
        "frames": len(pcm) // stereo_frame.size,
    }
    if peak == 0:
        statistics["diagnostic"] = "recorder heard digital silence; macOS refuses the microphone to launchd runs"
    return statistics


def play_and_capture(playback: list[str], artifacts: Path, device_uid: str, duration: float) -> dict[str, str | int]:
    pcm = artifacts / "stimulus-loopback-input.pcm"
    stderr_path = artifacts / "stimulus-loopback-input.stderr.log"
    if pcm.exists():
        raise RuntimeError(f"Native stimulus loopback capture: path already exists: {pcm}")
    recorder_command = [
        "ffmpeg",
        "-nostdin",
        "-n",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "avfoundation",
        "-audio_device_id",
        f"uid:{device_uid}",
        "-i",
        ":",
        # Cover player startup and AudioToolbox drain within the probe window.
        "-t",
        str(duration + 2),
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-flush_packets",
        "1",
        str(pcm),
    ]
    with stderr_path.open("wb") as stderr:
        try:
            deadline = time.monotonic() + 3
            recorder = subprocess.Popen(recorder_command, stderr=stderr)
            try:
                while True:
                    status = recorder.poll()
                    if status is not None:
                        raise RuntimeError(f"recorder exited with status {status} before producing a PCM frame")
                    if pcm.exists() and pcm.stat().st_size >= 4:
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError("recorder produced no PCM frames within 3 seconds")
                    time.sleep(0.02)
                subprocess.run(playback, check=True)
                if recorder.poll() is not None:
                    raise RuntimeError(f"recorder exited with status {recorder.returncode} before playback finished")
                status = recorder.wait(timeout=5)
                if status != 0:
                    raise RuntimeError(f"recorder exited with status {status}")
                return capture_statistics(pcm, device_uid)
            finally:
                if recorder.poll() is None:
                    recorder.terminate()
                    try:
                        recorder.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        recorder.kill()
                        recorder.wait()
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            diagnostic = stderr_path.read_text(errors="replace").strip()
            message = f"Native stimulus loopback capture: {error}"
            if diagnostic:
                message += f"\n{diagnostic}"
            raise RuntimeError(message) from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--sequence", action="store_true")
    parser.add_argument("--loopback-uid")
    args = parser.parse_args()
    if args.loopback_uid and args.sequence:
        parser.error("loopback plays a single native transport marker")
    endpoint = status_endpoint(json.loads(args.control.read_text()), args.run_id)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    listed = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "0",
            "-list_devices",
            "1",
            "-f",
            "audiotoolbox",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    if args.loopback_uid:
        matches = re.findall(
            r"\[(\d+)\][ \t]+(BlackHole 2ch, " + re.escape(args.loopback_uid) + r")[ \t]*$",
            listed.stderr,
            re.MULTILINE,
        )
        if len(matches) != 1:
            raise RuntimeError(f"exactly one AudioToolbox output with UID {args.loopback_uid} is required")
        device, speaker = matches[0]
        waveform = generate_speech(args.artifacts, args.run_id, speaker, (1,))
    else:
        device, speaker = select_speaker(listed.stderr)
        waveform = generate_speech(args.artifacts, args.run_id, speaker)
    wait_for_microphone(endpoint, args.run_id, timeout=180 if args.loopback_uid else 20)
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-re",
        "-i",
        str(waveform),
        "-af",
        f"volume={GAIN}",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        "-f",
        "audiotoolbox",
        "-audio_device_index",
        device,
        "-",
    ]
    capture = None
    if args.sequence:

        def play_wave(path):
            command[command.index("-i") + 1] = str(path)
            player = subprocess.Popen(command)
            (args.artifacts / "stimulus-active.json").write_text(
                json.dumps({"run_id": args.run_id, "pid": player.pid}) + "\n"
            )
            if player.wait() != 0:
                raise RuntimeError("sequenced speaker playback failed")

        def read_status():
            with urllib.request.urlopen(endpoint, timeout=1) as response:
                status = json.load(response)
            if status.get("run_id") != args.run_id:
                raise RuntimeError("stale sequenced stimulus status")
            return status

        turn = 0
        deadline = time.monotonic() + 1200
        played = []
        unrelated_played = False
        while time.monotonic() < deadline:
            status = read_status()
            if status.get("choir_complete"):
                break
            if status.get("stimulus_fault") in (
                "withhold-microphone",
                "dm-tone-only",
                "unrelated-burst",
            ):
                if status["stimulus_fault"] == "unrelated-burst" and not unrelated_played:
                    waveform = generate_speech(args.artifacts, args.run_id, speaker, ())
                    play_wave(waveform)
                    unrelated_played = True
                time.sleep(0.05)
                continue
            requested = status.get("requested_turn", 0)
            if requested > turn:
                if requested != turn + 1 or status.get("command_receipts") != turn:
                    raise RuntimeError("out-of-order acoustic command request")
                waveform = generate_speech(args.artifacts, args.run_id, speaker, (requested,))
                play_wave(waveform)
                print(f"Played owned acoustic turn {requested}", flush=True)
                turn = requested
                played.append(turn)
            time.sleep(0.05)
        else:
            raise TimeoutError("sequenced acoustic encounter never completed")
    elif args.loopback_uid:
        waveform_metadata = inspect_waveform(waveform)
        capture = play_and_capture(
            command,
            args.artifacts,
            args.loopback_uid,
            waveform_metadata["duration_seconds"],
        )
        played = [1]
    else:
        subprocess.run(command, check=True)
        played = [1, 2]
    playback = args.artifacts / "stimulus-playback.json"
    pending = playback.with_suffix(".tmp")
    receipt = {"run_id": args.run_id, "device": speaker, "played_turns": played}
    if capture is not None:
        receipt.update(
            device_uid=args.loopback_uid,
            device_index=int(device),
            playback_count=1,
            waveform=waveform_metadata,
            loopback_capture=capture,
        )
    pending.write_text(json.dumps(receipt) + "\n")
    pending.replace(playback)
    if capture is not None:
        diagnostic = f"{capture['diagnostic']} " if "diagnostic" in capture else ""
        print(
            f"Native stimulus loopback capture: {diagnostic}peak={capture['peak_pcm']} "
            f"loud_frames={capture['loud_frames']} of {capture['frames']}",
            flush=True,
        )


if __name__ == "__main__":
    main()
