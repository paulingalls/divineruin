import validate from "@divineruin/shared/wire/player_hints";
import schema from "../../../../schema/wire/player_hints.schema.json";

export const PLAYER_HINTS_TOPIC = schema.$defs.topic.const;

export function encodePlayerHint(payload: unknown): Uint8Array<ArrayBuffer> {
  if (!validate(payload)) {
    const issues = validate.errors?.map(
      ({ instancePath, message }) => `${instancePath || "/"}: ${message}`,
    );
    throw new Error(`wire/player_hints.schema.json: ${issues?.join("; ")}`);
  }
  return new TextEncoder().encode(JSON.stringify(payload));
}
