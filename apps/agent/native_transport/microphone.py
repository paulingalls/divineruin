import asyncio
import wave
from collections.abc import Callable
from pathlib import Path

from acceptance._livekit_client import wait_for_audio_track
from acceptance.choir_acoustic_source import AcousticSource
from livekit import rtc


async def _read_receiver_stats(track: rtc.Track) -> list[str]:
    rows = []
    for stat in await track.get_stats():
        if not stat.HasField("inbound_rtp") or stat.inbound_rtp.stream.kind != "audio":
            continue
        inbound = stat.inbound_rtp
        rows.append(
            f"ssrc={inbound.stream.ssrc} packets_received={inbound.received.packets_received} "
            f"packets_lost={inbound.received.packets_lost} packets_discarded={inbound.inbound.packets_discarded} "
            f"concealed_samples={inbound.inbound.concealed_samples} "
            f"concealment_events={inbound.inbound.concealment_events} "
            f"jitter_buffer_delay_seconds={inbound.inbound.jitter_buffer_delay:.6f} "
            f"jitter_buffer_emitted_count={inbound.inbound.jitter_buffer_emitted_count}"
        )
    return rows


async def _sample_receiver_stats(track: rtc.Track, source: AcousticSource, started: float, timeline: list[str]) -> None:
    loop = asyncio.get_running_loop()
    while True:
        tick = loop.time()
        prefix = f"+{tick - started:.3f}s frames={source.frames}"
        try:
            async with asyncio.timeout(0.75):
                rows = await _read_receiver_stats(track)
        except Exception as error:
            rows = [f"statistics read failed with {error!r}"]
        timeline.extend(f"{prefix} {row}" for row in rows or ["no inbound audio statistics"])
        await asyncio.sleep(max(0, tick + 1 - loop.time()))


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
    timeline: list[str] = []

    def failure(message: str) -> RuntimeError:
        path = _write_received_audio(artifact_dir, pcm)
        rows = "\n".join(timeline or ["Receiver statistics unavailable (no sample completed)."])
        return RuntimeError(
            f"{message} {source.frames} frames, symbols={source.observed_symbols}, "
            f"purity={source.max_purity:.3f}, peak={peak}. Received audio: {path}\n"
            "Receiver audio statistics (cumulative per SSRC, RED duplicates can count as discarded)\n"
            f"{rows}"
        )

    stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1, frame_size_ms=20)
    loop = asyncio.get_running_loop()
    started = loop.time()
    sampler = asyncio.create_task(_sample_receiver_stats(track, source, started, timeline))
    timeout_error = None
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
        timeout_error = error
    finally:
        sampler.cancel()
        try:
            (result,) = await asyncio.gather(sampler, return_exceptions=True)
            if isinstance(result, Exception):
                timeline.append(f"+{loop.time() - started:.3f}s statistics sampler failed with {result!r}")
        finally:
            await stream.aclose()
    if timeout_error is not None:
        raise failure(f"native microphone did not decode current run {run_id} marker after") from timeout_error
    raise failure("native microphone stream ended before the current marker. After")
