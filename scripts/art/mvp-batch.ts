import type { Item } from "@divineruin/shared";
import { buildCompanionBatch } from "./companion-batch.ts";
import { ONBOARDING_BATCH } from "./onboarding-batch.ts";
import type { BatchEntry, CompanionArtRow } from "./companion-batch.ts";

const companions = (await Bun.file(
  new URL("../../content/companions.json", import.meta.url),
).json()) as CompanionArtRow[];

const items = (await Bun.file(
  new URL("../../content/items.json", import.meta.url),
).json()) as Item[];

export const MVP_BATCH: BatchEntry[] = [
  ...buildCompanionBatch(companions),

  // Location illustrations — Accord of Tides
  {
    templateId: "location_town",
    vars: { location_name: "Market Square of the Accord of Tides" },
    label: "Market Square",
    assetId: "loc_accord_market_square",
    locationId: "accord_market_square",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "The Hearthstone Tavern" },
    label: "Tavern",
    assetId: "loc_accord_hearthstone_tavern",
    locationId: "accord_hearthstone_tavern",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "the Guild Hall of the Accord of Tides" },
    label: "Guild Hall",
    assetId: "loc_accord_guild_hall",
    locationId: "accord_guild_hall",
  },
  {
    templateId: "location_town",
    vars: { location_name: "Temple Row, an avenue lined with temples to four gods" },
    label: "Temple Row",
    assetId: "loc_accord_temple_row",
    locationId: "accord_temple_row",
  },
  {
    templateId: "location_town",
    vars: { location_name: "the Dockside Quarter of the Accord of Tides" },
    label: "Dockside",
    assetId: "loc_accord_dockside",
    locationId: "accord_dockside",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "Grimjaw's Forge, a roaring stone hearth with walls of weapons" },
    label: "Forge",
    assetId: "loc_accord_forge",
    locationId: "accord_forge",
  },

  // Location illustrations — Greyvale
  {
    templateId: "location_wilderness",
    vars: { location_name: "the South Road through barley fields outside the city" },
    label: "South Road",
    assetId: "loc_greyvale_south_road",
    locationId: "greyvale_south_road",
  },
  {
    templateId: "location_town",
    vars: { location_name: "Millhaven, a quiet hamlet on the river" },
    label: "Millhaven",
    assetId: "loc_millhaven",
    locationId: "millhaven",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "the Millhaven Inn, dim and half-empty" },
    label: "Millhaven Inn",
    assetId: "loc_millhaven_inn",
    locationId: "millhaven_inn",
  },
  {
    templateId: "location_wilderness",
    vars: { location_name: "the northern Greyvale wilderness, an unnaturally silent forest" },
    label: "Northern Wilds",
    assetId: "loc_greyvale_wilderness_north",
    locationId: "greyvale_wilderness_north",
  },
  {
    templateId: "location_wilderness",
    vars: { location_name: "the surface ruins of Greyvale, broken stones on a windswept hilltop" },
    label: "Ruins Surface",
    assetId: "loc_greyvale_ruins_exterior",
    locationId: "greyvale_ruins_exterior",
  },
  {
    templateId: "location_corrupted",
    vars: { location_name: "the Ruins of the Old Seminary entrance hall" },
    label: "Ruins Entrance",
    assetId: "loc_greyvale_ruins_entrance",
    locationId: "greyvale_ruins_entrance",
  },
  {
    templateId: "location_corrupted",
    vars: { location_name: "the inner sanctum of the corrupted ruins" },
    label: "Ruins Interior",
    assetId: "loc_greyvale_ruins_inner",
    locationId: "greyvale_ruins_inner",
  },
  {
    templateId: "location_corrupted",
    vars: { location_name: "a breach in reality where the Hollow seeps through" },
    label: "Hollow Breach",
    assetId: "loc_hollow_incursion_site",
    locationId: "hollow_incursion_site",
  },

  // Location illustrations — NPC quarters
  {
    templateId: "location_interior",
    vars: { location_name: "Torin's Quarters, papers and maps covering every surface" },
    label: "Torin's Quarters",
    assetId: "loc_torin_quarters",
    locationId: "torin_quarters",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "Yanna's Farmhouse, worn but warm with dried herbs by the hearth" },
    label: "Yanna's Farmhouse",
    assetId: "loc_yanna_farmhouse",
    locationId: "yanna_farmhouse",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "Emris's Study, a scholar's workspace overlooking the harbor" },
    label: "Emris's Study",
    assetId: "loc_emris_study",
    locationId: "emris_study",
  },
  {
    templateId: "location_interior",
    vars: { location_name: "Grimjaw's Quarters, a spare room above the forge" },
    label: "Grimjaw's Quarters",
    assetId: "loc_grimjaw_quarters",
    locationId: "grimjaw_quarters",
  },

  // NPC portraits (Tier 1)
  {
    templateId: "npc_portrait",
    vars: {
      description: "a broad-shouldered older man, guild leader",
      features: "weathered face, thick beard, shrewd eyes",
    },
    label: "Guildmaster Torin",
    assetId: "npc_torin",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "an elderly woman, village elder",
      features: "deep-set wise eyes, silver hair, lined face",
    },
    label: "Elder Yanna",
    assetId: "npc_yanna",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a young scholarly figure",
      features: "sharp focused eyes, ink-stained fingers, slight frame",
    },
    label: "Scholar Emris",
    assetId: "npc_emris",
  },

  // NPC portraits — Secondary characters
  {
    templateId: "npc_portrait",
    vars: {
      description: "a dust-caked young man, exhausted messenger",
      features: "bloodshot eyes, one arm in a sling, desperate expression",
    },
    label: "Wounded Rider",
    assetId: "npc_wounded_rider",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a sturdy woman in a flour-dusted apron, innkeeper",
      features: "sharp eyes with dark circles, hair pinned back, strong arms",
    },
    label: "Innkeeper Maren",
    assetId: "npc_maren",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a man in an immaculate dark coat with silver clasp, investigator",
      features: "calculating eyes that miss nothing, manicured hands, temple insignia",
    },
    label: "Investigator Valdris",
    assetId: "npc_valdris",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a barrel-chested dwarf blacksmith in a soot-streaked apron",
      features: "burn-scarred hands, beard braided tight, fierce focused eyes",
    },
    label: "Grimjaw",
    assetId: "npc_grimjaw",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a broad-hipped woman with dark hair streaked grey, tavern keeper",
      features: "warm observant eyes, hands that never stop moving, knowing smile",
    },
    label: "Tavern Keeper Bryn",
    assetId: "npc_bryn",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a tall Elari woman with silver-white hair in a single braid, temple warden",
      features: "serene distant gaze, robes that shift with light, eyes focused beyond you",
    },
    label: "Warden Selene",
    assetId: "npc_selene",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a gaunt hollow-eyed man sitting with unnatural stillness",
      features: "vacant stare, fingers twitching in patterns, something essential missing",
    },
    label: "Aldric",
    assetId: "npc_aldric",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a lean sharp-featured woman who moves like smoke, operative",
      features: "cataloguing eyes, thin scar along jawline, dark clothes blending with shadow",
    },
    label: "Nyx",
    assetId: "npc_nyx",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a neat young scholar in immaculate robes, archivist",
      features: "spectacles, nervous eager expression, leather satchel, fidgeting hands",
    },
    label: "Archivist Theron",
    assetId: "npc_theron",
  },
  {
    templateId: "npc_portrait",
    vars: {
      description: "a sturdy woman with calloused hands, guild master",
      features: "weathered honest face, guild chain with Aelora's mark, practical clothing",
    },
    label: "Guild Master Dara",
    assetId: "npc_dara",
  },

  // Item illustrations
  ...items.flatMap(({ name, art_template }) =>
    art_template?.asset_id
      ? [
          {
            templateId: art_template.template_id,
            vars: art_template.vars,
            label: name,
            assetId: art_template.asset_id,
          },
        ]
      : [],
  ),

  // Story moment illustrations
  {
    templateId: "story_combat",
    vars: {},
    label: "Story: Combat Victory",
    assetId: "story_combat_victory",
  },
  {
    templateId: "story_god_contact",
    vars: {},
    label: "Story: God Contact",
    assetId: "story_god_contact",
  },
  {
    templateId: "story_hollow_encounter",
    vars: {},
    label: "Story: Hollow Encounter",
    assetId: "story_hollow_encounter",
  },

  // Loading screen
  {
    templateId: "ui_loading_abstract",
    vars: {},
    label: "Loading screen",
    assetId: "ui_loading",
    locationId: "loading_abstract",
  },

  ...ONBOARDING_BATCH,

  // --- Marketing assets ---
  {
    templateId: "ui_app_store_bg",
    vars: { variant: "1" },
    label: "App Store BG 1",
    assetId: "marketing_app_store_bg_1",
    marketingId: "app_store_bg_1",
  },
  {
    templateId: "ui_app_store_bg",
    vars: { variant: "2" },
    label: "App Store BG 2",
    assetId: "marketing_app_store_bg_2",
    marketingId: "app_store_bg_2",
  },
  {
    templateId: "ui_app_store_bg",
    vars: { variant: "3" },
    label: "App Store BG 3",
    assetId: "marketing_app_store_bg_3",
    marketingId: "app_store_bg_3",
  },
  {
    templateId: "ui_app_store_bg",
    vars: { variant: "4" },
    label: "App Store BG 4",
    assetId: "marketing_app_store_bg_4",
    marketingId: "app_store_bg_4",
  },
  {
    templateId: "ui_app_store_bg",
    vars: { variant: "5" },
    label: "App Store BG 5",
    assetId: "marketing_app_store_bg_5",
    marketingId: "app_store_bg_5",
  },
  {
    templateId: "ui_social_teaser",
    vars: {},
    label: "Social Teaser",
    assetId: "marketing_social_teaser",
    marketingId: "social_teaser",
  },
  {
    templateId: "ui_app_icon",
    vars: {},
    label: "App Icon",
    assetId: "marketing_app_icon",
    marketingId: "app_icon",
  },

  // --- Deity cards (11) ---
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Veythar", deity_domain: "Knowledge, discovery, memory, the arcane arts" },
    label: "Deity: Veythar",
    assetId: "deity_veythar",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Mortaen", deity_domain: "Death, the afterlife, transition" },
    label: "Deity: Mortaen",
    assetId: "deity_mortaen",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Thyra", deity_domain: "Nature, seasons, growth, the physical world" },
    label: "Deity: Thyra",
    assetId: "deity_thyra",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Kaelen", deity_domain: "War, conflict, valor, martial discipline" },
    label: "Deity: Kaelen",
    assetId: "deity_kaelen",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Syrath", deity_domain: "Shadows, secrets, espionage, hidden knowledge" },
    label: "Deity: Syrath",
    assetId: "deity_syrath",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Aelora", deity_domain: "Civilization, commerce, crafting, community" },
    label: "Deity: Aelora",
    assetId: "deity_aelora",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Valdris", deity_domain: "Justice, law, order, truth, accountability" },
    label: "Deity: Valdris",
    assetId: "deity_valdris",
  },
  {
    templateId: "patron_deity_card",
    vars: {
      deity_name: "Nythera",
      deity_domain: "Sea, travel, exploration, boundaries, the unknown",
    },
    label: "Deity: Nythera",
    assetId: "deity_nythera",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "Orenthel", deity_domain: "Light, healing, renewal, hope" },
    label: "Deity: Orenthel",
    assetId: "deity_orenthel",
  },
  {
    templateId: "patron_deity_card",
    vars: {
      deity_name: "Zhael",
      deity_domain: "Fate, time, prophecy, luck, the pattern of things",
    },
    label: "Deity: Zhael",
    assetId: "deity_zhael",
  },
  {
    templateId: "patron_deity_card",
    vars: { deity_name: "No Patron", deity_domain: "Independence" },
    label: "Deity: None",
    assetId: "deity_none",
  },
];
