import { test, expect } from "bun:test";
import { sendSpecializationChoice } from "@/audio/specialization-hint";

test("sendSpecializationChoice is a no-op without a room", () => {
  expect(() =>
    sendSpecializationChoice(null, "warrior_identity", "warrior_battle_master"),
  ).not.toThrow();
});
