import asyncio
import wave
from collections.abc import Callable
from pathlib import Path

from acceptance._livekit_client import wait_for_audio_track
from acceptance.choir_acoustic_source import AcousticSource
from livekit import rtc


def _write_received_audio(artifact_dir: Path, pcm: bytearray) -> Path:
    path = (artifact_dir / "received-microphone.wav").resolve()
    with wave.open(str(path), "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(48000)
        recording.writeframes(pcm)
    return path


async def receive_marker(
    room: rtc.Room, identity: str, run_id: str, report_frames: Callable[[int], None], *, artifact_dir: Path
) -> tuple[int, dict[str, str | int]]:
    track = await wait_for_audio_track(room, identity=identity, timeout=20)
    publications = room.remote_participants[identity].track_publications.values()
    if not any(p.track is track and p.source == rtc.TrackSource.SOURCE_MICROPHONE for p in publications):
        raise RuntimeError(f"{identity} did not publish a native microphone track")
    source = AcousticSource(run_id)
    pcm = bytearray()
    peak = 0

    def failure(message: str) -> RuntimeError:
        path = _write_received_audio(artifact_dir, pcm)
        return RuntimeError(f"{message} Received audio: {path}")

    stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1, frame_size_ms=20)
    try:
        async with asyncio.timeout(25):
            async for event in stream:
                frame = event.frame
                if frame.sample_rate != 48000 or frame.num_channels != 1:
                    raise RuntimeError("native microphone must deliver 48 kHz mono PCM")
                pcm.extend(frame.data.cast("B"))
                marker = source.observe(frame.data, frame.sample_rate)
                peak = max(peak, source.last_peak)
                report_frames(source.frames)
                if marker is not None:
                    return source.frames, {**marker, "identity": identity}
    except TimeoutError as error:
        raise failure(
            f"native microphone did not decode current run {run_id} marker "
            f"after {source.frames} frames, symbols={source.observed_symbols}, "
            f"purity={source.max_purity:.3f}, peak={peak}."
        ) from error
    finally:
        await stream.aclose()
    raise failure("native microphone stream ended before the current marker.")
