import { mockPlayers } from "./audio-player.mock";
import { startSoundscapeEngine, stopSoundscapeEngine } from "../audio/soundscape-player";
import { authStore } from "../stores/auth-store";
import { handleGameEventMessage } from "../audio/game-event-handler";

const packet = new Uint8Array(await Bun.stdin.arrayBuffer());
const { RELEASE_REPLAY_PLAYER, RELEASE_REPLAY_TOKEN } = process.env;
if (!RELEASE_REPLAY_PLAYER || !RELEASE_REPLAY_TOKEN) throw new Error("Missing replay auth");
authStore.setState({ playerId: RELEASE_REPLAY_PLAYER, token: RELEASE_REPLAY_TOKEN });

startSoundscapeEngine();
try {
  handleGameEventMessage({
    payload: packet,
    from: { isAgent: true },
  } as Parameters<typeof handleGameEventMessage>[0]);
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    const player = mockPlayers.findLast(
      ({ loop, source }) => loop && /^https?:/.test(String(source)),
    );
    if (player) {
      const response = await fetch(String(player.source));
      if (!response.ok) throw new Error(`Playback source returned HTTP ${response.status}`);
      console.log(`media-bytes:${Buffer.from(await response.arrayBuffer()).toString("base64")}`);
      break;
    }
    await Bun.sleep(10);
  }
} finally {
  stopSoundscapeEngine();
}
