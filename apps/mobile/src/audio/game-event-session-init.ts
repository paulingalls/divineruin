import type { SessionInit } from "@divineruin/shared/wire/game_event";
import { mapAdmittedLocations, mapSessionProgress } from "./game-event-map";
import { acceptPatronSnapshot, rememberPatronSnapshot } from "./patron-abilities";
import { admitRoomInventory, applyValidatedInventory } from "./inventory-refresh";
import { authStore } from "@/stores/auth-store";
import { sessionStore } from "@/stores/session-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { extractExitConnections } from "./game-event-parsing";
import { bindSessionMedia, prefetchSessionMedia } from "@/media/media-source";

export function handleSessionInit(event: SessionInit): void {
  const { character, location, companion, portraits } = event;
  const localId = authStore.getState().playerId ?? character.player_id;
  const inventory = admitRoomInventory(event, localId, event.type);
  if (!inventory) {
    // Init already passed the recipient filter. A conflicting inventory owner invalidates hydration.
    if (event.player_id !== localId)
      console.error(
        `[game-events] ${event.type} inventory owner ${event.player_id} does not match recipient ${localId}`,
      );
    return;
  }
  const parsedSnapshot = acceptPatronSnapshot(
    {
      player_id: character.player_id,
      patron_revision: event.patron_revision,
      divine_favor: character.divine_favor,
      abilities: event.abilities,
    },
    event.type,
  );
  if (!parsedSnapshot) return;
  const snapshot = rememberPatronSnapshot(parsedSnapshot);
  bindSessionMedia(event.release_id, event.soundscape_beds);

  characterStore.getState().setCharacter({
    playerId: character.player_id,
    name: character.name,
    race: character.race,
    className: character.class,
    level: character.level,
    xp: character.xp,
    locationId: character.location_id,
    locationName: character.location_name,
    hpCurrent: character.hp.current,
    hpMax: character.hp.max,
    tempHp: character.temp_hp,
    deity: character.deity ?? "",
    portraitUrl: character.portrait_url,
  });

  if (location !== null) {
    sessionStore.getState().setLocationContext({
      locationId: location.id,
      locationName: location.name,
      atmosphere: location.atmosphere,
      region: location.region,
      tags: location.tags,
      ambientSounds: location.ambient_sounds ?? "",
      timeOfDay: event.world_state.time,
    });
  }

  prefetchSessionMedia(location === null ? [] : (event.media_prefetch ?? []));

  const panel = panelStore.getState();
  panel.setCharacterDetail({
    abilities: snapshot.abilities,
    race: character.race,
    attributes: character.attributes,
    ac: character.ac,
    proficiencies: character.proficiencies,
    savingThrowProficiencies: character.saving_throw_proficiencies,
    equipment: character.equipment,
    gold: character.gold,
    divineFavor: snapshot.divine_favor,
    spells: event.spells,
  });

  applyValidatedInventory(inventory);

  panel.setQuests(
    event.quests.map((quest) => ({
      questId: quest.quest_id,
      questName: quest.quest_name,
      currentStage: quest.current_stage,
      hints: quest.hints,
      status: "active",
      stages: quest.stages.map((stage, index) => ({
        id: stage.id,
        name: stage.name,
        objective: stage.objective,
        completed: index < quest.current_stage,
        ...(stage.target_location_id === undefined
          ? {}
          : { targetLocationId: stage.target_location_id }),
      })),
    })),
  );

  panel.setMapLocations(mapAdmittedLocations(event.map_locations));
  panel.setMapProgress(mapSessionProgress(event.map_progress));
  if (location !== null) {
    panel.addVisitedLocation(location.id, extractExitConnections(location.exits));
  }

  const portrait = portraitStore.getState();
  if (companion === null) portrait.setCompanionIdentity(null, null);
  else portrait.setCompanionIdentity(companion.name, companion.voice_id);

  // A companion without generated assets must clear the previous companion's face.
  if (portraits.companion === null) portrait.setCompanionPortraits(null, null);
  else portrait.setCompanionPortraits(portraits.companion.primary, portraits.companion.alert);
  portrait.setNpcPortraitMap(portraits.npcs);
  if (character.portrait_url !== null) portrait.setPlayerPortraitUrl(character.portrait_url);

  console.log("[game-events] session_init processed", {
    quests: event.quests.length,
    inventory: inventory.inventory.length,
  });
}
