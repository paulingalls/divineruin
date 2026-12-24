import { checkPacketClosure } from "./wire-replay";
import { beforeEach, expect, mock, spyOn, test } from "bun:test";
import { fileURLToPath } from "node:url";
import { ConnectionState, Participant, ParticipantKind } from "livekit-client";
import { createElement } from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { bindSessionMedia } from "@/media/media-source";
import { mediaRelease } from "@/media/media-catalog";
import { serveMedia, settleMedia } from "./soundscape-test-media";
import { sessionStore } from "@/stores/session-store";
import { encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

const router = { replace: mock() };
void mock.module("expo-router", () => ({ useRouter: () => router }));
const LocationImage = () => null;
void mock.module("expo-image", () => ({ Image: LocationImage }));
void mock.module("react-native-safe-area-context", () => ({ SafeAreaView: "SafeAreaView" }));
void mock.module("@/components/cached-image", () => ({ CachedImage: () => null }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const { CachedImage } = await import("@/components/cached-image");
const { ThemedText } = await import("@/components/themed-text");
const { default: SessionSummaryScreen } = await import("@/app/session-summary");
const { useSessionLifecycle } = await import("@/session/session-lifecycle");
const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_session_summary_packets.py",
  ],
  {
    cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());

type Capture = {
  owner: string;
  recap: { duration: number };
  packet: string;
};
const captures = JSON.parse(capture.stdout.toString()) as Record<string, Capture>;
const agent = new Participant(
  "agent",
  "dm",
  undefined,
  undefined,
  undefined,
  undefined,
  ParticipantKind.AGENT,
);
const send = (payload: Uint8Array) => handleGameEventMessage({ from: agent, payload });
const onLeave = mock();

function start(owner: string) {
  resetStores();
  authStore.setState({ phase: "authenticated", playerId: owner, token: "fixture" });
  sessionStore.getState().setPhase("active");
}

beforeEach(() => {
  router.replace.mockClear();
  start(captures.LLM.owner);
});

function Connection({ state }: { state: ConnectionState }) {
  useSessionLifecycle(state, onLeave);
  return null;
}

async function displaySummary() {
  const { phase, sessionSummary } = sessionStore.getState();
  expect(phase).toBe("summary");
  let tree!: ReactTestRenderer;
  await act(() => {
    tree = create(createElement(SessionSummaryScreen));
    return settleMedia();
  });
  try {
    const text = tree.root
      .findAllByType(ThemedText)
      .map(({ props }) => props.children as string | number);
    const images = tree.root
      .findAllByType(CachedImage)
      .map(({ props }) => props.uri as string | null);
    const art = tree.root.findByType(LocationImage).props.source as { uri: string };
    return { sessionSummary, text, images, art };
  } finally {
    await act(() => tree.unmount());
  }
}

test.each(Object.entries(captures))(
  "%s reaches the same summary screen through the event and recap",
  async (name, { owner, packet, recap }) => {
    const locationId = "wire-summary-location";
    const sha256 = "b".repeat(64);
    const url = `https://wire.test/${sha256}.png`;
    const pin = async () => {
      const media = serveMedia([{ id: locationId, kind: "location_art", url, sha256 }]);
      bindSessionMedia(name === "LLM" ? "903" : "904");
      await settleMedia();
      media.mockRestore();
    };
    await pin();
    sessionStore.getState().setLocationContext({
      locationId,
      locationName: "Bell tower",
      atmosphere: "",
      region: "",
      tags: [],
      ambientSounds: "",
      timeOfDay: "",
    });
    authStore.setState({ playerId: owner });
    let live!: ReactTestRenderer;
    await act(() => {
      live = create(createElement(Connection, { state: ConnectionState.Connected }));
    });
    await act(() => send(new TextEncoder().encode(packet)));
    await act(() => live.unmount());
    const event = await displaySummary();
    expect(event.art).toEqual({ uri: url });
    expect(mediaRelease()).toBeUndefined();

    start(owner);
    characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: owner, locationId });
    await pin();
    const fetch = spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json(recap));
    let lifecycle: ReactTestRenderer | undefined;
    try {
      await act(() => {
        lifecycle = create(createElement(Connection, { state: ConnectionState.Connected }));
      });
      await act(() =>
        lifecycle?.update(createElement(Connection, { state: ConnectionState.Disconnected })),
      );
      expect(fetch).toHaveBeenCalledTimes(1);
      expect(router.replace).toHaveBeenCalledWith("/session-summary");
      await act(() => lifecycle?.unmount());
      lifecycle = undefined;
      expect(await displaySummary()).toEqual(event);
      expect(mediaRelease()).toBeUndefined();
    } finally {
      fetch.mockRestore();
      await act(() => lifecycle?.unmount());
    }

    const summary =
      name === "LLM" ? "You followed the bells to a hidden door." : "Bells rang. A door creaked.";
    const nextHooks = name === "LLM" ? ["Find who rang the bells"] : [];
    expect(event.sessionSummary).toEqual({
      summary,
      xpEarned: 17,
      itemsFound: ["Brass key", "Wax seal"],
      questProgress: ["Found the archive"],
      duration: recap.duration,
      nextHooks,
      lastLocationId: locationId,
      storyMoments: [
        {
          momentKey: "bell",
          description: "The bell shook the rafters.",
          imageUrl: "/api/assets/images/bell",
        },
        { momentKey: "door", description: "Cold air slipped under the door.", imageUrl: null },
      ],
    });
    expect(event.text.slice(3)).toEqual([
      summary,
      "The bell shook the rafters.",
      "Cold air slipped under the door.",
      17,
      "XP",
      2,
      "Items",
      1,
      "Quests",
      ...nextHooks,
      "RETURN HOME",
    ]);
    expect(event.text[1]).toBe(`${Math.floor(recap.duration / 60)} mins`);
    expect(event.images).toEqual(["/api/assets/images/bell", null]);
  },
);

const requiredFields = [
  "summary",
  "key_events",
  "decisions",
  "next_hooks",
  "story_moments",
  "xp_earned",
  "items_found",
  "quest_progress",
  "locations_visited",
  "duration",
];
const stringLists = [
  "key_events",
  "decisions",
  "next_hooks",
  "items_found",
  "quest_progress",
  "locations_visited",
];
const momentFields = ["moment_key", "description", "image_url"];
type Mutation = [path: string, value: unknown, diagnostic: string];
const mutations: Mutation[] = [
  ...requiredFields.map((key): Mutation => [
    key,
    undefined,
    `/: must have required property '${key}'`,
  ]),
  ["summary", 1, "/summary: must be string"],
  ...stringLists.flatMap((key): Mutation[] => [
    [key, null, `/${key}: must be array`],
    [key, [1], `/${key}/0: must be string`],
  ]),
  ...["xp_earned", "duration"].flatMap((key): Mutation[] => [
    [key, "7", `/${key}: must be integer`],
    [key, 1.5, `/${key}: must be integer`],
    [key, -1, `/${key}: must be >= 0`],
  ]),
  ["story_moments", null, "/story_moments: must be array"],
  ["story_moments.0", null, "/story_moments/0: must be object"],
  ...momentFields.map((key): Mutation => [
    `story_moments.0.${key}`,
    undefined,
    `/story_moments/0: must have required property '${key}'`,
  ]),
  ["story_moments.0.moment_key", 1, "/story_moments/0/moment_key: must be string"],
  ["story_moments.0.description", 1, "/story_moments/0/description: must be string"],
  ["story_moments.0.image_url", 1, "/story_moments/0/image_url: must be string,null"],
];

test.each(mutations)("local event refuses %s = %j", (path, value, diagnostic) => {
  const packet = JSON.parse(captures.LLM.packet) as Record<string, unknown>;
  const parts = path.split(".");
  const key = parts.pop()!;
  const target = parts.reduce((node, part) => node[part] as Record<string, unknown>, packet);
  target[key] = value;
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    const before = sessionStore.getState();
    send(encode(packet));
    expect(sessionStore.getState()).toBe(before);
    expect(error).toHaveBeenCalledWith(
      "[game-events] Invalid session_end:",
      `wire/session_summary.schema.json: ${diagnostic}`,
    );
  } finally {
    error.mockRestore();
  }
});

checkPacketClosure(["session_end"], [captures.LLM.packet], captures.LLM.owner);
