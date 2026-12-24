import { packAcceptanceFile } from "../../../../packages/shared/fixtures/pack-file";
import { expect, mock, test } from "bun:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { sessionStore } from "@/stores/session-store";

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

  test("arriving crossfades pictures and an unpictured stop clears both slots", async () => {
    function visit(locationId: string) {
      return act(() => {
        sessionStore.getState().setLocationContext({
          locationId,
          locationName: "",
          timeOfDay: "night",
          region: "",
          tags: [],
          ambientSounds: "",
          atmosphere: "",
        });
      });
    }
    let tree!: ReactTestRenderer;
    await act(() => {
      tree = create(<LocationArtBackground />);
    });
    const images = () =>
      tree.root.findAllByType("img").map(({ props }) => String(props.source).split("/").at(-1));
    const opacities = () =>
      tree.root
        .findAllByType("img")
        .map(({ props }) => (props.style as readonly { opacity?: number }[]).at(-1)?.opacity);
    try {
      await visit("accord_market_square");
      expect(images()).toEqual(["accord_market_square.png"]);
      expect(opacities()).toEqual([0.5]);
      await visit("accord_dockside");
      expect(images()).toEqual(["accord_market_square.png", "accord_dockside.png"]);
      expect(opacities()).toEqual([0, 0.5]);
      await visit("accord_training_hall");
      expect(images()).toEqual([]);
      await visit("accord_market_square");
      expect(images()).toEqual(["accord_market_square.png"]);
      await act(() => {
        sessionStore.getState().reset();
      });
      expect(images()).toEqual([]);
    } finally {
      await act(() => {
        tree.unmount();
        sessionStore.getState().reset();
      });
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
