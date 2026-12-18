import { Participant, ParticipantKind } from "livekit-client";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { encode } from "./use-game-events.helpers";

export function receiveGameEvent(data: object): void {
  const from = new Participant(
    "agent",
    "dm",
    undefined,
    undefined,
    undefined,
    undefined,
    ParticipantKind.AGENT,
  );
  handleGameEventMessage({ from, payload: encode(data) });
}
