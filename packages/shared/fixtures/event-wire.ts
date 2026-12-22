import type { SessionInit } from "../src/wire/generated/game_event";
import wire from "./event_wire.json";

type SessionVariants = Record<keyof typeof wire.session_init_deltas, SessionInit>;
type WireEvents = typeof wire.events & SessionVariants & { temp_hp_session_clear: SessionInit };

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function overlay(base: unknown, delta: unknown): unknown {
  if (!isObject(base) || !isObject(delta)) return delta;
  return {
    ...base,
    ...Object.fromEntries(
      Object.entries(delta).map(([key, value]) => [key, overlay(base[key], value)]),
    ),
  };
}

export function composeWireEvents(): WireEvents {
  const base = wire.events.temp_hp_session_clear;
  const variants = Object.fromEntries(
    Object.entries(wire.session_init_deltas).map(([name, delta]) => [name, overlay(base, delta)]),
  );
  return JSON.parse(JSON.stringify({ ...wire.events, ...variants })) as WireEvents;
}
