import { packAcceptanceFile } from "../../../../packages/shared/fixtures/pack-file";
import { expect, jest, mock, spyOn, test } from "bun:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { sessionStore } from "@/stores/session-store";
import { bindMediaRelease } from "@/media/media-catalog";
import * as mediaCache from "@/media/media-cache";
import { authoredMedia, serveMedia, settleMedia } from "./soundscape-test-media";

packAcceptanceFile();

const CHILD = "DIVINERUIN_LOCATION_ART_CHILD";

if (process.env[CHILD]) {
  void mock.module("expo-image", () => ({ Image: "img" }));
  void mock.module("react-native-reanimated", () => ({
    default: { createAnimatedComponent: (component: unknown) => component, View: "div" },
    useSharedValue: (value: number) => React.useRef({ value }).current,
    useAnimatedStyle: (style: () => { opacity: number }) => ({
      get opacity() {
        return style().opacity;
      },
    }),
    withTiming: (value: number) => value,
  }));
  const { LocationArtBackground } = await import("@/components/location-art-background");
  (
    globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;

  test("stationary art loads, fades across moves and ignores a departed release", async () => {
    const rows = await authoredMedia("location_art");
    const market = rows.find(({ id }) => id === "accord_market_square")!;
    const docks = rows.find(({ id }) => id === "accord_dockside")!;
    const held = Promise.withResolvers<void>();
    jest.useFakeTimers();
    function visit(locationId: string, timeOfDay = "morning") {
      sessionStore.getState().setLocationContext({
        locationId,
        locationName: "",
        timeOfDay,
        region: "",
        tags: [],
        ambientSounds: "",
        atmosphere: "",
      });
    }
    let tree!: ReactTestRenderer;
    await act(() => {
      visit(market.id);
      tree = create(<LocationArtBackground />);
    });
    type Layer = {
      source: { uri: string };
      style: { opacity?: number }[];
      onLoad: () => void;
      onError: () => void;
    };
    const pictures = () => tree.root.findAllByType("img").map(({ props }) => props as Layer);
    const images = () => pictures().map(({ source }) => source.uri);
    const opacities = () => pictures().map(({ style }) => style.at(-1)?.opacity);
    const loadNewest = () => act(() => pictures().at(-1)!.onLoad());
    try {
      expect(images()).toEqual([]);
      serveMedia(rows, held.promise);
      await act(async () => {
        bindMediaRelease("71");
        await settleMedia();
      });
      expect(images()).toEqual([]);
      await act(async () => {
        held.resolve();
        await settleMedia();
      });
      expect(images()).toEqual([market.url]);
      expect(opacities()).toEqual([0]);
      await loadNewest();
      expect(opacities()).toEqual([0.5]);

      await act(async () => {
        visit(docks.id, "night");
        await settleMedia();
      });
      expect(images()).toEqual([market.url, docks.url]);
      expect(opacities()).toEqual([0, 0]);
      await loadNewest();
      expect(opacities()).toEqual([0, 0.5]);
      const tint = tree.root.findByType("div").props.style as { opacity?: number }[];
      expect(tint.at(-1)?.opacity).toBe(0.3);
      await act(() => {
        jest.advanceTimersByTime(2500);
      });
      expect(images()).toEqual([docks.url]);

      const departure = Promise.withResolvers<void>();
      serveMedia(rows, departure.promise);
      await act(async () => {
        bindMediaRelease("72");
        await settleMedia();
      });
      expect(opacities()).toEqual([0]);
      await act(async () => {
        visit("accord_training_hall");
        departure.resolve();
        await settleMedia();
        jest.advanceTimersByTime(2500);
      });
      expect(images()).toEqual([]);

      await act(async () => {
        visit(market.id);
        await settleMedia();
      });
      expect(images()).toEqual([market.url]);
      await loadNewest();

      const finish = Promise.withResolvers<void>();
      const requestFile = spyOn(mediaCache, "requestMediaFile").mockImplementationOnce(
        (row, ready) => {
          let wanted = true;
          void finish.promise.then(() => wanted && ready(row.url));
          return () => {
            wanted = false;
          };
        },
      );
      await act(async () => {
        visit(docks.id);
        await settleMedia();
      });
      await act(async () => {
        visit(market.id);
        await settleMedia();
        jest.advanceTimersByTime(2500);
      });
      await loadNewest();
      await act(async () => {
        finish.resolve();
        await settleMedia();
      });
      expect(requestFile.mock.calls[0]?.[0].id).toBe(docks.id);
      expect(images()).toEqual([market.url]);
      expect(opacities()).toEqual([0.5]);
      await act(() => pictures()[0].onError());
      expect(images()).toEqual([]);
      await act(() => sessionStore.getState().reset());
      expect(images()).toEqual([]);
    } finally {
      await act(() => {
        tree.unmount();
        bindMediaRelease();
        sessionStore.getState().reset();
      });
      jest.restoreAllMocks();
      jest.useRealTimers();
    }
  });
} else {
  test("location art crossfades and clears in the mounted background", () => {
    const run = Bun.spawnSync(["bun", "test", import.meta.path], {
      cwd: new URL("../..", import.meta.url).pathname,
      env: { ...process.env, [CHILD]: "1" },
    });
    if (run.exitCode !== 0) throw new Error(run.stdout.toString() + run.stderr.toString());
  });
}
