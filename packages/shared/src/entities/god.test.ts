import { packFile } from "../../fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import corpus from "../../fixtures/god_profiles.json";

const catalog = (await Bun.file(
  packFile("gods.json"),
).json()) as import("@divineruin/shared").God[];

test("the authored catalog pins the ten patrons and their gifts", () => {
  expect(corpus.patron_ids).toHaveLength(10);
  expect(new Set(corpus.patron_ids).size).toBe(10);
  expect(catalog.map((g) => g.god_id).sort()).toEqual([...corpus.patron_ids].sort());
  for (const [patron, id] of [
    ["mortaen", "mortaen_deaths_awareness"],
    ["nythera", "nythera_horizon_sense"],
    ["orenthel", "orenthel_dawns_resilience"],
  ]) {
    expect(catalog.find((god) => god.god_id === patron)?.layer_1_gift).toMatchObject({
      id,
      status: "active",
      resolution: "engine",
      implementation_id: id,
    });
  }
  expect(catalog.find((god) => god.god_id === "zhael")?.layer_1_gift).toMatchObject({
    id: "zhael_fates_thread",
    status: "active",
    recharge: "long_rest",
    resolution: "engine",
    implementation_id: "zhael_fates_thread",
  });
  expect(catalog.find((god) => god.god_id === "syrath")?.layer_1_gift).toMatchObject({
    id: "syrath_shadow_veil",
    status: "active",
    recharge: "short_rest",
  });
  expect(catalog.find((god) => god.god_id === "valdris")?.layer_1_gift).toMatchObject({
    id: "valdris_weight_of_truth",
    status: "active",
    recharge: "short_rest",
  });
  const narrated = new Set([
    "veythar_lorekeepers_library",
    "syrath_whisper_network",
    "syrath_the_veilwatchers_eye",
    "mortaen_speak_with_dead",
    "nythera_charted_course",
    "valdris_discern_lies",
    "zhael_prophecy_fragment",
  ]);
  const abilities = catalog.flatMap((god) => {
    expect(Object.keys(god.layer_3_tier_abilities).sort()).toEqual([
      "acknowledged",
      "devoted",
      "exalted",
    ]);
    return Object.values(god.layer_3_tier_abilities);
  });
  expect(abilities).toHaveLength(30);
  expect(new Set(abilities.map((a) => a.id)).size).toBe(30);
  expect(
    new Set(
      abilities
        .filter((a) => a.status === "active" && a.resolution === "narrated")
        .map((a) => a.id),
    ),
  ).toEqual(narrated);
  const passives = new Set([
    "veythar_scholars_ward",
    "kaelen_warriors_endurance",
    "orenthel_beacon",
    "nythera_tidewalker",
  ]);
  const battleCry = "kaelen_battle_cry_of_the_ironhand";
  const judgment = "kaelen_kaelens_judgment";
  const surge = "orenthel_restoration_surge";
  expect(
    catalog.find((god) => god.god_id === "orenthel")?.layer_3_tier_abilities.devoted,
  ).toMatchObject({
    id: surge,
    status: "active",
    resolution: "engine",
    implementation_id: surge,
    recharge: "long_rest",
  });
  const shield = "aelora_community_shield";
  expect(
    catalog.find((god) => god.god_id === "aelora")?.layer_3_tier_abilities.devoted,
  ).toMatchObject({
    id: shield,
    status: "active",
    resolution: "engine",
    implementation_id: shield,
    recharge: "long_rest",
  });
  const mark = "valdris_mark_of_justice";
  expect(
    catalog.find((god) => god.god_id === "valdris")?.layer_3_tier_abilities.devoted,
  ).toMatchObject({
    id: mark,
    status: "active",
    resolution: "engine",
    implementation_id: mark,
    recharge: "long_rest",
  });
  const veilstep = "syrath_veilstep";
  expect(
    catalog.find((god) => god.god_id === "syrath")?.layer_3_tier_abilities.devoted,
  ).toMatchObject({
    id: veilstep,
    status: "active",
    resolution: "engine",
    implementation_id: veilstep,
    recharge: "long_rest",
  });
  const gateway = "nythera_beyond_the_horizon";
  expect(
    catalog.find((god) => god.god_id === "nythera")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: gateway,
    status: "active",
    resolution: "engine",
    implementation_id: gateway,
    recharge: "per_session",
  });
  const walk = "mortaen_threshold_walk";
  expect(
    catalog.find((god) => god.god_id === "mortaen")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: walk,
    status: "active",
    resolution: "engine",
    implementation_id: walk,
    recharge: "per_session",
  });
  const thornwall = "thyra_thornwall";
  expect(
    catalog.find((god) => god.god_id === "thyra")?.layer_3_tier_abilities.devoted,
  ).toMatchObject({
    id: thornwall,
    status: "active",
    resolution: "engine",
    implementation_id: thornwall,
    recharge: "long_rest",
  });
  const wrath = "thyra_wildmothers_wrath";
  expect(
    catalog.find((god) => god.god_id === "thyra")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: wrath,
    status: "active",
    resolution: "engine",
    implementation_id: wrath,
    recharge: "per_session",
  });
  const verdict = "valdris_the_scales_verdict";
  expect(
    catalog.find((god) => god.god_id === "valdris")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: verdict,
    status: "active",
    resolution: "engine",
    implementation_id: verdict,
    recharge: "per_session",
  });
  const unravel = "zhael_unravel_fate";
  expect(
    catalog.find((god) => god.god_id === "zhael")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: unravel,
    status: "active",
    resolution: "engine",
    implementation_id: unravel,
    recharge: "per_session",
    effect:
      "Once per session, at a round boundary before declarations, undo the entire last round. Damage reversed, positions restored, resources returned. One round unhappens and everyone declares again. Generates 8 Resonance on the user regardless of caster status",
  });
  const ward = "mortaen_death_ward";
  expect(
    catalog.find((god) => god.god_id === "mortaen")?.layer_3_tier_abilities.acknowledged,
  ).toMatchObject({
    id: ward,
    status: "active",
    resolution: "engine",
    implementation_id: ward,
    recharge: "long_rest",
  });
  const embrace = "orenthel_dawns_embrace";
  expect(
    catalog.find((god) => god.god_id === "orenthel")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: embrace,
    status: "active",
    resolution: "engine",
    implementation_id: embrace,
    recharge: "per_session",
  });
  const echo = "veythar_wellspring_echo";
  expect(
    catalog.find((god) => god.god_id === "veythar")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: echo,
    status: "active",
    resolution: "engine",
    implementation_id: echo,
    recharge: "per_session",
  });
  const blessing = "aelora_craft_blessing";
  expect(
    catalog.find((god) => god.god_id === "aelora")?.layer_3_tier_abilities.acknowledged,
  ).toMatchObject({
    id: blessing,
    status: "active",
    resolution: "engine",
    implementation_id: blessing,
    recharge: "always",
  });
  const season = "thyra_seasonal_attunement";
  expect(
    catalog.find((god) => god.god_id === "thyra")?.layer_3_tier_abilities.acknowledged,
  ).toMatchObject({
    id: season,
    status: "active",
    resolution: "engine",
    implementation_id: season,
    recharge: "always",
  });
  passives.add(season);
  const hearthfire = "aelora_hearthfire";
  expect(
    catalog.find((god) => god.god_id === "aelora")?.layer_3_tier_abilities.exalted,
  ).toMatchObject({
    id: hearthfire,
    status: "active",
    resolution: "engine",
    implementation_id: hearthfire,
    recharge: "per_session",
  });
  const engine = new Set([
    hearthfire,
    blessing,
    "zhael_lucky",
    battleCry,
    judgment,
    surge,
    shield,
    mark,
    veilstep,
    gateway,
    walk,
    wrath,
    thornwall,
    verdict,
    unravel,
    ward,
    embrace,
    echo,
    ...passives,
  ]);
  expect(
    new Set(
      abilities.filter((a) => a.status === "active" && a.resolution === "engine").map((a) => a.id),
    ),
  ).toEqual(engine);
  const pending = abilities.filter((a) => !narrated.has(a.id) && !engine.has(a.id));
  expect(pending).toEqual([]);
  for (const ability of abilities.filter((a) => passives.has(a.id))) {
    expect([ability.recharge, ability.implementation_id]).toEqual(["always", ability.id]);
  }
  const cry = abilities.find((a) => a.id === battleCry);
  expect([cry?.recharge, cry?.implementation_id]).toEqual(["long_rest", battleCry]);
  const worthyFoe = abilities.find((a) => a.id === judgment);
  expect([worthyFoe?.recharge, worthyFoe?.implementation_id]).toEqual(["per_session", judgment]);
  for (const ability of pending)
    expect([ability.status, ability.resolution]).toEqual(["pending", "engine"]);
});

test("Syrath's Shadow Veil duration and strike are registered for rogue, spy and whisper", () => {
  const matrix = catalog.find((god) => god.god_id === "syrath")?.layer_4_synergy_matrix;
  for (const archetype of ["rogue", "spy", "whisper"] as const) {
    expect(matrix?.[archetype]?.clauses).toEqual([
      {
        effect: "Shadow Veil extends to 2 rounds.",
        status: "active",
        resolution: "engine",
        implementation_id: "syrath_two_round_veil",
      },
      {
        effect:
          archetype === "rogue"
            ? "Invisible Sneak Attack +1d6"
            : "Weapon attacks from Shadow Veil deal +1d6",
        status: "active",
        resolution: "engine",
        implementation_id: "syrath_veiled_strike",
      },
    ]);
  }
});

test("Orenthel's Cleansing Touch is registered for druids and beastcallers", () => {
  const matrix = catalog.find((god) => god.god_id === "orenthel")?.layer_4_synergy_matrix;
  for (const archetype of ["druid", "beastcaller"] as const) {
    expect(matrix?.[archetype]).toEqual({
      type: "unexpected",
      name: "Cleansing Touch",
      clauses: [
        {
          effect:
            "Healing Touch also removes 1 Resonance from target. Active party Resonance management",
          status: "active",
          resolution: "engine",
          implementation_id: "orenthel_cleansing_touch",
        },
      ],
    });
  }
});

test("Nythera's Unmoored Step is active for skirmishers and rogues", () => {
  const nythera = catalog.find((god) => god.god_id === "nythera")!;
  for (const archetype of ["skirmisher", "rogue"]) {
    expect(nythera.layer_4_synergy_matrix[archetype]).toEqual({
      name: "Unmoored Step",
      type: "unexpected",
      clauses: [
        {
          effect:
            "Once per encounter, one of your moves, up to your normal movement, provokes no opportunity attacks",
          status: "active",
          resolution: "engine",
          implementation_id: "nythera_tidal_step",
        },
      ],
    });
  }
});

test("Veythar's Arcane Revelation grants clerics Arcana training", () => {
  const veythar = catalog.find((god) => god.god_id === "veythar");
  expect(veythar?.layer_4_synergy_matrix.cleric?.clauses).toEqual([
    {
      effect: "Arcana as bonus starting skill.",
      status: "active",
      resolution: "engine",
      implementation_id: "veythar_arcane_revelation",
    },
    {
      effect: "Divine magic auto-identifies magical effects (no check)",
      status: "active",
      resolution: "narrated",
    },
  ]);
});

test("Orenthel's Restoring Song enables Song of Rest and Inspire healing", () => {
  const orenthel = catalog.find((god) => god.god_id === "orenthel");
  expect(orenthel?.layer_4_synergy_matrix.bard).toEqual({
    type: "divine",
    name: "Restoring Song",
    clauses: [
      {
        effect: "Song of Rest +1d6 HP.",
        status: "active",
        resolution: "engine",
        implementation_id: "orenthel_song_of_rest",
      },
      {
        effect: "Inspire dice can heal instead of buffing rolls",
        status: "active",
        resolution: "engine",
        implementation_id: "orenthel_inspire_heal",
      },
    ],
  });
});
