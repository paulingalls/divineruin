import validate, { schemaSource } from "@divineruin/shared/wire/player_hints";
import { wireIssue } from "@/audio/wire-diagnostic";
import schema from "../../../../schema/wire/player_hints.schema.json";

export const PLAYER_HINTS_TOPIC = schema.$defs.topic.const;

export function encodePlayerHint(payload: unknown): Uint8Array<ArrayBuffer> {
  if (!validate(payload)) {
    throw new Error(wireIssue(schemaSource, validate));
  }
  return new TextEncoder().encode(JSON.stringify(payload));
}
