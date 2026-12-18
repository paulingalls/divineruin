import type { GameEvent } from "@divineruin/shared/wire/game_event";
import { runPython } from "./wire-reward-replay";

export const captured = runPython("wire_reward_event_packets") as {
  hero: string;
  guest: string;
  victory: string[];
  quest: string[];
  purchase: string;
  legacyItem: string;
};

type RewardType = GameEvent["type"];

export function roomPacket<Type extends RewardType>(
  packets: string[],
  type: Type,
  playerId?: string,
) {
  for (const raw of packets) {
    const event = JSON.parse(raw) as GameEvent;
    if (event.type === type && (playerId === undefined || event.player_id === playerId)) {
      return { raw, event: event as Extract<GameEvent, { type: Type }> };
    }
  }
  throw new Error(`Room did not receive ${type} for ${playerId ?? "the party"}`);
}
