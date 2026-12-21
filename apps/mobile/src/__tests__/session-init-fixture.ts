import type { SessionInit } from "@divineruin/shared/wire/game_event";
import { composeWireEvents } from "../../../../packages/shared/fixtures/event-wire";

const events = composeWireEvents();
const fixture = events.temp_hp_session_clear;

export function sessionInitFixture(
  character: Partial<SessionInit["character"]> = {},
  snapshot: Partial<Omit<SessionInit, "character" | "player_id" | "type">> = {},
): SessionInit {
  const playerId = character.player_id ?? fixture.character.player_id;
  return {
    ...fixture,
    location: null,
    ...snapshot,
    type: "session_init",
    player_id: playerId,
    character: { ...fixture.character, ...character, player_id: playerId },
  };
}

export function sessionLocation(
  fields: Pick<NonNullable<SessionInit["location"]>, "id" | "name"> &
    Partial<NonNullable<SessionInit["location"]>>,
): NonNullable<SessionInit["location"]> {
  const location = events.patron_session_init.location;
  if (!location) throw new Error("The patron session fixture requires a location");
  return { ...location, tier: 1, ...fields };
}
