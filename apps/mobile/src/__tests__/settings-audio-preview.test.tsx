import { expect, jest, mock, test } from "bun:test";
import { act, create, type ReactTestRenderer } from "react-test-renderer";

const CHILD = "DIVINERUIN_SETTINGS_AUDIO_CHILD";

if (process.env[CHILD]) {
  void mock.module("expo-router", () => ({ useRouter: () => ({}) }));
  void mock.module("react-native-safe-area-context", () => ({ SafeAreaView: "SafeAreaView" }));
  void mock.module("@react-native-community/slider", () => ({ default: () => null }));
  void mock.module("@/components/cached-image", () => ({ CachedImage: () => null }));
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

  const { mockPlayers } = await import("./audio-player.mock");
  const { default: SettingsScreen } = await import("@/app/settings");

  test("AMBIENCE previews the bundled loop and removes both preview players", async () => {
    jest.useFakeTimers();
    let tree!: ReactTestRenderer;
    await act(() => {
      tree = create(<SettingsScreen />);
    });
    try {
      const label = tree.root.findAll(({ props }) => props.children === "AMBIENCE").at(-1)!;
      const preview = label.parent?.parent?.props.onPress as () => void;
      await act(() => preview());
      const first = mockPlayers[0];
      expect(String(first.source)).toEndWith("/soundscapes/guild_hall_bustle.mp3");
      expect(first.playCalls).toBe(1);
      await act(() => preview());
      expect(first.removeCalls).toBe(1);
      expect(mockPlayers[1].source).toBe(first.source);
      jest.advanceTimersByTime(999);
      expect(mockPlayers[1].removed).toBe(false);
      jest.advanceTimersByTime(1);
      expect(mockPlayers[1].removeCalls).toBe(1);
    } finally {
      await act(() => tree.unmount());
      jest.useRealTimers();
    }
  });
} else {
  test("settings previews bundled ambience with no pinned media", () => {
    const run = Bun.spawnSync(["bun", "test", import.meta.path], {
      cwd: new URL("../..", import.meta.url).pathname,
      env: { ...process.env, [CHILD]: "1" },
    });
    if (run.exitCode !== 0) throw new Error(run.stdout.toString() + run.stderr.toString());
  });
}
