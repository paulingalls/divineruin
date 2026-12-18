import { beforeEach, expect, test } from "bun:test";
import { handleGameEvent } from "@/audio/game-event-handler";
import { transcriptStore } from "@/stores/transcript-store";

beforeEach(() => transcriptStore.getState().clear());

test("a player entry with no id still reads as the local speaker", () => {
  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    character: null,
    emotion: null,
    speaker: "player",
    text: "I listen.",
    timestamp: 124,
  });

  expect(transcriptStore.getState().entries[0]).toMatchObject({
    speaker: "player",
    playerId: null,
  });
});
