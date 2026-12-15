import { panelStore } from "@/stores/panel-store";
import { parsePatronSnapshot } from "@/audio/patron-abilities";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { test, expect, beforeEach, spyOn } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";

import FIXTURE from "../../../../packages/shared/fixtures/event_wire.json";
import * as E from "@/audio/event-types";
import {
  DIVINE_FAVOR_CHANGED,
  HOLLOW_ECHO_RESULT,
  ITEM_ACQUIRED,
  RESONANCE_CHANGED,
  SPECIALIZATION_CHOICE,
  VEIL_WARD_CHANGED,
  XP_AWARDED,
} from "@/audio/event-types";
import { DICE_STINGER_DELAY_MS, handleGameEvent } from "@/audio/game-event-handler";
import * as sfxPlayer from "@/audio/sfx-player";
import { characterStore } from "@/stores/character-store";
import { authStore } from "@/stores/auth-store";
import { sessionStore } from "@/stores/session-store";
import { HOLLOW_ECHO_DISPLAY, hudStore, type ResonanceState } from "@/stores/hud-store";
import { portraitStore } from "@/stores/portrait-store";
import { parseSpellRows } from "@/utils/spell-display";

import { captureTimers, encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

// packages/shared/fixtures/event_wire.json is the cross-language SSOT wire shape. The
// Python lane (apps/agent/tests/test_wire_contract.py) asserts each publisher serializes
// these exact shapes; here the TS lane asserts the handlers + spell parser accept them. A
// key rename on either side fails its lane instead of silently rendering a blank value (82fc).

beforeEach(resetStores);

const EVENTS = FIXTURE.events;
const SPELL_ROW = FIXTURE.spell_row;

test("fixture event types match the TS wire constants", () => {
  expect(EVENTS.session_end_guest.type).toBe(E.SESSION_END);
  expect(EVENTS.session_end_cancelled.type).toBe(E.SESSION_END);
  expect(EVENTS.companion_cue.type).toBe(E.COMPANION_CUE);
  expect(EVENTS.resonance_changed.type).toBe(RESONANCE_CHANGED);
  expect(EVENTS.hollow_echo_result.type).toBe(HOLLOW_ECHO_RESULT);
  expect(EVENTS.veil_ward_changed.type).toBe(VEIL_WARD_CHANGED);
  expect(EVENTS.xp_awarded.type).toBe(XP_AWARDED);
  expect(EVENTS.specialization_choice.type).toBe(SPECIALIZATION_CHOICE);
  expect(EVENTS.divine_favor_changed.type).toBe(DIVINE_FAVOR_CHANGED);
  expect(EVENTS.item_acquired.type).toBe(ITEM_ACQUIRED);
  expect(EVENTS.combat_attack_hit.type).toBe("dice_roll");
  expect(EVENTS.combat_attack_miss.type).toBe("dice_roll");
  for (const name of ["discover_failed", "discover_no_candidate", "discover_success"] as const) {
    expect(EVENTS[name].type).toBe(E.DICE_ROLL);
  }
  expect(EVENTS.discover_reveal_cue.type).toBe(E.PLAY_SOUND);
  expect(EVENTS.party_yield_combat.type).toBe(E.COMBAT_UI_UPDATE);
  expect(EVENTS.wild_shape_combat.type).toBe(E.COMBAT_UI_UPDATE);
  expect(EVENTS.currency_gained.type).toBe(E.CURRENCY_GAINED);
  expect(EVENTS.currency_spent.type).toBe(E.CURRENCY_SPENT);
  expect(Object.keys(EVENTS)).toHaveLength(43);
});

test.each(["currency_gained", "currency_spent"] as const)(
  "%s fixture updates only the recipient's initialized purse",
  (eventType) => {
    const event = EVENTS[eventType];
    authStore.setState({ playerId: event.player_id });
    const agent = new Participant(
      "agent",
      "dm",
      undefined,
      undefined,
      undefined,
      undefined,
      ParticipantKind.AGENT,
    );
    const sendCurrency = (playerId: string) =>
      handleGameEventMessage({ from: agent, payload: encode({ ...event, player_id: playerId }) });

    sendCurrency(event.player_id);
    expect(panelStore.getState().characterDetail).toBeNull();
    handleGameEvent({
      type: "session_init",
      character: { player_id: event.player_id, name: "Kael", class: "warrior", gold: 50 },
    });
    sendCurrency("other_player");
    expect(panelStore.getState().characterDetail?.gold).toBe(50);
    sendCurrency(event.player_id);
    expect(panelStore.getState().characterDetail?.gold).toBe(event.new_balance);
  },
);

test("recipient-scoped session end and cancellation use the Python wire fixture", () => {
  authStore.setState({ playerId: EVENTS.session_end_guest.player_id });
  sessionStore.getState().setPhase("active");
  handleGameEvent(EVENTS.session_end_guest);
  expect(sessionStore.getState().phase).toBe("summary");
  expect(sessionStore.getState().sessionSummary?.summary).toBe(EVENTS.session_end_guest.summary);
  handleGameEvent(EVENTS.session_end_cancelled);
  expect(sessionStore.getState().phase).toBe("active");
  expect(sessionStore.getState().sessionSummary).toBeNull();
  authStore.setState({ playerId: null });
});

test("companion_cue fixture shows the assigned companion portrait", () => {
  portraitStore.getState().setCompanionIdentity("Sable", EVENTS.companion_cue.voice_id);
  portraitStore.getState().setCompanionPortraits("/api/assets/images/sable", null);

  handleGameEvent({ ...EVENTS.companion_cue });

  expect(portraitStore.getState().companionVisible).toBe(true);
});

for (const fixtureName of [
  "combat_attack_hit",
  "combat_attack_miss",
  "discover_failed",
  "discover_no_candidate",
  "discover_success",
  "ordinary_skill_success",
  "ordinary_skill_failure",
  "ordinary_save",
  "choir_aura_save",
  "death_save",
  "deescalation_argument",
  "social_roll",
  "gathering_roll",
  "navigation_roll",
  "narrative_roll",
] as const) {
  test(`${fixtureName} fixture drives the complete dice overlay and stinger`, () => {
    const event = EVENTS[fixtureName];
    const success = "success" in event ? event.success : undefined;
    const playSfx = spyOn(sfxPlayer, "playSfx").mockImplementation(() => {});
    try {
      const timers = captureTimers(() =>
        handleGameEventMessage({
          payload: new TextEncoder().encode(JSON.stringify(event)),
          from: { isAgent: true },
        } as Parameters<typeof handleGameEventMessage>[0]),
      );
      const overlay = hudStore.getState().overlays[0];
      expect(overlay.type).toBe("dice_result");
      expect(overlay.payload).toEqual({
        roll: event.roll,
        modifier: event.modifier,
        total: event.total,
        success,
        rollType: event.roll_type,
        narrative: "narrative" in event ? event.narrative : undefined,
        dramatic: "dramatic" in event ? event.dramatic : undefined,
      });
      const stingers = timers.filter((timer) => timer.delay === DICE_STINGER_DELAY_MS);
      expect(stingers).toHaveLength(success === undefined ? 0 : 1);
      stingers.forEach(({ fn }) => fn());
      expect(playSfx.mock.calls.map(([soundName]) => soundName)).toEqual([
        "dice_roll",
        ...(success === undefined ? [] : [success ? "success_sting" : "fail_sting"]),
      ]);
    } finally {
      playSfx.mockRestore();
    }
  });
}

test("fixture hollow_echo_bands match the mobile HollowEchoBand vocabulary", () => {
  // The Python lane pins this same list to the agent resolver bands; pinning it here to the
  // mobile display map closes the triplication — an agent band the mobile union lacks (which
  // the handler would silently drop) fails one lane.
  expect(new Set(FIXTURE.hollow_echo_bands)).toEqual(new Set(Object.keys(HOLLOW_ECHO_DISPLAY)));
});

test("resonance_changed fixture drives the resonance state into the store", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.resonance_changed.caster_id });
  handleGameEvent({ ...EVENTS.resonance_changed });
  expect(hudStore.getState().resonanceState).toBe(EVENTS.resonance_changed.state as ResonanceState);
});

test("resonance_changed for another party member does NOT touch the local tracker", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.resonance_changed });
  expect(hudStore.getState().resonanceState).toBeNull();
});

test("hollow_echo_result fixture pushes a hollow_echo overlay carrying the band", () => {
  handleGameEvent({ ...EVENTS.hollow_echo_result });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.type).toBe("hollow_echo");
  expect(overlay.payload.band).toBe(EVENTS.hollow_echo_result.band);
});

test("veil_ward_changed fixture toggles the ward state", () => {
  handleGameEvent({ ...EVENTS.veil_ward_changed });
  expect(hudStore.getState().veilWardActive).toBe(EVENTS.veil_ward_changed.active);
});

test("veil_ward_changed lights the indicator on a client that did NOT raise it", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.veil_ward_changed });
  expect(hudStore.getState().veilWardActive).toBe(true);
});

test("veil_ward_changed ignores a caster_id even if one is present", () => {
  // NON-VACUITY. The test above cannot fail against the OLD caster_id filter: the fixture no
  // longer carries a caster_id, and isEventForLocalPlayer(undefined) returned true, so the old
  // handler would light the indicator anyway. This one smuggles a foreign caster_id into the
  // payload: the old filter drops it and leaves the indicator dark; the new handler must not
  // consult the field at all. It is the assertion that actually pins the filter's removal.
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.veil_ward_changed, caster_id: "the_raiser" });
  expect(hudStore.getState().veilWardActive).toBe(true);
});

test("veil_ward_changed payload carries no caster_id to filter on", () => {
  // The asymmetry, pinned: RESONANCE_CHANGED is per-caster and keeps its filter; the ward is not.
  expect(EVENTS.veil_ward_changed).not.toHaveProperty("caster_id");
  expect(EVENTS.resonance_changed).toHaveProperty("caster_id");
});

test("resonance_changed for another party member is still filtered out", () => {
  // The other half of the asymmetry (story-008 AC6). Resonance is PER-CASTER: one client's pool
  // must never overwrite another's. Dropping the ward's filter must not drop this one.
  const before = hudStore.getState().resonanceState;
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.resonance_changed });
  expect(hudStore.getState().resonanceState).toBe(before);
});

test("xp_awarded fixture drives the character store and the level-up overlay", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.xp_awarded.player_id });
  handleGameEvent({ ...EVENTS.xp_awarded });
  const char = characterStore.getState().character!;
  expect(char.xp).toBe(EVENTS.xp_awarded.new_xp);
  expect(char.level).toBe(EVENTS.xp_awarded.new_level);
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.type).toBe("level_up");
  expect(overlay.payload.newLevel).toBe(EVENTS.xp_awarded.new_level);
  expect(overlay.payload.xpGained).toBe(EVENTS.xp_awarded.amount);
});

test("xp_awarded without a level-up toasts the fixture's real amount", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.xp_awarded.player_id });
  handleGameEvent({ ...EVENTS.xp_awarded, leveled_up: false, specialization_fork: false });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.type).toBe("xp_toast");
  expect(overlay.payload.xpGained).toBe(EVENTS.xp_awarded.amount);
});

test("xp_awarded for another party member never touches the local character", () => {
  // Party-wide XP (story-001): every client sees every member's award. Without the
  // player_id gate a teammate's XP would overwrite this client's own bar.
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.xp_awarded });
  expect(characterStore.getState().character!.xp).toBe(SAMPLE_CHARACTER.xp);
  expect(hudStore.getState().overlays).toHaveLength(0);
});

test("xp_awarded with no player_id still counts as local (back-compat)", () => {
  // The gate deliberately admits a non-string id: emitters that predate the stamp
  // (and the debug/e2e fakes) must keep working.
  const { player_id: _dropped, ...noRecipient } = EVENTS.xp_awarded;
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...noRecipient });
  expect(characterStore.getState().character!.xp).toBe(EVENTS.xp_awarded.new_xp);
});

test("specialization_choice fixture sets the L5 fork choice state", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.specialization_choice.player_id });
  handleGameEvent({ ...EVENTS.specialization_choice });
  const choice = hudStore.getState().specializationChoice!;
  expect(choice.milestoneId).toBe(EVENTS.specialization_choice.milestone_id);
  expect(choice.options.map((o) => o.id)).toEqual(
    EVENTS.specialization_choice.options.map((o) => o.id),
  );
});

test("specialization_choice for another party member does NOT pop the local fork UI", () => {
  // A non-primary's L5 fork must not hijack every client's overlay — the tap would
  // resolve someone else's milestone.
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "someone_else" });
  handleGameEvent({ ...EVENTS.specialization_choice });
  expect(hudStore.getState().specializationChoice).toBeNull();
});

test("spell_row fixture parses with its spell_tier intact (not blanked)", () => {
  const [row] = parseSpellRows([SPELL_ROW]);
  expect(row.spell_id).toBe(SPELL_ROW.spell_id);
  expect(row.spell_tier).toBe(SPELL_ROW.spell_tier);
  expect(row.focus_cost).toBe(SPELL_ROW.focus_cost);
  expect(row.is_prepared).toBe(SPELL_ROW.is_prepared);
});

test("a renamed resonance key is dropped by the handler (drift would blank the HUD)", () => {
  handleGameEvent({ type: EVENTS.resonance_changed.type, stat: EVENTS.resonance_changed.state });
  expect(hudStore.getState().resonanceState).toBeNull();
});

test("a spell row missing spell_tier coerces to '' (the silent blank 82fc guards)", () => {
  const [row] = parseSpellRows([
    {
      spell_id: SPELL_ROW.spell_id,
      name: SPELL_ROW.name,
      focus_cost: SPELL_ROW.focus_cost,
      is_prepared: SPELL_ROW.is_prepared,
    },
  ]);
  expect(row.spell_tier).toBe("");
});

test("divine_favor_changed fixture drives the favor level AND its real max", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.divine_favor_changed.player_id });
  handleGameEvent({ ...EVENTS.divine_favor_changed });
  expect(characterStore.getState().divineFavorLevel).toBe(EVENTS.divine_favor_changed.new_level);
  expect(characterStore.getState().divineFavorMax).toBe(EVENTS.divine_favor_changed.max);
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.type).toBe("divine_favor");
  expect(overlay.payload.patronId).toBe(EVENTS.divine_favor_changed.patron_id);
  expect(overlay.payload.amount).toBe(EVENTS.divine_favor_changed.amount);
});

test("a teammate's divine_favor_changed does NOT move the local favor bar", () => {
  // Party-wide favor publishes one event per member. Without the recipient gate, a teammate's
  // grant would overwrite the local player's bar and pop their patron's toast.
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "player_local" });
  const before = characterStore.getState().divineFavorLevel;
  handleGameEvent({ ...EVENTS.divine_favor_changed, player_id: "player_teammate" });
  expect(characterStore.getState().divineFavorLevel).toBe(before);
  expect(hudStore.getState().overlays).toHaveLength(0);
});

test("item_acquired fixture fills the item card, not a blank overlay", () => {
  characterStore
    .getState()
    .setCharacter({ ...SAMPLE_CHARACTER, playerId: EVENTS.item_acquired.player_id });
  handleGameEvent({ ...EVENTS.item_acquired });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.type).toBe("item_acquired");
  expect(overlay.payload.name).toBe(EVENTS.item_acquired.name);
  expect(overlay.payload.description).toBe(EVENTS.item_acquired.description);
  expect(overlay.payload.rarity).toBe(EVENTS.item_acquired.rarity);
});

test("a teammate's item_acquired does NOT pop the local item card", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "player_local" });
  handleGameEvent({ ...EVENTS.item_acquired, player_id: "player_teammate" });
  expect(hudStore.getState().overlays).toHaveLength(0);
});

test("patron fixture initializes the sheet and malformed snapshots reject atomically", () => {
  const initial = EVENTS.patron_session_init;
  authStore.setState({ playerId: initial.character.player_id });
  const send = (event: unknown) =>
    handleGameEventMessage({
      payload: new TextEncoder().encode(JSON.stringify(event)),
      from: { isAgent: true },
    } as Parameters<typeof handleGameEventMessage>[0]);
  send(initial);
  expect(sessionStore.getState().locationContext?.timeOfDay).toBe("morning");
  expect(panelStore.getState().characterDetail?.abilities as unknown).toEqual(initial.abilities);
  send(EVENTS.patron_abilities_updated);
  send(FIXTURE.patron_spent_snapshot);
  expect(panelStore.getState().characterDetail?.abilities as unknown).toEqual(
    FIXTURE.patron_spent_snapshot.abilities,
  );
  const before = panelStore.getState().characterDetail;
  expect(before?.divineFavor).toEqual(EVENTS.patron_abilities_updated.divine_favor);
  for (const bad of [
    FIXTURE.malformed_patron_snapshot,
    FIXTURE.unknown_tier_patron_snapshot,
    FIXTURE.malformed_patron_revision,
  ]) {
    expect(() => parsePatronSnapshot(bad)).toThrow();
    send(bad);
    expect(panelStore.getState().characterDetail).toBe(before);
  }
  const characterBefore = characterStore.getState().character;
  send({
    ...initial,
    character: { ...initial.character, name: "Must not apply" },
    abilities: FIXTURE.malformed_patron_snapshot.abilities,
  });
  expect(characterStore.getState().character).toBe(characterBefore);
  expect(panelStore.getState().characterDetail).toBe(before);
});
