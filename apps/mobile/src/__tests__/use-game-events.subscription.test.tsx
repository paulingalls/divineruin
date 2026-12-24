import { expect, jest, mock, test } from "bun:test";
import { useCallback, useState } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { mockPlayers } from "./audio-player.mock";
import {
  _resetForTesting as resetSoundscape,
  startSoundscapeEngine,
} from "@/audio/soundscape-player";
import { lookupSoundscape } from "@/audio/soundscape-registry";
import { panelStore } from "@/stores/panel-store";

import type { ReceivedDataMessage } from "@/livekit";
import { characterStore } from "@/stores/character-store";
import { sessionStore } from "@/stores/session-store";
import { encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

const handlers: ((message: ReceivedDataMessage) => void)[] = [];
await mock.module("@/livekit", () => ({
  useDataChannel: (_topic: string, onMessage: (message: ReceivedDataMessage) => void) => {
    handlers.push(onMessage);
    return { message: undefined, send: () => {}, isSending: false };
  },
}));

const { useGameEvents } = await import("@/hooks/use-game-events");

/** Renders twice: a render-phase update re-runs the component with its hooks intact. */
function Rerendering({ observe }: { observe?: (message: ReceivedDataMessage) => void }) {
  const [pass, setPass] = useState(0);
  const stable = useCallback(
    (message: ReceivedDataMessage) => observe?.(message),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  useGameEvents(observe ? stable : undefined);
  if (pass === 0) setPass(1);
  return null;
}

test("a re-render does not re-subscribe the game_events data channel", () => {
  handlers.length = 0;
  renderToStaticMarkup(<Rerendering />);
  expect(handlers).toHaveLength(2);
  expect(handlers[0]).toBe(handlers[1]);

  handlers.length = 0;
  renderToStaticMarkup(<Rerendering observe={() => {}} />);
  expect(handlers).toHaveLength(2);
  expect(handlers[0]).toBe(handlers[1]);
});

test("the observer sees every packet, including one the DM-sender check drops", () => {
  resetStores();
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  handlers.length = 0;
  const seen: (boolean | undefined)[] = [];
  renderToStaticMarkup(<Rerendering observe={(message) => seen.push(message.from?.isAgent)} />);
  const packet = (isAgent: boolean) =>
    ({
      payload: encode({
        type: "location_changed",
        previous_location: null,
        atmosphere: "",
        region: "",
        ambient_sounds: "",
        time_of_day: "morning",
        connections: [],
        tags: [],
        map_locations: [],
        new_location: "accord_market_square",
        location_name: "Market Square",
      }),
      from: { isAgent },
    }) as never;

  handlers[0]?.(packet(false));
  expect(sessionStore.getState().locationContext).toBeNull();
  handlers[0]?.(packet(true));
  expect(sessionStore.getState().locationContext?.locationId).toBe("accord_market_square");
  expect(seen).toEqual([false, true]);
  resetStores();
});

const marketArrival = {
  type: "location_changed",
  previous_location: null,
  new_location: "accord_market_square",
  location_name: "Market Square",
  atmosphere: "busy",
  region: "sunward_coast",
  ambient_sounds: "market_bustle",
  time_of_day: "dusk",
  connections: ["accord_dockside"],
  tags: ["market"],
  map_locations: [
    {
      location_id: "accord_market_square",
      x: 10,
      y: 20,
      label: "Market Square",
      region: "sunward_coast",
    },
  ],
};

const marketNight = {
  type: "time_of_day_changed",
  location_id: marketArrival.new_location,
  time_of_day: "night",
  atmosphere: "quiet",
  ambient_sounds: "harbor_quiet",
};

function withSoundscape(check: (receive: (event: object) => void) => void) {
  resetStores();
  mockPlayers.length = 0;
  handlers.length = 0;
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  jest.useFakeTimers();
  try {
    renderToStaticMarkup(<Rerendering />);
    check((event) =>
      handlers[0]({ payload: encode(event), from: { isAgent: true } } as ReceivedDataMessage),
    );
  } finally {
    resetSoundscape();
    resetStores();
    jest.useRealTimers();
  }
}

test("nightfall updates the market HUD and ambience without recording an arrival", () => {
  withSoundscape((receive) => {
    receive(marketArrival);
    const before = sessionStore.getState().locationContext;
    const { mapLocations, mapProgress } = panelStore.getState();
    const character = characterStore.getState().character;
    if (!before) throw new Error("Market arrival did not initialize the scene");
    expect(before.locationId).toBe(marketArrival.new_location);
    startSoundscapeEngine();
    expect(mockPlayers.at(-1)?.source).toBe(lookupSoundscape("rural_town_uneasy")?.asset);

    receive(marketNight);
    expect(sessionStore.getState().locationContext).toEqual({
      ...before,
      timeOfDay: "night",
      atmosphere: marketNight.atmosphere,
      ambientSounds: "harbor_quiet",
    });
    expect(mockPlayers.at(-1)?.source).toBe(lookupSoundscape("rural_town_uneasy")?.asset);
    expect(mockPlayers.at(-1)?.playCalls).toBe(1);
    expect(panelStore.getState().mapLocations).toBe(mapLocations);
    expect(panelStore.getState().mapProgress).toBe(mapProgress);
    expect(characterStore.getState().character).toBe(character);
  });
});

test("nightfall keeps the current soundscape when ambience stays the same", () => {
  withSoundscape((receive) => {
    receive({
      ...marketArrival,
      new_location: "accord_guild_hall",
      ambient_sounds: "guild_hall_bustle",
    });
    startSoundscapeEngine();
    expect(mockPlayers).toHaveLength(1);

    receive({
      ...marketNight,
      location_id: "accord_guild_hall",
      ambient_sounds: "guild_hall_bustle",
    });
    expect(sessionStore.getState().locationContext?.timeOfDay).toBe("night");
    expect(mockPlayers).toHaveLength(1);
  });
});

test("a delayed period packet leaves the new scene and its soundscape intact", () => {
  withSoundscape((receive) => {
    receive(marketNight);
    expect(sessionStore.getState().locationContext).toBeNull();
    expect(panelStore.getState().mapProgress).toEqual([]);
    receive(marketArrival);
    startSoundscapeEngine();
    receive({
      ...marketArrival,
      previous_location: marketArrival.new_location,
      new_location: "accord_dockside",
      location_name: "Dockside",
      ambient_sounds: "wind_ruins",
    });
    const dock = sessionStore.getState().locationContext;
    expect(dock?.locationId).toBe("accord_dockside");
    expect(mockPlayers.at(-1)?.source).toBe(lookupSoundscape("wind_ruins")?.asset);
    const count = mockPlayers.length;

    receive(marketNight);
    expect(sessionStore.getState().locationContext).toBe(dock);
    expect(mockPlayers).toHaveLength(count);
  });
});

test("repeat night packets leave the crossfade and the settled soundscape running", () => {
  withSoundscape((receive) => {
    const nightPacket = { ...marketNight, ambient_sounds: "wind_ruins" };
    receive({ ...marketArrival, ambient_sounds: "rural_town_uneasy" });
    startSoundscapeEngine();
    receive(nightPacket);
    expect(mockPlayers).toHaveLength(2);
    const night = sessionStore.getState().locationContext;

    receive(nightPacket);
    expect(sessionStore.getState().locationContext).toEqual(night);
    expect(mockPlayers).toHaveLength(2);
    jest.advanceTimersByTime(3_000);
    expect(mockPlayers[0]?.removed).toBe(true);

    receive(nightPacket);
    expect(sessionStore.getState().locationContext).toEqual(night);
    expect(mockPlayers).toHaveLength(2);
    expect(mockPlayers[1]?.playCalls).toBe(1);
  });
});
