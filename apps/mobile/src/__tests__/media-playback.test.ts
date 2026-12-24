import { expect, jest, spyOn, test } from "bun:test";
import { bindMediaRelease } from "@/media/media-catalog";
import { _resetForTesting, setDucking, transitionToSoundscape } from "@/audio/soundscape-player";
import { getEffectiveVolume } from "@/audio/volume";
import { mockPlayers } from "./audio-player.mock";
import { settleMedia } from "./soundscape-test-media";

test("an id absent from the app registry plays the release loop with authored texture gain and gaps", async () => {
  const sha256 = "1".repeat(64);
  const url = `https://media.example.test/${sha256}.mp3`;
  const announce = spyOn(globalThis, "fetch").mockImplementation(
    Object.assign(
      () =>
        Promise.resolve(
          Response.json({
            media: [
              {
                id: "scratch_bed",
                kind: "soundscape",
                sha256,
                url,
                mixing: {
                  level: 0.32,
                  duck: 0.5,
                  dropout: { interval_ms: 4000, length_ms: 500 },
                },
                textures: [
                  {
                    texture_id: "water_drip",
                    min_interval: 0.1,
                    max_interval: 0.1,
                    volume_scale: 0.37,
                  },
                ],
              },
            ],
          }),
        ),
      { preconnect: fetch.preconnect },
    ),
  );
  mockPlayers.length = 0;
  jest.useFakeTimers();
  try {
    bindMediaRelease("19", { scratch_bed: "wind_ruins" });
    setDucking(true);
    transitionToSoundscape("scratch_bed");
    expect(String(mockPlayers[0].source)).toEndWith("/soundscapes/wind_ruins.mp3");
    await settleMedia();
    const loop = mockPlayers[1];
    expect(loop).toMatchObject({ source: url, loop: true, playCalls: 1 });
    jest.advanceTimersByTime(99);
    expect(mockPlayers).toHaveLength(2);
    jest.advanceTimersByTime(1);
    expect(mockPlayers).toHaveLength(3);
    expect(String(mockPlayers[2].source)).toEndWith("/textures/water_drip.mp3");
    expect(mockPlayers[2].volume).toBeCloseTo(getEffectiveVolume("effects") * 0.37);
    jest.advanceTimersByTime(2500);
    expect(loop.volume).toBeCloseTo(getEffectiveVolume("ambience") * 0.16);
    setDucking(false);
    jest.advanceTimersByTime(300);
    expect(loop.volume).toBeCloseTo(getEffectiveVolume("ambience") * 0.32);
    jest.advanceTimersByTime(1100);
    expect(loop.volume).toBe(0);
    expect(mockPlayers.slice(2).every((player) => player.removed)).toBe(true);
    const count = mockPlayers.length;
    jest.advanceTimersByTime(499);
    expect(mockPlayers).toHaveLength(count);
    expect(loop.volume).toBe(0);
    jest.advanceTimersByTime(201);
    expect(mockPlayers).toHaveLength(count + 2);
    expect(loop.volume).toBeCloseTo(getEffectiveVolume("ambience") * 0.32);
  } finally {
    _resetForTesting();
    announce.mockRestore();
    jest.useRealTimers();
  }
});
