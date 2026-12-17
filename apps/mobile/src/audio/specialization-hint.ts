// The milestone echoes the pending choice ID the agent's select tool needs.
import type { Room } from "livekit-client";

import { SPECIALIZATION_CHOICE_TAP } from "./event-types";

import { encodePlayerHint, PLAYER_HINTS_TOPIC } from "./player-hints";

export function sendSpecializationChoice(
  room: Room | null | undefined,
  milestoneId: string,
  specializationId: string,
): void {
  if (!room) return;
  const payload = encodePlayerHint({
    type: SPECIALIZATION_CHOICE_TAP,
    milestone_id: milestoneId,
    specialization_id: specializationId,
  });
  void room.localParticipant.publishData(payload, {
    reliable: true,
    topic: PLAYER_HINTS_TOPIC,
  });
}
