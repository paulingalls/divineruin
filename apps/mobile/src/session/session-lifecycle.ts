import { useCallback, useEffect, useRef } from "react";
import { useRouter } from "expo-router";
import { ConnectionState } from "livekit-client";
import { useStore } from "zustand";
import { sessionStore } from "@/stores/session-store";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { transcriptStore } from "@/stores/transcript-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { releaseAllPlayers } from "@/audio/sfx-player";
import { startSoundscapeEngine, stopSoundscapeEngine } from "@/audio/soundscape-player";
import { startMusicEngine, stopMusicEngine } from "@/audio/music-player";
import { stopNarration } from "@/audio/narration-player";
import { bindSessionMedia } from "@/media/media-source";

import { fetchSessionRecap } from "./session-recap-api";
import { mapSessionSummary } from "./session-summary";

const DISCONNECT_TIMEOUT_MS = 2000;
const RECAP_RETRY_MS = 250;
const RECONNECT_TIMEOUT_MS = 2 * 60 * 1000;

function recoverDisconnectedRecap(onLeave: () => void) {
  const controller = new AbortController();
  let stopped = false;
  let retry: ReturnType<typeof setTimeout> | undefined;

  function stop() {
    stopped = true;
    controller.abort();
    clearTimeout(retry);
    clearTimeout(deadline);
    unsubscribeSession();
    unsubscribeAuth();
  }

  const deadline = setTimeout(() => {
    stop();
    if (sessionStore.getState().phase !== "summary") onLeave();
  }, DISCONNECT_TIMEOUT_MS);

  const unsubscribeSession = sessionStore.subscribe(({ phase }) => {
    if (phase === "summary") {
      controller.abort();
      clearTimeout(retry);
    } else if (phase !== "ended") {
      stop();
    }
  });
  const unsubscribeAuth = authStore.subscribe((state, previous) => {
    if (state.playerId !== previous.playerId || state.token !== previous.token) stop();
  });

  async function recover() {
    try {
      const payload = await fetchSessionRecap(controller.signal);
      const store = sessionStore.getState();
      if (stopped || store.phase === "summary") return;
      if (payload === "live") {
        retry = setTimeout(() => void recover(), RECAP_RETRY_MS);
      } else if (payload) {
        const summary = mapSessionSummary(payload.data, store.locationContext?.locationId ?? "");
        if (summary) {
          store.setSessionSummary(summary);
          store.setPhase("summary");
        }
      }
    } catch {
      // The disconnect deadline still owns the exit if HTTP fails.
    }
  }

  void recover();
  return stop;
}

export function useSessionExit(releaseRoom: () => void) {
  const router = useRouter();
  const exit = useCallback(() => {
    const currentPhase = sessionStore.getState().phase;
    if (currentPhase === "summary") {
      router.replace("/session-summary");
      return;
    }
    stopSoundscapeEngine();
    stopMusicEngine();
    bindSessionMedia();
    releaseRoom();
    sessionStore.getState().reset();
    transcriptStore.getState().clear();
    hudStore.getState().reset();
    panelStore.getState().reset();
    router.back();
  }, [releaseRoom, router]);
  return exit;
}

export function useSessionLifecycle(connectionState: ConnectionState, onLeave: () => void) {
  const router = useRouter();
  const phase = useStore(sessionStore, (s) => s.phase);
  const reconnecting = useStore(sessionStore, (s) => s.reconnecting);
  const wasActive = useRef(false);
  const leave = useRef(onLeave);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    leave.current = onLeave;
  }, [onLeave]);
  useEffect(() => {
    return () => {
      stopSoundscapeEngine();
      stopMusicEngine();
      if (sessionStore.getState().phase !== "summary") bindSessionMedia();
      stopNarration();
      releaseAllPlayers();
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
    };
  }, []);

  useEffect(() => {
    if (phase === "summary") {
      router.replace("/session-summary");
    }
  }, [phase, router]);

  useEffect(() => {
    if (connectionState === ConnectionState.Connected) {
      const phase = sessionStore.getState().phase;
      if (phase !== "ending" && phase !== "summary") sessionStore.getState().setPhase("active");
      wasActive.current = true;
      startSoundscapeEngine();
      startMusicEngine();

      if (reconnecting) {
        sessionStore.getState().setReconnecting(false);
        if (reconnectTimer.current) {
          clearTimeout(reconnectTimer.current);
          reconnectTimer.current = null;
        }
      }

      const char = characterStore.getState().character;
      if (char && !sessionStore.getState().locationContext) {
        sessionStore.getState().setLocationContext({
          locationId: char.locationId,
          locationName: char.locationName,
          atmosphere: "",
          region: "",
          tags: [],
          ambientSounds: "",
          timeOfDay: "",
        });
      }
    }

    const isReconnecting =
      connectionState === ConnectionState.Reconnecting ||
      connectionState === ConnectionState.SignalReconnecting;
    if (isReconnecting && wasActive.current) {
      sessionStore.getState().setReconnecting(true);
      if (!reconnectTimer.current) {
        reconnectTimer.current = setTimeout(() => {
          sessionStore.getState().setReconnecting(false);
          sessionStore.getState().setPhase("ended");
          leave.current();
        }, RECONNECT_TIMEOUT_MS);
      }
    }

    if (connectionState === ConnectionState.Disconnected && wasActive.current && !reconnecting) {
      if (sessionStore.getState().phase !== "summary") {
        sessionStore.getState().setPhase("ended");
        return recoverDisconnectedRecap(() => leave.current());
      }
    }
  }, [connectionState, reconnecting]);
}
