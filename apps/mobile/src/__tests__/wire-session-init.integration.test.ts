import type { SessionInit } from "@divineruin/shared/wire/game_event";
import { expect, spyOn, test } from "bun:test";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { replay, runPython } from "./wire-replay";
import { resetStores } from "./use-game-events.helpers";

const captures = runPython("wire_session_init_packets") as Record<string, string>;

test.each(["caster", "wanderer", "native", "choir"])(
  "applies the exact Python session init bytes for %s",
  (name: string) => {
    const raw = captures[name];
    const packet = JSON.parse(raw) as SessionInit;
    const identity = packet.character.player_id;
    resetStores();
    authStore.setState({ playerId: identity });
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
      replay(raw);
      expect(characterStore.getState().character?.playerId).toBe(identity);
      expect(panelStore.getState().inventoryOwner).toBe(identity);
      expect(panelStore.getState().inventoryRevision).toBe(packet.inventory_revision);
      expect(error).not.toHaveBeenCalled();
    } finally {
      error.mockRestore();
    }
  },
);
