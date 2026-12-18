import { test, expect, beforeEach } from "bun:test";
import { handleGameEvent } from "@/audio/game-event-handler";
import { hudStore } from "@/stores/hud-store";
import { resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

test("creation_cards maps image_url to imageUrl", () => {
  handleGameEvent({
    type: "creation_cards",
    cards: [
      {
        id: "human",
        title: "Human",
        description: "Adaptable",
        category: "race",
        image_url: "/api/assets/images/img_abc123",
      },
      { id: "elari", title: "Elari", description: "Tall", category: "race" },
    ],
  });
  const cards = hudStore.getState().creationCards;
  expect(cards).toHaveLength(2);
  expect(cards[0]?.imageUrl).toMatch(/^https?:\/\/.+\/api\/assets\/images\/img_abc123$/);
  expect(cards[1]?.imageUrl).toBeUndefined();
});
