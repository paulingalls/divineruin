import { useCallback, useEffect, useRef, useState } from "react";
import { View } from "react-native";
import { useLocalSearchParams } from "expo-router";
import { Asset } from "expo-asset";
import { ConnectionState } from "livekit-client";
import { LocationArtBackground } from "@/components/location-art-background";
import { startMusicEngine, stopMusicEngine } from "@/audio/music-player";
import { ThemedText } from "@/components/themed-text";
import {
  LiveKitRoom,
  useConnectionState,
  useDataChannel,
  type ReceivedDataMessage,
} from "@/livekit";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { observePlayersInDevelopment } from "@/audio/player-observation";
import { startSoundscapeEngine, stopSoundscapeEngine } from "@/audio/soundscape-player";
import { fetchPatronFixture, validateFixtureEndpoint } from "@/audio/native-transport-observation";
import { bindSessionMedia } from "@/media/media-source";
import { developmentMediaCacheState, setDevelopmentCacheLimit } from "@/media/media-cache";
import { authStore } from "@/stores/auth-store";
import { sessionStore } from "@/stores/session-store";

const runtime = Math.random().toString(36).slice(2);

function Receiver({ endpoint, runId }: { endpoint: string; runId: string }) {
  const connection = useConnectionState();
  const receive = useCallback(
    (message: ReceivedDataMessage) => handleGameEventMessage(message),
    [],
  );
  useDataChannel("game_events", receive);

  useEffect(() => {
    if (connection !== ConnectionState.Connected) return;
    const timer = setTimeout(() => {
      void fetch(`${endpoint}/joined?run_id=${runId}&runtime=${runtime}`, { method: "POST" });
    }, 500);
    return () => clearTimeout(timer);
  }, [connection, endpoint, runId]);

  return null;
}

export default function MediaDownloadTest() {
  const params = useLocalSearchParams<{ endpoint?: string; run_id?: string }>();
  const [fixture, setFixture] = useState<Awaited<ReturnType<typeof fetchPatronFixture>> | null>(
    null,
  );
  const pictures = useRef<string[]>([]);
  const displayPicture = useCallback((uri: string) => pictures.current.push(uri), []);
  const [status, setStatus] = useState("Loading media fixture");
  const endpoint = params.endpoint ?? "";
  const runId = params.run_id ?? "";
  useEffect(() => {
    if (!__DEV__) return;
    const restore = authStore.getState();
    const controller = new AbortController();
    const { signal } = controller;
    const safeEndpoint = validateFixtureEndpoint(endpoint, __DEV__);
    const headers = { "Content-Type": "application/json" };
    const samples = new Map<number, () => object>();
    const events: object[] = [];
    let nextPlayer = 0;
    let generation = "0";
    let budget = "";
    const stopObservation = observePlayersInDevelopment((player, source, cue) => {
      const id = ++nextPlayer;
      const uri =
        typeof source === "number"
          ? Asset.fromModule(source).uri
          : typeof source === "string"
            ? source
            : (source?.uri ?? "");
      events.push({ id, uri, cue, event: "create" });
      samples.set(id, () => ({
        id,
        uri,
        cue,
        currentTime: player.currentTime,
        playing: player.playing,
        gain: player.volume,
        rate: player.playbackRate,
      }));
      return () => {
        samples.delete(id);
        events.push({ id, uri, cue, event: "dispose" });
      };
    });
    async function report() {
      const response = await fetch(`${safeEndpoint}/observe?run_id=${runId}`, {
        method: "POST",
        headers,
        signal,
        body: JSON.stringify({
          runtime,
          generation: Number(generation),
          inCombat: sessionStore.getState().inCombat,
          locationId: sessionStore.getState().locationContext?.locationId,
          pictures: pictures.current.splice(0),
          cache: developmentMediaCacheState(),
          events: events.splice(0),
          players: [...samples.values()].map((read) => read()),
        }),
      });
      if (!response.ok) throw new Error(`Evidence receiver returned ${response.status}`);
      setStatus(await response.text());
      const nextBudget = response.headers.get("X-Media-Cache-Budget") ?? "";
      if (nextBudget && nextBudget !== budget) {
        const bytes = Number(nextBudget);
        if (!Number.isSafeInteger(bytes) || bytes < 1)
          throw new Error("Invalid fixture cache budget");
        budget = nextBudget;
        setDevelopmentCacheLimit(bytes);
      }
      const nextGeneration = response.headers.get("X-Media-Generation");
      if (nextGeneration && Number(nextGeneration) > Number(generation)) {
        generation = nextGeneration;
        setFixture(null);
        stopSoundscapeEngine();
        stopMusicEngine();
        bindSessionMedia();
        sessionStore.getState().reset();
        startSoundscapeEngine();
        startMusicEngine();
        await load();
      }
    }
    const timer = setInterval(() => {
      void report().catch((error) => {
        if (!signal.aborted) setStatus(String(error));
      });
    }, 125);
    sessionStore.getState().reset();
    startSoundscapeEngine();
    startMusicEngine();
    async function load() {
      const next = await fetchPatronFixture(safeEndpoint, runId, __DEV__, async (url) => {
        const response = await fetch(url, { signal });
        if (!response.ok) throw new Error(`Fixture HTTP ${response.status}`);
        const { api_token } = (await response.clone().json()) as { api_token: string };
        authStore.setState({ token: api_token });
        return response;
      });
      if (signal.aborted) return;
      authStore.setState({ playerId: next.player_id });
      setFixture(next);
    }
    void load().catch((error) => {
      if (!signal.aborted) setStatus(String(error));
    });

    return () => {
      controller.abort();
      clearInterval(timer);
      stopSoundscapeEngine();
      stopMusicEngine();
      stopObservation();
      bindSessionMedia();
      if (budget) setDevelopmentCacheLimit();
      sessionStore.getState().reset();
      authStore.setState(restore);
    };
  }, [endpoint, runId]);

  if (!__DEV__) return null;
  return (
    <View style={{ flex: 1, paddingTop: 80, backgroundColor: "#141414" }}>
      <LocationArtBackground
        key={fixture ? `art-${fixture.token}` : undefined}
        onDisplay={displayPicture}
      />
      <ThemedText>{status}</ThemedText>
      {fixture && (
        <LiveKitRoom
          key={fixture.token}
          connect
          serverUrl={fixture.url}
          token={fixture.token}
          audio={false}
          video={false}
        >
          <Receiver endpoint={endpoint} runId={runId} />
        </LiveKitRoom>
      )}
    </View>
  );
}
