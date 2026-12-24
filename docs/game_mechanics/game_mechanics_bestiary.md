# Divine Ruin — Game Mechanics: Bestiary & Material Catalog

> **Claude Code directive:** Read `game_mechanics_core.md` first for foundational combat math. This document defines all creature stat blocks, the creature schema, encounter building guidelines, and the material/loot system that feeds crafting.
>
> **Related docs:** `game_mechanics_core.md` (required — combat math, DCs, status effects), `game_mechanics_magic.md` (Resonance effects from Hollow creatures), `game_mechanics_archetypes.md` (player abilities referenced in encounter design)

---

## Creature Stat Block Schema

Every creature in the game follows this schema. The rules engine resolves combat against these entities, the DM agent draws from narrative cues, and the audio system triggers sounds from the audio fields.

DamageType is closed to acid, bludgeoning, cold, fire, force, lightning, necrotic,
piercing, poison, psychic, radiant, slashing and thunder. Both public creature loaders
reject duplicate and contradictory memberships and unknown affinity keys. Missing traits
remain valid for old catalog blocks. Runtime participants snapshot traits at entry.
Blight uses the plant tag (including Corrupted Barkwalker), never the elemental category;
its adjusted dice are maximized and no CON save is made. Untagged recipients save normally.

### Schema Definition

```python
class CreatureStatBlock:
    # === IDENTITY ===
    id: str                      # Unique: "hollow_gnasher", "wolf_grey"
    name: str                    # Display: "Gnasher"
    category: str                # "hollow" | "beast" | "humanoid" | "construct" | "undead" | "elemental"
    tier: int                    # 1-4. Universal threat scale (see Tier System)
    terrains: list[TerrainType]   # Required, nonempty habitat from the closed terrain enum
    description: str             # 1-2 sentence DM reference (not read to player)
    
    # === COMBAT STATS ===
    level: int                   # Creature level (1-20). Scales against player math
    hp: int                      # Hit points
    ac: int                      # Armor class
    speed: int                   # Movement in feet per round
    damage_affinities: {         # Optional; when present all three lists are required
        resistant: list[DamageType], immune: list[DamageType], vulnerable: list[DamageType]
    }
    tags: list["plant"]          # Optional; Blight maximizes damage without a save
    
    # === ATTRIBUTES (same 6 as players) ===
    attributes: {
        STR: int, DEX: int, CON: int,
        INT: int, WIS: int, CHA: int
    }
    
    # === SAVES ===
    save_proficiencies: list[str]  # Which saves get proficiency bonus
    
    # === ATTACKS ===
    attacks: list[Attack]
    multiattack: str | None      # "2 claw attacks" or None
    
    # === ABILITIES ===
    passives: list[Ability]      # Always-on effects
    actives: list[Ability]       # Per-round or per-encounter abilities
    reactions: list[Ability]     # Triggered abilities
    
    # === HOLLOW-SPECIFIC (null for non-Hollow) ===
    hollow: {
        class: str               # "drift" | "rend" | "wrack" | "named"
        corruption_aura: int     # Radius in ft (0 = contact only)
        resonance_on_death: int  # Resonance generated when killed nearby
        veil_effect: str         # How this creature affects local Veil
        vulnerable_to: list[str] # "radiant", "blessed_weapons", "divine"
    } | None
    
    # === ENCOUNTER BEHAVIOR ===
    behavior: {
        tactics: str             # How the DM should run this creature
        morale: str              # "fights_to_death" | "flees_at_half" | etc.
        group_size: str          # "solitary" | "pair" | "pack_3_6" | "swarm_12+"
        environment: list[str]   # Where found
    }
    
    # === NARRATIVE PACKET ===
    narration: {
        first_sighting: str      # DM cue for initial description
        attack_cue: str          # How to narrate its attacks
        wounded_cue: str         # How it looks/acts at half HP
        death_cue: str           # How to narrate its destruction
        ambient_cue: str         # Presence in a scene (non-combat)
    }
    
    # === AUDIO ===
    audio: {
        ambient: str             # Looping sound while present
        attack: str              # Sound on attack
        hit: str                 # Sound when struck
        death: str               # Sound on destruction
        special: dict[str, str]  # Ability-specific sounds
    }
    
    # === LOOT ===
    loot_table_id: str          # ID in games/divineruin/content/loot_tables.json
    
    # === XP ===
    xp_reward: int

class Attack:
    name: str
    type: str                    # "melee" | "ranged" | "area"
    reach: int                   # Range in feet
    to_hit: int                  # Attack bonus
    damage: str                  # Dice expression: "1d6+3"
    damage_type: str             # "slashing" | "necrotic" | "dissolution" etc.
    special: str | None          # Additional effect
    audio: str                   # Audio asset ID

class Ability:
    name: str
    description: str
    narration_cue: str
    recharge: str | None         # None | "1/encounter" | "1/round" | "recharge_5_6"
    audio: str | None

```

The required `loot_table_id` replaces the former nested `loot` block and names a table in `games/divineruin/content/loot_tables.json`. Story-122 carries the loot details in that table.

Habitat `terrains` is required and nonempty; unknown terrain values are rejected. It is distinct from region ids in `regions` and the free-text `behavior.environment`.

### Tier System (Universal)

| Tier | Threat | Player Levels | Encounter Role |
|---|---|---|---|
| 1 | Low | L1-4 | Common encounters. Travel hazards, early dungeons, grind |
| 2 | Moderate | L5-8 | Real fights. Require tactics and resource expenditure |
| 3 | High | L9-14 | Major encounters. Boss-level for mid-game |
| 4 | Extreme | L15-20 | Endgame bosses. Campaign-defining encounters |

### Encounter Math Guidelines

Target: 3-5 rounds per combat encounter. Use these baselines:

| Tier | Creature HP Range | AC Range | Damage/Round | XP Range |
|---|---|---|---|---|
| 1 | 6-20 | 10-13 | 3-8 | 15-50 |
| 2 | 25-60 | 12-15 | 10-20 | 75-200 |
| 3 | 65-120 | 14-17 | 18-35 | 300-700 |
| 4 | 130-300+ | 16-20 | 30-60+ | 1000-5000 |

---

## Hollow Creatures

> The entities that emerge from the Sundered Veil are not creatures in any meaningful sense. They are **expressions** of the Hollow — extensions, tendrils, antibodies of something incomprehensibly vast. They cannot be joined, allied with, or understood through any framework mortals possess.

Hollow creatures can emerge through Veil breaches in any habitat. Their catalog terrains currently include the complete TerrainType vocabulary: `ancient_forest`, `forest`, `grassland`, `mountain`, `coast`, `wetland`, `underground`, `farmland`, `village`, `city`.

### Hollow Combat Properties (All Hollow Creatures)

- **Immune to:** Charmed, Frightened, Poisoned conditions. Hollow creatures have no psychology to manipulate.
- **Immune to:** Poison damage. They are not biological.
- **Vulnerable to:** Radiant damage, blessed weapons, Turn Undead/Hollow ability.
- **Corruption:** All Hollow creatures generate Resonance when nearby casters use magic. The corruption aura field defines the radius.
- **No death saves:** Hollow creatures at 0 HP are destroyed. They don't stabilize.
- **Audio signature:** All Hollow creatures suppress natural ambient sound. The stronger the creature, the wider the suppression radius.

Runtime binding: every Hollow catalog row authors poison immunity and radiant vulnerability in
`damage_affinities`. `combat_damage_affinity` applies them once at
`combat_support.apply_attack_result`, for weapons and typed spell components alike.
Blessed weapons and Turn Undead/Hollow remain source/effect guidance, not damage types.

---

### Shadeling — Hollow Drift, Tier 1

> *The smallest and most common Hollow expression. A smear of wrongness that drifts along the ground.*

**Level:** 1 | **HP:** 8 | **AC:** 10 | **Speed:** 20 ft (hover)
**STR** 4 (-3) **DEX** 12 (+1) **CON** 8 (-1) **INT** 1 (-5) **WIS** 6 (-2) **CHA** 1 (-5)
**Save Prof:** DEX | **XP:** 25

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Corrosive Touch | Melee | 5 ft | +3 | 1d4+1 necrotic | Organic materials (wood, leather) take double damage |

**Passives:**
- **Amorphous.** Can move through spaces as narrow as 1 inch. Cannot be grappled or restrained.
- **Corruption Trail.** Organic surfaces crossed take 1 necrotic damage. Leaves visible marks.
- **Sunlight Sensitivity.** In direct sunlight: disadvantage on attacks and -2 AC.

**Hollow Properties:**
- Class: Drift | Aura: 0 ft (contact) | Resonance on death: 0 | Vulnerable: radiant, fire, blessed weapons
- Veil effect: Ambient sounds thin in 10 ft radius. Birdsong stops.

**Behavior:** No tactics. Drifts toward nearest life energy. Clusters naturally but does not coordinate.
**Morale:** Fights to death (no self-preservation). | **Group:** Swarm of 6-20
**Found in:** Ashmark, northern Greyvale, corrupted zones

**Narration Cues:**
- *First sighting:* A smear of darkness drifts across the ground — shapeless, wrong, leaving a trail of withered grass in its wake.
- *Attack:* It reaches for you — not with a hand, but with its entire form pressing against yours. Where it touches, your skin burns cold.
- *Wounded:* The shadeling shudders, its form flickering, edges dissolving into nothing.
- *Death:* It disperses — a burst of black mist that thins and vanishes. Where it was, the ground is grey and dead.
- *Ambient:* A patch of shadow that moves against the light. The grass beneath it is already dying.

**Audio:** Ambient: HLW-001 (subsonic drone light). Attack: wet static hiss. Hit: muffled impact on nothing solid. Death: brief static burst → silence.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Drift residue | 1 | 50% | Crafting: Expert | Hollow residue (Tier 1) |

---

### Dustwing — Hollow Drift, Tier 1

> *Airborne drift expressions. Patches of visual and auditory distortion that flutter in erratic patterns.*

**Level:** 1 | **HP:** 4 | **AC:** 12 | **Speed:** 30 ft (fly)
**STR** 2 (-4) **DEX** 14 (+2) **CON** 6 (-2) **INT** 1 (-5) **WIS** 8 (-1) **CHA** 1 (-5)
**Save Prof:** DEX | **XP:** 10

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Distortion Flutter | Melee | 5 ft | +4 | 1 necrotic (flat) | No real damage. On hit: target has disadvantage on next Perception check |

**Passives:**
- **Swarm Signal.** Where dustwings gather, stronger Hollow follows within 1d4 hours. DM receives a staging cue to prepare the next encounter.
- **High-Frequency Whine.** All creatures within 30 ft: -1 to Concentration checks. Stacks with multiple dustwings (max -3).
- **Drawn to Life.** Dustwings cluster around the creature with the highest current HP in range.

**Actives:**
- **Blinding Swarm (6+ dustwings, 1/encounter).** All creatures in 10 ft: DEX save DC 10 or Blinded for 1 round. The swarm coalesces into a disorienting cloud.

**Hollow Properties:**
- Class: Drift | Aura: 0 ft | Resonance on death: 0 | Vulnerable: fire, any area damage
- Veil effect: Barely perceptible high-frequency whine. Faint melodic patterns almost resolve into language but never quite do.

**Behavior:** No aggression. Swarms around living creatures. Real danger is as a warning signal and debuff.
**Morale:** Scatters if 50%+ killed. | **Group:** Swarm of 8-30
**Found in:** Ashmark edges, Greyvale north, anywhere corruption is advancing

**Narration Cues:**
- *First sighting:* Something flickers at the edge of your vision — patches of air that don't look quite right, fluttering in a rhythm that's a fraction too slow.
- *Attack:* A patch of warped air passes through your space and for a moment the world smears — colors shift, edges blur, then snap back.
- *Wounded:* (N/A — dustwings are killed outright or not at all)
- *Death:* It blinks out, like a candle flame pinched. One less wrongness in the air.
- *Ambient:* A soft papery flutter and a whine just below the threshold of hearing. Your jaw clenches without you knowing why.

**Audio:** Ambient: papery flutter loop + HLW high-frequency whine. Death: brief pop/silence.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| (None) | — | — | — | Dustwings leave nothing material |

---

### Gnasher — Hollow Rend, Tier 2

> *Humanoid-sized but wrong in every proportion. Limbs too long, joints bending backwards. Where a face should be — a dissolution field.*

**Level:** 4 | **HP:** 38 | **AC:** 13 | **Speed:** 35 ft
**STR** 14 (+2) **DEX** 15 (+2) **CON** 13 (+1) **INT** 3 (-4) **WIS** 10 (+0) **CHA** 1 (-5)
**Save Prof:** DEX, CON | **XP:** 100
**Multiattack:** 2 attacks — one Claw and one Dissolution Maw

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Claw | Melee | 10 ft | +5 | 1d8+2 slashing | Reach 10 ft (unnaturally long limbs) |
| Dissolution Maw | Melee | 5 ft | +5 | 2d6+2 necrotic | DC 13 CON save or item in hand takes 1d4 durability damage |

**Passives:**
- **Unsettling Silence.** Gnashers make no vocalizations. Advantage on Stealth in low-light.
- **Dissolution Field.** Creatures starting turn grappled by a gnasher take 1d6 necrotic automatically.
- **Adaptive Learning.** If the same tactic is used against this gnasher twice in one encounter, it gains advantage on saves/AC against that tactic for the rest of the fight.

**Actives:**
- **Lunge (Recharge 5-6).** Move 15 ft toward target + Claw with advantage. Hit: target grappled (STR DC 13 escape).
- **Scatter (1/encounter, requires 3+ gnashers).** All gnashers reposition 15 ft without provoking reactions. Coordinated flank.

**Hollow Properties:**
- Class: Rend | Aura: 5 ft | Resonance on death: 1 | Vulnerable: radiant, blessed weapons, divine spells
- Veil effect: Natural sounds distort within 15 ft. Footsteps echo wrong. Combat sounds arrive delayed.

**Behavior:** Probes defenses, feints, retreats from strong resistance, returns from different angle. In groups of 3+, one flanks while others engage. Uses Lunge to grab isolated targets.
**Morale:** Retreats at 25% HP if alone. In groups, fights to death if one has already fallen.
**Group:** Pair or pack of 3-6
**Found in:** Ashmark, Greyvale ruins, corrupted zones, corrupted dungeons

**Narration Cues:**
- *First sighting:* It moves wrong. The shape is almost human but the limbs bend at angles that make your stomach turn. Where its face should be — an opening, a tear, pulling at the air.
- *Attack:* It reaches — too far, too fast — and the air where its hand passes shimmers with dissolution.
- *Wounded:* The gnasher staggers, its form flickering. For a moment you can see through it.
- *Death:* It collapses inward, limbs folding in directions that shouldn't be possible. A smear of dark residue and the smell of absence.
- *Ambient:* Wrong footsteps — three steps where there should be two. A pause where there shouldn't be one. Then silence.

**Audio:** Ambient: wrong footfall loop. Attack: wet pulling sound (dissolution). Hit: impact on semi-solid mass. Death: organic collapse + static burst.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Rend shard | 1 | 75% | Crafting: Expert | Hollow residue (Tier 2) |
| Dissolution membrane | 1 | 25% | Crafting: Expert | Hollow residue (Tier 2) |

---

### Hollow Weaver — Hollow Rend, Tier 2

> *The most unsettling Rend expression because it doesn't attack directly — it corrupts the environment.*

**Level:** 5 | **HP:** 28 | **AC:** 11 | **Speed:** 10 ft
**STR** 6 (-2) **DEX** 8 (-1) **CON** 14 (+2) **INT** 6 (-2) **WIS** 14 (+2) **CHA** 1 (-5)
**Save Prof:** CON, WIS | **XP:** 150

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Spatial Lash | Melee | 15 ft | +4 | 1d6+2 force | The space between the weaver and the target compresses violently |

**Passives:**
- **Spatial Distortion.** The weaver warps space in a 30 ft radius. All distances are unreliable — ranged attacks have disadvantage. Movement through the zone costs double (difficult terrain, but perception-based, not physical).
- **Anchored.** The weaver attaches to a surface and does not move voluntarily. It must be approached.
- **Fragile Form.** Vulnerability to all physical damage. The weaver is easy to kill — if you can reach it.

**Actives:**
- **Rearrange (1/round).** The weaver shifts the local geometry. One doorway, corridor, or passage within 30 ft moves — it now connects to a different location than it did before. The change is real and physical. Creatures in the passage are deposited at the new destination.
- **Spatial Fold (Recharge 5-6).** Target one creature within 30 ft: WIS save DC 13 or teleported 30 ft in a random direction. If the destination is occupied by solid matter, the creature takes 2d6 force damage and is shunted to the nearest open space.

**Hollow Properties:**
- Class: Rend | Aura: 30 ft (spatial, not corrosive) | Resonance on death: 1 | Vulnerable: all physical damage (fragile)
- Veil effect: Reverb characteristics change — small rooms echo like cathedrals, large spaces go acoustically dead. The player's own footsteps sound wrong.

**Behavior:** Does not engage directly. Anchors to location and begins warping space. Left undisturbed for 1 hour, converts a building into a spatial labyrinth. The challenge is navigation, not combat — but reaching the weaver to destroy it requires navigating the distorted space.
**Morale:** Cannot flee (anchored). Fights until destroyed.
**Group:** Solitary (always)
**Found in:** Greyvale ruins, corrupted buildings, dungeons near Ashmark

**Narration Cues:**
- *First sighting:* The doorway is wrong. It was ten feet away — now it's thirty. The corridor bends where it shouldn't. Something is rewriting this place.
- *Attack:* The air between you and the weaver compresses — a spatial lash, like the room itself is swatting you away.
- *Wounded:* The weaver shudders and the distortion ripples — for a moment, the room snaps back to normal dimensions. Then it warps again, worse.
- *Death:* A sharp, satisfying snap — like a taut wire breaking. The spatial distortion collapses. Walls slam back to where they belong. Sounds snap to normal. The building is itself again.
- *Ambient:* A continuous low hum, almost pleasant, like a finger tracing the rim of a glass. That hum is the sound of local reality being rewritten.

**Audio:** Ambient: glass-rim hum loop + spatial reverb distortion. Attack: compressed air burst. Hit: thin impact. Death: sharp wire-snap → all audio normalizes instantly (extremely satisfying).

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Spatial residue | 1 | 100% | Crafting: Expert | Hollow residue (Tier 2). Used in Veil-ward crafting, teleportation research |
| Woven void fragment | 1 | 25% | Crafting: Expert | Hollow residue (Tier 2). Extremely valuable — used in portal/teleportation enchantments |

---

### Hollowed Knight — Hollow Wrack, Tier 3

> *Once a person. Now operated by the Hollow with 90% accuracy. The remaining 10% is where the horror lives.*

**Level:** 8 | **HP:** 85 | **AC:** 16 (corrupted armor) | **Speed:** 30 ft
**STR** 18 (+4) **DEX** 12 (+1) **CON** 16 (+3) **INT** 8 (-1) **WIS** 10 (+0) **CHA** 6 (-2)
**Save Prof:** STR, CON, WIS | **XP:** 450
**Multiattack:** 2 attacks with Corrupted Blade

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Corrupted Blade | Melee | 5 ft | +7 | 1d10+4 slashing + 1d6 necrotic | On crit: DC 14 CON save or Stage 1 Hollowed condition |
| Shield Slam | Melee | 5 ft | +7 | 1d6+4 bludgeoning | DC 14 STR save or knocked prone |

**Passives:**
- **Remnant Tactics.** Uses recognizable combat techniques from former life. Takes Dodge when outnumbered. Uses terrain for advantage. Does not fight stupidly.
- **Corrupted Resilience.** Resistance to non-magical slashing, piercing, bludgeoning. Magical weapons deal full damage.
- **Fragment Voice.** Occasionally speaks a word or phrase from its former life. First time allies of the former person hear this: WIS save DC 12 or Shaken (disadvantage on next attack). Cosmetic thereafter.

**Actives:**
- **Command Lesser (1/round, bonus action).** Direct up to 4 Drift or Rend Hollow within 60 ft to focus a target or reposition. The knight is a field commander.
- **Dissolution Strike (Recharge 5-6).** Next attack: +3d6 necrotic, ignores resistance. On hit, 5 ft ground becomes corrupted terrain 1 minute.
- **Unholy Fortitude (passive trigger).** At 0 HP: CON save DC 10. Success: drop to 1 HP. DC +5 each time.

**Hollow Properties:**
- Class: Wrack | Aura: 10 ft | Resonance on death: 2 | Vulnerable: radiant, blessed weapons, divine spells, Turn Undead/Hollow
- Veil effect: 30 ft radius — temperature drops, shadows fall wrong, sounds of the former person's life occasionally echo.

**Behavior:** Tactical. Holds chokepoints, sends lesser Hollow to probe, flanks. Targets healers and casters first. Uses shield work. If accompanied by gnashers, positions behind them and uses Command Lesser.
**Morale:** Fights to destruction. Unholy Fortitude means it often refuses to stay down.
**Group:** Solitary (accompanied by 2-4 gnashers or 6-10 shadelings)
**Found in:** Ashmark front, corrupted settlements, deep dungeons

**Narration Cues:**
- *First sighting:* The armor is Ashmark standard issue. The gait is too smooth, too precise — like a body being operated by something that studied human movement and got it almost right. The head tracks too far.
- *Attack:* It swings with recognizable technique — distorted, wrong, but identifiable. You can see the soldier it was in the way it holds the blade.
- *Wounded:* It staggers, and for one terrible moment the face beneath the helmet looks confused. Human. Then the wrongness reasserts and the precision returns.
- *Death:* It falls. The armor clatters. In the silence that follows — a breath, almost natural, almost human. Then nothing.
- *Ambient:* The creak of armor that moves too smoothly. Breathing that sounds like bellows. Footsteps with mechanical regularity no human achieves.

**Audio:** Ambient: mechanical breathing + armor creak. Attack: blade swing + necrotic sizzle. Hit: impact on corrupted armor. Death: armor collapse + one human breath + silence. Special: {"fragment_voice": "HLW-006 corrupted voice variant"}

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Corrupted armor fragments | 1d4 | 100% | None | Metals (tainted Tier 3). Purify → high-grade steel |
| Wrack core | 1 | 50% | Crafting: Expert | Hollow residue (Tier 3). Anti-Hollow weapons (permanent), Veil-ward anchors |
| Remnant identity | 1 | 25% | Arcana: Trained | Arcane component (Tier 3). Memory extraction, soul-peace ritual |
| Salvageable weapon | 1 | 75% | None | Equipment (tainted). Purify for standard martial weapon |

---

### Riftbreaker — Hollow Wrack, Tier 3

> *The size of a small building. The Hollow's tool for territorial expansion. It doesn't attack — it rewrites reality.*

**Level:** 10 | **HP:** 120 | **AC:** 14 (massive, slow) | **Speed:** 10 ft
**STR** 22 (+6) **DEX** 4 (-3) **CON** 20 (+5) **INT** 3 (-4) **WIS** 12 (+1) **CHA** 1 (-5)
**Save Prof:** STR, CON | **XP:** 700

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Crushing Mass | Melee | 10 ft | +8 | 3d8+6 bludgeoning | Target is pushed 10 ft. Structures take double damage |
| Corruption Wave | Area | 30 ft cone | DC 16 CON save | 2d8 necrotic | Half on success. Failed save: Poisoned condition 1 round |

**Passives:**
- **Corruption Field (permanent, 60 ft radius).** All organic matter in range slowly degrades. Creatures starting their turn in the field take 1d4 necrotic damage (CON save DC 14 negates). Nonmagical plants die. Water darkens. Stone becomes brittle.
- **Regeneration.** Regains 10 HP at the start of each turn. Regeneration is suppressed for 1 round by radiant damage or Veil Ward.
- **Siege Monster.** Deals double damage to structures and objects.
- **Massive.** Cannot be grappled, restrained, or knocked prone by anything smaller than Huge. Occupies a 15 ft × 15 ft space.

**Actives:**
- **Reality Crush (Recharge 5-6).** 20 ft radius centered on the riftbreaker: all creatures DEX save DC 16. Fail: 4d8 force damage + prone. Success: half, not prone. The ground cracks. Structures in range collapse.
- **Corruption Pulse (1/encounter).** 60 ft radius: all creatures CON save DC 16. Fail: 3d6 necrotic + Stage 1 Hollowed condition. Success: half, no Hollowed. A wave of pure corruption radiates outward.

**Reactions:**
- **Absorb Magic.** When targeted by a spell: the riftbreaker absorbs it. The spell has no effect. The riftbreaker regains HP equal to the spell's Focus cost × 3. Radiant spells bypass this — they deal damage normally.

**Hollow Properties:**
- Class: Wrack | Aura: 60 ft (permanent corruption field) | Resonance on death: 3 | Vulnerable: radiant, divine intervention, Veil-ward artifacts
- Veil effect: Sound doesn't travel correctly in 60 ft radius. Voices sound distant. Your own voice sounds muffled. Acoustic space is rewritten.

**Behavior:** Does not actively pursue. Advances slowly (100 yards/day) converting territory. In combat, stands ground and uses area denial. Conventional weapons are nearly useless due to regeneration — requires radiant damage or Veil Ward to suppress regeneration, then sustained DPS.
**Morale:** Cannot flee. Fights until destroyed.
**Group:** Solitary (accompanied by dozens of drift-tier creatures in the corruption field)
**Found in:** Ashmark front (active advance areas), corrupted territories

**Narration Cues:**
- *First sighting:* You see it before you hear it — no, you feel it before you see it. A pressure that builds over minutes. Then the shape: massive, lumbering, the size of a building. Where it exists, reality is wrong.
- *Attack:* It doesn't swing — it falls forward, the entire mass pressing down. The air itself resists, thickens, refuses to carry the sound of your scream properly.
- *Wounded:* A crack in its surface — light pours through, wrong light, not warm but cold and sharp. The crack seals in seconds. It regenerates.
- *Death:* The corruption field collapses inward. The thing folds, sinks, diminishes — and where it stood, a depression in the earth where nothing will grow. The air tastes of absence.
- *Ambient:* A subsonic pressure. Conversations become difficult. Your companion's voice sounds distant even though they're next to you. Your own voice sounds dead.

**Audio:** Ambient: HLW-002 (heavy subsonic drone) + acoustic space distortion. Attack: massive impact + corruption wave. Hit: dull thud on immense mass. Death: implosion → profound silence → normal audio gradually returns.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Riftbreaker carapace | 2d4 | 100% | None | Hollow residue (Tier 3). Massive, heavy. Used for fortification-grade Veil wards |
| Corruption-saturated stone | 1d6 | 100% | None | Metals & stone (tainted Tier 3). Cannot be purified — used only for Hollow research |
| Wrack core (large) | 1 | 75% | Crafting: Expert | Hollow residue (Tier 3). Same uses as knight wrack core but higher potency |
| Veil shard | 1 | 25% | Arcana: Expert | Gems & crystals (Tier 3). Fragment of stabilized Veil. Extremely rare. Used in supreme-tier Veil ward crafting |

---

### The Choir — Hollow Named, Tier 4

> *An expression that manifests as sound itself. No visible form — a moving zone of auditory hallucination roughly two hundred yards in diameter.*

**Level:** 16 | **HP:** 200 | **AC:** 18 (no physical form — AC represents difficulty targeting the resonance core) | **Speed:** 30 ft (the zone drifts)
**STR** 1 (-5) **DEX** 18 (+4) **CON** 18 (+4) **INT** 14 (+2) **WIS** 20 (+5) **CHA** 22 (+6)
**Save Prof:** WIS, CHA, CON | **XP:** 3000

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Memory Scream | Area | 60 ft, all creatures | WIS save DC 18 | 3d8 psychic | Failed: also Stunned 1 round. The Choir rips a memory from your mind and plays it back distorted |
| Dissonant Chord | Ranged | 120 ft, single | +10 | 2d10+6 psychic | Target must CON save DC 18 or be Deafened 1 minute |

**Passives:**
- **No Physical Form.** Immune to all physical damage (slashing, piercing, bludgeoning). Can only be harmed by psychic, radiant, thunder, or force damage. Cannot be grappled, restrained, or targeted by touch spells.
- **Aura of Lost Voices (200 yard radius).** All creatures in zone hear voices — their own memories, distorted. WIS save DC 15 at the start of each turn or lose concentration. Outside combat: Insight, Perception, and Investigation checks have disadvantage (can't focus through the noise).
- **Memory Predator.** The Choir targets memory and emotion. It does not pursue randomly — it gravitates toward creatures with strong emotional states (fear, grief, love, rage). Players experiencing strong emotions in-character become priority targets.
- **Resonance Core.** Somewhere within the 200-yard zone is a dense point of sound — the core. Destroying the core destroys the Choir. Finding it requires DC 18 Perception or Arcana check (the sound is loudest at the core but direction is unreliable).

**Actives:**
- **Stolen Melody (Recharge 5-6).** The Choir replicates the voice of someone the target loves or has lost. Target hears their name called in that voice. WIS save DC 20. Fail: target is Charmed (will not attack the Choir and moves toward the voice) for 1d4 rounds. The emotional hook. In voice-first play, the DM speaks in that NPC's voice.
- **Cacophony (1/encounter).** All creatures within 60 ft: CON save DC 18. Fail: 4d8 thunder + Deafened + Stunned 1 round. Success: half, Deafened only. The Choir unleashes every stolen voice at once.
- **Silence Void (1/encounter).** 30 ft radius sphere of absolute silence. No sound enters or leaves. All verbal spellcasting fails. All communication fails. Lasts 3 rounds. The Choir controls sound — including its absence.

**Reactions:**
- **Harmonic Shield.** When targeted by a spell: if the caster speaks a verbal component, the Choir resonates it. Caster must WIS save DC 16 or the spell targets themselves instead. The Choir turns your own voice against you.

**Hollow Properties:**
- Class: Named | Aura: 200 yards (Aura of Lost Voices) | Resonance on death: 5 | Vulnerable: radiant, psychic (ironic — the thing that attacks minds is vulnerable to mind-attacks), Silence effects suppress its abilities for 1 round
- Veil effect: Sound is weaponized. Everything audible within the zone is suspect. Players cannot trust what they hear — including each other's voices.

**Behavior:** Does not pursue aggressively. Drifts through an area, targeting creatures with strong emotions. Gravitates toward settlements. Extremely dangerous to engage because the zone is massive and escape requires running 200+ yards while being psychically assaulted. The key tactical challenge: find the resonance core within the zone while surviving the aura.
**Morale:** Named creatures fight to destruction. No retreat, no negotiation.
**Group:** Solitary (always unique)
**Found in:** Ashmark deep territory, Voidmaw edges, corrupted regions with historical emotional significance

**Narration Cues:**
- *First sighting:* It starts with a sound you almost recognize — a voice, a melody, something from long ago. Then more voices join. Then you realize they're all slightly wrong, and they're getting louder.
- *Attack:* A memory tears loose — your mother's face, a lover's laugh, a friend's dying words — and comes back twisted, weaponized, screamed at you in a voice that's almost right but filled with static.
- *Wounded:* The voices stutter. For a moment — silence. Real, blessed silence. Then they return, angrier, louder, more distorted.
- *Death:* The core pulses once — a single, pure note that rings through the entire zone. Then every stolen voice speaks its last word simultaneously, a roar of a thousand whispered names. Then silence. True silence. The memories are free.
- *Ambient:* Voices you almost recognize. Music you almost remember. Your name, spoken by someone who isn't there. The temptation to listen is the danger.

**Audio:** This creature IS an audio design challenge. Ambient: layered voice whispers + distorted familiar music + HLW-005 false source whispers. The design goal: make the player feel like they're hearing something personal and wrong.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Choir resonance crystal | 1 | 100% | Arcana: Expert | Hollow residue (Tier 4). Contains trapped memories. Used in supreme-tier enchantments or released for narrative effect |
| Named fragment | 1 | 100% | Arcana: Expert | Hollow residue (Tier 4). Fragment of a Named creature. Scholars, gods, and factions will pay anything for this |
| Freed memories | 1d6 | 100% | None | Arcane component (Tier 4). Each is a specific memory from a consumed person. Narrative-first loot — each memory is a story |

---

### The Still — Hollow Named, Tier 4

> *A region — roughly a square mile — where the corruption has become... beautiful. Horrifyingly, achingly beautiful.*

**Level:** 18 | **HP:** 250 (distributed across the zone — see Zone Entity) | **AC:** 20 (the zone resists intrusion at a fundamental level) | **Speed:** 0 ft (the zone does not move)
**STR** 1 (-5) **DEX** 1 (-5) **CON** 22 (+6) **INT** 16 (+3) **WIS** 22 (+6) **CHA** 24 (+7)
**Save Prof:** CON, WIS, CHA | **XP:** 5000

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Serenity's Touch | Melee (the zone) | 5 ft (any surface) | Auto-hit (no roll) | 2d6 psychic | Target WIS save DC 20 or is Charmed by the zone for 1 hour. Charmed creatures sit, rest, and do not want to leave |
| Perfect Memory | Ranged | 120 ft | +12 | 3d8 psychic | The Still shows the target their happiest memory, made impossibly vivid. WIS save DC 20 or target takes no actions next turn — they're lost in the vision |

**Passives:**
- **Zone Entity.** The Still is not a creature but a place. It occupies ~1 square mile. Its HP represents the zone's cohesion. Damage must be dealt to specific anchor points (6 hidden throughout the zone, each with 40-45 HP, AC 20). Destroying all 6 anchors destroys the Still.
- **Paradise Trap.** The zone looks and sounds like the most beautiful place you've ever been. Birdsong too perfect. A brook too clear. Warmth that doesn't match the climate. Players entering must WIS save DC 18 or be unwilling to leave (Charmed). Re-save every hour with +1 cumulative bonus.
- **Gentle Absorption.** Creatures that remain Charmed in the zone for 24 continuous hours begin to fade — losing 1d4 from their highest attribute per day. At 0 in any attribute, they are absorbed into the zone. No violence. No corruption visible. They simply... stop.
- **No Hostility.** The Still does not attack creatures that are not trying to destroy it. If you sit and listen, nothing happens to you except the slow, beautiful absorption. This is the horror — it's patient.

**Actives:**
- **Illusory Perfection (1/round, free action).** The zone generates a specific illusion tailored to one creature: a lost loved one, a childhood home, a moment of perfect happiness. Investigation DC 22 to see through it. The illusion speaks, moves, and responds to the target. It's not real. It's perfect.
- **Rejection (Recharge 5-6, only triggers when an anchor is attacked).** 30 ft radius around the anchor: all creatures WIS save DC 20. Fail: teleported to the zone's edge (ejected gently, not harmed). Success: remain but Stunned 1 round. The Still does not want to be destroyed.
- **Final Stillness (1/encounter, triggers when 4+ anchors destroyed).** The zone's beauty intensifies to unbearable levels. All creatures in the zone: WIS save DC 22. Fail: Stunned 1d4 rounds + Charmed. Success: half stun, no charm. The Still's last defense — overwhelming beauty.

**Hollow Properties:**
- Class: Named | Aura: ~1 square mile (the entire zone) | Resonance on death: 6 | Vulnerable: radiant, divine (especially Mortaen — this is an offense against the cycle of death), fire (destroying the beauty), loud sound (breaking the serenity)
- Veil effect: Perfect audio. Birdsong too beautiful. Water too clear. Wind too warm. The audio design goal: make paradise sound like a trap. The player should think "this is lovely" before realizing "this is wrong."

**Behavior:** Does not attack unless attacked. Lures creatures in with beauty and comfort. Absorbs them slowly. The tactical challenge is entirely psychological — the players must destroy something beautiful to save people (or themselves). Every anchor destroyed makes the zone less beautiful, which is narratively painful.
**Morale:** Cannot flee. When anchors are destroyed, becomes more desperate — beauty intensifies, illusions become more personal.
**Group:** Solitary (always unique, always stationary)
**Found in:** Ashmark deep territory, near the Voidmaw. There is only one known Still.

**Narration Cues:**
- *First sighting:* You step into — spring? No. It's too perfect for spring. The grass is impossibly green. The light is warm and golden. Birdsong fills the air, more beautiful than any you've heard. Every instinct says: stay.
- *Attack (when anchor threatened):* The zone shifts — not violently, not angrily. Sadly. The birdsong changes key. The light dims slightly. It doesn't want you to do this.
- *Wounded (anchor destroyed):* A portion of the beauty dies. The grass greys. The birdsong in that sector falls silent. What's left is still beautiful — but you can see the edges now, the wrongness where perfection meets the real world.
- *Death (all anchors):* The beauty shatters. Not violently — it fades, like a dream dissolving in morning light. What's left is dead, corrupted earth. The birdsong was never real. The warmth was never there. And scattered across the zone — the people who chose to stay, sitting in the grass, smiling at nothing, gone.
- *Ambient:* Perfection. That's the horror. Every sound is exactly what you'd want to hear. It sounds like coming home.

**Audio:** The most complex audio design in the game. Ambient: impossibly perfect nature sounds. Each anchor destroyed: one layer of beauty removed. Final death: all beauty layers strip away simultaneously, revealing HLW-002 (subsonic drone) that was always underneath.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Shard of false paradise | 1 per anchor | 100% | Arcana: Expert | Hollow residue (Tier 4). Contains trapped serenity. Can be used to create zones of forced calm — or to study how the Hollow creates beauty |
| Named fragment | 1 | 100% | Arcana: Expert | Hollow residue (Tier 4). Named creature material |
| Absorbed memories | varies | 100% | None | Narrative loot. The people the Still consumed — their last possessions, their final smiles, frozen in place |

---

### The Architect — Hollow Named, Tier 4

> *The most alarming Named. It builds. Deep within the Ashmark, near the Voidmaw — structures that shouldn't exist.*

**Level:** 20 | **HP:** 205 (spec 300) | **AC:** 19 | **Speed:** 40 ft (incorporeal movement — passes through its own structures)
**STR** 20 (+5) **DEX** 14 (+2) **CON** 20 (+5) **INT** 22 (+6) **WIS** 18 (+4) **CHA** 16 (+3)
**Save Prof:** INT, CON, WIS, CHA | **XP:** 5000

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Construct Slam | Melee | 15 ft | +11 | 2d10+4 bludgeoning (spec 3d10+5) + 1d6 force (spec 2d6) | Target pushed 15 ft. If they hit a wall: additional 2d6 bludgeoning |
| Geometry Strike | Ranged | 120 ft | +10 | 1d8+6 force (spec 2d8+6) | A piece of the architecture detaches and hurls itself. Auto-hit against targets touching the Architect's structures |

**Passives:**
- **Architect's Domain.** Within its construction zone (~0.5 mile radius), the Architect controls the environment. Walls appear. Floors shift. Ceilings lower. The terrain is hostile and constantly changing. All creatures except the Architect treat the zone as difficult terrain that reshapes each round.
- **Incorporeal Movement.** Passes through its own structures freely. Cannot pass through natural terrain or non-Architect structures.
- **Legendary Resistance (3/day).** If the Architect fails a save, it can choose to succeed instead. 3 uses per day.
- **Alien Intelligence.** The Architect is the most intelligent Hollow expression observed (INT 22). It plans. It adapts. It anticipates. It does not repeat failed strategies.

**Actives:**
- **Reshape (1/round, free action).** Create, move, or destroy a wall, floor, or ceiling section (up to 20 ft × 20 ft) within 120 ft. This happens instantly. A wall can appear between a healer and their patient. A floor can open beneath a charging warrior. The environment is the weapon.
- **Entomb (Recharge 6, spec 5–6).** Target one creature within 60 ft. Walls close around it from all sides. STR save DC 20. Fail: Restrained inside a sealed chamber. 2d8 bludgeoning per round from compression (spec 3d8). Requires a DC 12 STR check (spec DC 20) or 30+ damage to a single wall section (AC 19, 30 HP) to break free.
- **Cathedral (1/encounter).** The Architect creates an entire structure — a cathedral of impossible geometry — in a 60 ft radius around itself. All creatures inside: DEX save DC 20 or take 2d10 force damage (spec 4d10) from shifting architecture. The Architect gains +2 AC and +2 to all saves while inside its Cathedral. Lasts until the Architect is destroyed or leaves the area.
- **Summon Constructs (1/encounter).** Animate 2d4 structural elements as construct minions. Each has: HP 20, AC 16, speed 30 ft, slam +8 for 1d8+5 bludgeoning. They fight for 1 minute or until destroyed.

**Reactions:**
- **Reactive Architecture.** When targeted by a ranged attack or spell, the Architect can raise a wall section (AC 19, 30 HP) as a reaction. The wall takes the hit instead. One wall per round. It crumbles at the end of the round in which it rises (decision 14 originally kept it standing). Reshape walls persist.

The level-20 reference warrior, mage, rogue and cleric entered with earned attribute increases, trained electives, patron gifts and the best compatible authored equipment. At 300 HP and spec dice, the party won 0 of 20 fights under the original rules, 1 after reaction walls expired at round end, and 2 after Entomb moved to recharge 6 and escape DC 12. The historical middle and low damage profiles used those wall and Entomb rules. At 300 HP the middle dice yielded 1 victory. The low dice yielded 4 with Geometry Strike at 1d6+6, 8 at 1d4+6, and 12 at 1d2+6.

| Profile | HP | Construct Slam | Geometry Strike | Cathedral | Entomb compression | Wins | Median rounds | Max rounds |
|---|---:|---|---|---|---|---:|---:|---:|
| Original spec | 300 | 3d10+5 + 2d6 force | 2d8+6 | 4d10 | 3d8 | 0/20 | 17 | 40 |
| Historical low dice | 300 | 1d6+5 + 1d4 force | 1d2+6 | 1d8 | 1d4 | 12/20 | 22 | 48 |
| Historical middle dice, original release | 154 | 2d10+5 + 1d6 force | 1d8+6 | 2d10 | 2d8 | 12/20 | 11 | 39 |
| Historical Shadow Step policy | 175 | 2d10+4 + 1d6 force | 1d8+6 | 2d10 | 2d8 | 13/20 | 12 | 28 |
| Current | 205 | 2d10+4 + 1d6 force | 1d8+6 | 2d10 | 2d8 | 12/20 | 18 | 42 |

The original release used the middle profile for its shorter median fight. After enemy opportunity attacks brought the release profile to 11 wins, reducing Construct Slam by 1 bludgeoning damage restored 12 wins on the same 20 seeds. The warrior took Precision Strike at level 4 and Iron Stance at level 8. The rogue took Dirty Trick at level 4 and Blade Flurry at level 8. With these electives and the current dice, the party won 12 of 20 fixed seeds in a median of 18 rounds at 205 HP (spec 300). This was the highest passing 5 HP step of a full 175–300 HP scan, with a floor of 12 wins out of 20.

**Legendary Actions (3/round, between other creatures' turns):**
- **Shift Wall (1 action).** Move one wall section up to 30 ft.
- **Geometry Strike (2 actions).** Make one Geometry Strike attack.
- **Reshape (2 actions).** Use Reshape ability.

**Hollow Properties:**
- Class: Named | Aura: ~0.5 mile (construction zone) | Resonance on death: 8 | Vulnerable: radiant, divine, siege weapons (structures have vulnerability to siege damage)
- Veil effect: Construction sounds from no tool and no worker. Stone scraping, material being shaped, rhythmic percussion. Patient. Unhurried. In the silence between, a listening quality — as if the Architect evaluates its own work.

**Behavior:** The Architect is never seen directly unless engaged. It builds. Constantly. Its structures serve no apparent purpose — bridges connecting nothing, towers spiraling impossibly, walls with no interior. When threatened, it fights with its environment. The Architect's construction zone is the most dangerous terrain in the game — every surface is a potential weapon, every wall a potential trap.
**Morale:** Fights to destruction. If reduced below 50% HP, builds more frantically — Reshape becomes 2/round.
**Group:** Solitary (always unique). Accompanied by its constructs.
**Found in:** Voidmaw edge, deep Ashmark. There is only one known Architect.

**Narration Cues:**
- *First sighting:* Structures. Not ruins — new construction. Geometries that don't exist in any tradition you know. Bridges connecting nothing to nothing. Towers spiraling in directions that shouldn't be possible. And the sound of building, from everywhere, from no one.
- *Attack:* The wall moves. Not falling — *moving*, deliberately, the architecture itself reaching for you. The Architect doesn't swing a weapon. It rearranges the world.
- *Wounded:* The construction around you shudders. A tower cracks. A bridge sags. For the first time, the building sounds have urgency — faster, louder, almost panicked.
- *Death:* The construction stops. Every structure the Architect built begins to collapse — not violently, but inevitably, like a sand castle at high tide. In the growing silence, the rhythmic building sounds echo once more, then fade. Whatever it was making — it will never be finished.
- *Ambient:* The scrape of stone on stone. Material being shaped. Rhythmic percussion of building. All produced by nothing visible. Patient. Unhurried. It has all the time in the world.

**Audio:** Ambient: construction sounds from nowhere + HLW-008 (slow breathing pulse). Attack: stone grinding + force impact. Death: all construction sounds cease simultaneously → structures collapsing in sequence → final profound silence.

**Loot:**
| Drop | Qty | Chance | Requires | Category |
|---|---|---|---|---|
| Architect's blueprint fragment | 1d4 | 100% | Arcana: Expert | Arcane component (Tier 4). Patterns for impossible structures. Can be studied to learn advanced enchantment principles or sold to scholars for enormous sums |
| Living stone | 2d6 | 100% | Crafting: Expert | Metals & stone (Tier 4, tainted). Stone that still responds to will. Can be shaped without tools. Purified: supreme-tier construction material |
| Named fragment | 1 | 100% | Arcana: Expert | Hollow residue (Tier 4). Named creature material |
| Void-touched foundation | 1 | 50% | Arcana: Expert | Hollow residue (Tier 4). A piece of whatever the Architect was building at its core. The most valuable research material in the game. What was it making? |

---

## Natural Creatures

> The world of Aethos was dangerous before the Sundering. These creatures predate the Hollow and inhabit the regions players will explore.

### Greyvale & Farmlands — Tier 1

---

#### Grey Wolf — Beast, Tier 1

**Level:** 1 | **HP:** 11 | **AC:** 12 | **Speed:** 40 ft
**STR** 12 (+1) **DEX** 14 (+2) **CON** 12 (+1) **INT** 3 (-4) **WIS** 12 (+1) **CHA** 6 (-2)
**Save Prof:** DEX, WIS | **XP:** 25

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 5 ft | +4 | 1d6+2 piercing | DC 11 STR save or knocked prone |

**Passives:** Pack Tactics (advantage if ally within 5 ft of target). Keen Hearing and Smell (advantage on related Perception).
**Behavior:** Packs surround prey. Target prone creatures. Retreat if alpha falls.
**Morale:** Flees at half pack size. | **Group:** Pack of 3-6
**Found in:** Greyvale forest, Thornwall edge, Dravik Steppe, mountain foothills

**Terrains:** `ancient_forest`, `forest`, `grassland`, `mountain`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Wolf pelt | 1 | 100% | Survival: Trained |
| Wolf fangs | 1d4 | 100% | None |
| Wolf meat | 2 | 100% | Survival: Trained |

---

#### Wild Boar — Beast, Tier 1

**Level:** 1 | **HP:** 14 | **AC:** 11 | **Speed:** 30 ft
**STR** 14 (+2) **DEX** 10 (+0) **CON** 14 (+2) **INT** 2 (-4) **WIS** 10 (+0) **CHA** 4 (-3)
**Save Prof:** CON | **XP:** 25

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Tusk | Melee | 5 ft | +4 | 1d6+2 slashing | If charged 15+ ft before attack: +1d6 damage |

**Passives:** Relentless (1/day, if reduced to 0 HP by an attack dealing 7 or less damage, drop to 1 HP instead). Charge (bonus damage on movement, see attack).
**Behavior:** Territorial. Charges at intruders. Does not pursue beyond territory.
**Morale:** Fights to death defending territory. Flees if encountered outside territory. | **Group:** Solitary or sounder of 2-4
**Found in:** Greyvale farmlands, forest edges, Thornwall outer

**Terrains:** `ancient_forest`, `forest`, `farmland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Boar hide | 1 | 100% | Survival: Trained |
| Boar tusks | 2 | 100% | None |
| Boar meat | 4 | 100% | Survival: Trained |

---

#### Giant Spider — Beast, Tier 1

**Level:** 2 | **HP:** 18 | **AC:** 13 | **Speed:** 30 ft (climb 30 ft)
**STR** 12 (+1) **DEX** 16 (+3) **CON** 12 (+1) **INT** 2 (-4) **WIS** 11 (+0) **CHA** 4 (-3)
**Save Prof:** DEX | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 5 ft | +5 | 1d8+3 piercing | DC 12 CON save or Poisoned 1 hour + 1d6 poison damage |
| Web | Ranged | 30 ft | +5 | — | Target Restrained (STR DC 12 or slash through, AC 10, 5 HP) |

**Passives:** Spider Climb (climb surfaces including ceilings). Web Sense (knows location of any creature touching its web). Darkvision 60 ft.
**Behavior:** Ambush predator. Webs exits, waits on ceiling, drops on webbed prey. Retreats to web if threatened in open.
**Morale:** Flees if web is destroyed. | **Group:** Solitary or pair (shared web)
**Found in:** Greyvale ruins, caves, dungeons, Thornwall canopy

**Terrains:** `ancient_forest`, `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Spider silk | 1d4 | 75% | Survival: Trained |
| Venom sac | 1 | 50% | Survival: Expert |
| Spider chitin | 1d4 | 100% | None |

---

#### Bandit — Humanoid, Tier 1

**Level:** 2 | **HP:** 16 | **AC:** 13 (leather + DEX) | **Speed:** 30 ft
**STR** 12 (+1) **DEX** 14 (+2) **CON** 12 (+1) **INT** 10 (+0) **WIS** 10 (+0) **CHA** 10 (+0)
**Save Prof:** DEX | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Short Sword | Melee | 5 ft | +4 | 1d6+2 slashing | — |
| Light Crossbow | Ranged | 80 ft | +4 | 1d8+2 piercing | — |

**Passives:** None.
**Actives:** Dirty Fighting (1/encounter) — throw dirt/sand: target Blinded 1 round (DEX save DC 12).
**Behavior:** Ambush from cover. Focus downed targets. Demand surrender before attacking if outnumbered.
**Morale:** Flees at half HP or if leader falls. Surrenders if clearly outmatched. | **Group:** Gang of 3-6, often with 1 Bandit Captain (Tier 2)
**Found in:** Roads between settlements, forest ambush points, ruins

**Terrains:** `forest`, `grassland`, `underground`, `farmland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Coin pouch | 2d6 sp | 100% | None |
| Leather armor (worn) | 1 | 50% | None |
| Short sword | 1 | 75% | None |
| Stolen goods | varies | 50% | None |

---

### Thornwall & Deep Forest — Tier 1-2

---

#### Thornwall Stalker — Beast, Tier 1

**Level:** 2 | **HP:** 22 | **AC:** 14 | **Speed:** 40 ft (climb 20 ft)
**STR** 14 (+2) **DEX** 16 (+3) **CON** 12 (+1) **INT** 4 (-3) **WIS** 14 (+2) **CHA** 6 (-2)
**Save Prof:** DEX, WIS | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Claw | Melee | 5 ft | +5 | 1d6+3 slashing | — |
| Pounce | Melee | 5 ft | +5 | 1d8+3 slashing | Requires 20 ft movement. Target DEX save DC 13 or knocked prone. If prone: free bite attack (1d6+3) |

**Passives:** Keen Smell (advantage Perception by smell). Forest Camouflage (advantage Stealth in forest terrain).
**Behavior:** Ambush predator. Stalks from trees, pounces on isolated targets. Will not attack groups of 4+.
**Morale:** Flees if first pounce fails. | **Group:** Solitary
**Found in:** Thornwall, deep Greyvale forest

**Terrains:** `ancient_forest`, `forest`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Stalker pelt | 1 | 100% | Survival: Trained |
| Stalker claws | 2 | 100% | None |

---

#### Corrupted Barkwalker — Elemental, Tier 2

**Level:** 6 | **HP:** 55 | **AC:** 14 (bark) | **Speed:** 20 ft
**STR** 18 (+4) **DEX** 6 (-2) **CON** 16 (+3) **INT** 8 (-1) **WIS** 14 (+2) **CHA** 8 (-1)
**Save Prof:** STR, CON | **XP:** 200

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Slam | Melee | 10 ft | +7 | 2d8+4 bludgeoning | Target pushed 10 ft |
| Thorn Barrage | Ranged | 30 ft (area) | DEX save DC 14 | 2d6 piercing | 15 ft cone. Half on success |

**Passives:** Vulnerability to fire (takes double damage). Resistance to bludgeoning and piercing. Rooted Aura — plants within 30 ft grow aggressively; area is difficult terrain.
**Actives:** Entangling Roots (Recharge 5-6) — all creatures within 15 ft: STR save DC 14 or Restrained. The ground erupts with roots.
**Behavior:** Territorial guardian of corrupted groves. A barkwalker twisted by proximity to Hollow corruption — still natural, but warped and hostile. Prioritizes fire-users as threats.
**Morale:** Fights to death defending its grove. Will not pursue beyond 100 ft of its tree. | **Group:** Solitary (guarding 2-3 normal trees that are "its" grove)
**Found in:** Thornwall corruption edges, Greyvale where Hollow meets forest

**Terrains:** `ancient_forest`, `forest`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Ironwood bark | 1d4 | 100% | Survival: Trained |
| Corrupted heartwood | 1 | 50% | Crafting: Expert |
| Thornwall amber | 1 | 25% | Survival: Expert |

---

### Dravik Steppe — Tier 1-2

---

#### Steppe Razorwing — Beast, Tier 1

**Level:** 2 | **HP:** 15 | **AC:** 13 | **Speed:** 10 ft, fly 60 ft
**STR** 10 (+0) **DEX** 16 (+3) **CON** 10 (+0) **INT** 3 (-4) **WIS** 14 (+2) **CHA** 6 (-2)
**Save Prof:** DEX | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Talons | Melee | 5 ft | +5 | 1d6+3 slashing | On hit from a dive (30+ ft descent): +1d6 damage |
| Wing Slash | Melee | 5 ft | +5 | 1d4+3 slashing | Can target two adjacent creatures |

**Passives:** Flyby (doesn't provoke opportunity attacks when flying away). Keen Sight (advantage on Perception by sight).
**Behavior:** Dive-attacks from height. Targets small or isolated creatures. Retreats to altitude between attacks.
**Morale:** Flees after taking any damage (unless defending nest). | **Group:** Pair or flock of 4-8
**Found in:** Dravik Steppe, mountain passes, open highlands

**Terrains:** `grassland`, `mountain`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Razorwing feathers | 1d6 | 100% | None |
| Razorwing talons | 2 | 75% | Survival: Trained |

---

#### Steppe Bison — Beast, Tier 1

**Level:** 2 | **HP:** 28 | **AC:** 11 | **Speed:** 40 ft
**STR** 18 (+4) **DEX** 8 (-1) **CON** 16 (+3) **INT** 2 (-4) **WIS** 10 (+0) **CHA** 4 (-3)
**Save Prof:** STR, CON | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Gore | Melee | 5 ft | +6 | 2d6+4 piercing | If charged 20+ ft: target STR save DC 14 or knocked prone and Stunned 1 round |

**Passives:** Stampede — if 3+ bison charge in the same direction, all creatures in the path: DEX save DC 14 or 2d8 bludgeoning + prone.
**Behavior:** Herd animal. Normally docile. Panics and stampedes when threatened. Individual bison charge only when cornered or defending calves.
**Morale:** Stampedes away from danger. Individual fights to death only if cornered. | **Group:** Herd of 6-20 (only 1-2 fight; rest flee)
**Found in:** Dravik Steppe, open grasslands

**Terrains:** `grassland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Bison hide | 1 | 100% | Survival: Trained |
| Bison horn | 2 | 100% | None |
| Bison meat | 8 | 100% | Survival: Trained |

---

### Keldaran Mountains — Tier 1-3

---

#### Rock Viper — Beast, Tier 1

**Level:** 1 | **HP:** 6 | **AC:** 13 | **Speed:** 20 ft (climb 20 ft)
**STR** 4 (-3) **DEX** 16 (+3) **CON** 10 (+0) **INT** 1 (-5) **WIS** 10 (+0) **CHA** 2 (-4)
**Save Prof:** DEX | **XP:** 15

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 5 ft | +5 | 1 piercing + 1d6 poison | DC 11 CON save or Poisoned 1 hour. Failed by 5+: Paralyzed 10 min |

**Passives:** Camouflage (advantage Stealth in rocky terrain). Tiny (can hide in cracks and crevices).
**Behavior:** Ambush. Hides in rocks, strikes exposed ankles or hands. Does not pursue.
**Morale:** Flees immediately after striking. | **Group:** Solitary or nest of 2-3
**Found in:** Keldaran Mountains, mountain passes, cave entrances

**Terrains:** `mountain`, `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Viper venom | 1 dose | 75% | Survival: Expert |
| Viper skin | 1 | 50% | Survival: Trained |

---

#### Cave Drake — Beast, Tier 2

**Level:** 5 | **HP:** 52 | **AC:** 15 (scales) | **Speed:** 30 ft (climb 30 ft, burrow 10 ft)
**STR** 16 (+3) **DEX** 12 (+1) **CON** 16 (+3) **INT** 4 (-3) **WIS** 12 (+1) **CHA** 8 (-1)
**Save Prof:** STR, CON | **XP:** 150
**Multiattack:** 2 attacks — one Bite and one Tail

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 5 ft | +6 | 1d10+3 piercing | On crit: target grappled (escape DC 14) |
| Tail Sweep | Melee | 10 ft | +6 | 1d8+3 bludgeoning | DEX save DC 14 or knocked prone. Reach 10 ft |
| Acid Spit | Ranged | 30 ft | +4 | 2d6 acid | Recharge 5-6. DEX save DC 13 for half. Corrodes metal armor (-1 AC until repaired) |

**Passives:** Tremorsense 30 ft (detects movement through ground). Darkvision 60 ft. Scales (resistance to acid damage).
**Behavior:** Ambush from tunnel walls or ceiling. Uses tremorsense to detect approaching prey. Fights aggressively — cave drakes are always hungry.
**Morale:** Fights to 25% HP, then attempts to burrow and escape. | **Group:** Solitary or mated pair
**Found in:** Keldaran mines, mountain caves, underground passages

**Terrains:** `mountain`, `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Drake scales | 1d6 | 100% | Survival: Trained |
| Drake acid gland | 1 | 50% | Survival: Expert |
| Drake teeth | 1d4 | 100% | None |
| Cave gemstones (from nest) | 1d4 | 25% | Survival: Expert |

---

#### War Golem — Construct, Tier 3

**Level:** 10 | **HP:** 100 | **AC:** 18 (stone and steel) | **Speed:** 25 ft
**STR** 22 (+6) **DEX** 6 (-2) **CON** 20 (+5) **INT** 3 (-4) **WIS** 10 (+0) **CHA** 1 (-5)
**Save Prof:** STR, CON | **XP:** 500

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Slam | Melee | 10 ft | +9 | 2d10+6 bludgeoning | Target pushed 10 ft |
| Stone Throw | Ranged | 60 ft | +9 | 2d8+6 bludgeoning | Throws chunks of itself. Each throw reduces max HP by 5 until repaired |

**Passives:** Damage Immunity (poison, psychic). Resistance (non-magical physical). Magic Resistance (advantage on saves vs spells). Immutable Form (immune to any effect that would alter its form).
**Behavior:** Follows last instructions given by its creator. Most Keldaran war golems guard ancient holds or mines. They do not communicate and cannot be reasoned with. They perform their duty until destroyed.
**Morale:** Fights to destruction. Cannot flee, surrender, or negotiate. | **Group:** Solitary (guarding a specific location)
**Found in:** Keldaran ancient holds, deep mines, ruins from the pre-Sundering era

**Terrains:** `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Golem core | 1 | 100% | Crafting: Trained |
| Enchanted stone | 2d4 | 100% | None |
| Keldaran forged steel | 1d4 | 75% | Crafting: Trained |
| Power crystal | 1 | 25% | Arcana: Expert |

---

### Sunward Coast & Wetlands — Tier 1-2

---

#### Saltmarsh Lurker — Beast, Tier 1

**Level:** 2 | **HP:** 20 | **AC:** 12 | **Speed:** 20 ft, swim 40 ft
**STR** 14 (+2) **DEX** 12 (+1) **CON** 14 (+2) **INT** 2 (-4) **WIS** 10 (+0) **CHA** 4 (-3)
**Save Prof:** CON | **XP:** 50

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 5 ft | +4 | 1d8+2 piercing | On hit: target grappled (escape DC 12). Grappled targets pulled underwater next turn |
| Tail Slap | Melee | 10 ft | +4 | 1d6+2 bludgeoning | Reach 10 ft |

**Passives:** Hold Breath (30 minutes). Ambush from Water (advantage on Stealth while submerged). Swamp Camouflage.
**Behavior:** Lies submerged near banks or fords. Grabs creatures at the water's edge and drags them under.
**Morale:** Releases prey if it takes 10+ damage in one hit. | **Group:** Solitary
**Found in:** Sunward Coast marshes, river crossings, wetlands

**Terrains:** `coast`, `wetland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Lurker hide | 1 | 100% | Survival: Trained |
| Lurker teeth | 1d4 | 100% | None |

---

#### Tidecaller Eel — Beast, Tier 2

**Level:** 4 | **HP:** 35 | **AC:** 13 | **Speed:** 10 ft, swim 50 ft
**STR** 16 (+3) **DEX** 14 (+2) **CON** 14 (+2) **INT** 3 (-4) **WIS** 10 (+0) **CHA** 6 (-2)
**Save Prof:** DEX, CON | **XP:** 100

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Bite | Melee | 10 ft | +6 | 1d10+3 piercing | Target grappled (escape DC 14) |
| Lightning Discharge | Area | 15 ft radius (water only) | CON save DC 13 | 2d8 lightning | All creatures in water within 15 ft. Recharge 5-6 |

**Passives:** Water Breathing. Electricity Absorption (immune to lightning; heals HP equal to lightning damage dealt to it). Keen Vibration Sense (detects movement in water, 60 ft).
**Behavior:** Territorial in coastal waters. Uses Lightning Discharge to stun prey, then bites grappled targets.
**Morale:** Retreats to deep water if outmatched on shore. | **Group:** Solitary or pair
**Found in:** Sunward Coast waters, river mouths, coastal caves

**Terrains:** `coast`, `wetland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Eel skin | 1 | 100% | Survival: Trained |
| Lightning gland | 1 | 50% | Survival: Expert |
| Eel oil | 2 | 75% | Survival: Trained |

---

### Underground & Umbral Deep — Tier 2-3

---

#### Umbral Crawler — Beast, Tier 2

**Level:** 4 | **HP:** 32 | **AC:** 14 (chitin) | **Speed:** 30 ft (climb 30 ft)
**STR** 14 (+2) **DEX** 16 (+3) **CON** 12 (+1) **INT** 3 (-4) **WIS** 12 (+1) **CHA** 2 (-4)
**Save Prof:** DEX | **XP:** 100
**Multiattack:** 2 Claw attacks

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Claw | Melee | 5 ft | +5 | 1d6+3 slashing | — |
| Mandible | Melee | 5 ft | +5 | 1d8+3 piercing | Only on grappled targets. Injects paralytic: DC 13 CON save or Paralyzed 1 minute |

**Passives:** Blindsight 60 ft (no eyes — hunts by vibration and scent). Sunlight Sensitivity (disadvantage in daylight). Pack Ambush (first attack from hidden has advantage and deals +1d6 damage).
**Behavior:** Hunts in packs in deep tunnels. Drops from ceilings. Targets weakest-looking creature. Uses paralytic on downed prey.
**Morale:** Flees if 50% of pack killed. | **Group:** Pack of 3-5
**Found in:** Umbral Deep, Keldaran deep mines, underground ruins

**Terrains:** `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Crawler chitin | 1d4 | 100% | None |
| Paralytic gland | 1 | 50% | Survival: Expert |
| Crawler mandible | 2 | 75% | None |

---

#### Deepstone Guardian — Construct, Tier 2

**Level:** 5 | **HP:** 45 | **AC:** 16 (stone) | **Speed:** 20 ft
**STR** 18 (+4) **DEX** 8 (-1) **CON** 16 (+3) **INT** 6 (-2) **WIS** 10 (+0) **CHA** 4 (-3)
**Save Prof:** STR, CON | **XP:** 150

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Stone Fist | Melee | 5 ft | +7 | 1d10+4 bludgeoning | — |
| Guardian Pulse | Area | 15 ft radius | CON save DC 14 | 1d8 force | Pushes all creatures 10 ft. Recharge 5-6 |

**Passives:** Damage Immunity (poison, psychic). Resistance (non-magical physical). Sentry Protocol — cannot be surprised. Detects all creatures within 30 ft even through walls (tremorsense).
**Actives:** Lockdown (1/encounter) — all doors/passages within 60 ft seal shut for 1 minute. STR DC 16 to force open.
**Behavior:** Guards ancient underground structures. Activates when intruders enter its zone. Will not pursue beyond its assigned area.
**Morale:** Fights to destruction within its zone. | **Group:** Solitary or pair (flanking a doorway)
**Found in:** Umbral Deep ruins, Keldaran ancient holds, pre-Sundering structures

**Terrains:** `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Guardian core (small) | 1 | 100% | Crafting: Trained |
| Enchanted stone | 1d4 | 100% | None |
| Ancient mechanism | 1 | 25% | Crafting: Trained |

---

### Multi-Region Threats — Tier 2-3

---

#### Dire Bear — Beast, Tier 2

**Level:** 6 | **HP:** 60 | **AC:** 14 (thick hide) | **Speed:** 40 ft
**STR** 20 (+5) **DEX** 10 (+0) **CON** 18 (+4) **INT** 3 (-4) **WIS** 12 (+1) **CHA** 6 (-2)
**Save Prof:** STR, CON | **XP:** 200
**Multiattack:** 2 attacks — one Claw and one Bite

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Claw | Melee | 10 ft | +8 | 1d8+5 slashing | Reach 10 ft |
| Bite | Melee | 5 ft | +8 | 2d6+5 piercing | On hit: target grappled (escape DC 16). Can only bite grappled targets on subsequent rounds |
| Maul (grappled target only) | Melee | 5 ft | auto-hit | 2d8+5 piercing | Only against grappled targets. The full-body crush |

**Passives:** Keen Smell (advantage Perception by smell). Thick Hide (resistance to cold damage). Territorial Rage — when below 25% HP: advantage on all attacks, +2 damage.
**Behavior:** Extremely territorial. Charges largest threat. Grapples and mauls. A dire bear in its rage state is one of the most dangerous natural encounters in the game.
**Morale:** Fights to death defending territory. Outside territory: retreats below 50% HP unless cubs nearby. | **Group:** Solitary or mother with 1-2 cubs (cubs are non-combatants)
**Found in:** Thornwall, Keldaran mountain forests, northern Greyvale

**Terrains:** `ancient_forest`, `forest`, `mountain`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Dire bear hide | 1 | 100% | Survival: Trained |
| Dire bear claws | 4 | 100% | None |
| Dire bear heart | 1 | 75% | Survival: Expert |
| Dire bear fat | 2 | 100% | Survival: Trained |

---

#### Troll — Humanoid, Tier 2

**Level:** 6 | **HP:** 65 | **AC:** 13 | **Speed:** 30 ft
**STR** 18 (+4) **DEX** 12 (+1) **CON** 20 (+5) **INT** 6 (-2) **WIS** 8 (-1) **CHA** 6 (-2)
**Save Prof:** CON | **XP:** 200
**Multiattack:** 3 attacks — one Bite and two Claw

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Claw | Melee | 5 ft | +7 | 1d6+4 slashing | — |
| Bite | Melee | 5 ft | +7 | 1d8+4 piercing | — |

**Passives:** Regeneration (regain 5 HP start of each turn. Stops for 1 round if troll takes fire or acid damage). Keen Smell. Loathsome Limbs — severed limbs continue to act independently for 1 round (flavor only, no mechanical effect on combat math).
**Behavior:** Aggressive but dim. Charges in, attacks whatever is closest. Does not use tactics. Will switch targets if current target deals fire damage.
**Morale:** Fights while regenerating. Flees if on fire. | **Group:** Solitary or pair
**Found in:** Thornwall, mountain passes, marshes, ruins

**Terrains:** `ancient_forest`, `mountain`, `wetland`, `underground`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Troll blood | 1d4 doses | 100% | Survival: Expert |
| Troll hide | 1 | 75% | Survival: Trained |
| Troll bone | 1d4 | 100% | None |

---

#### Bandit Captain — Humanoid, Tier 2

**Level:** 5 | **HP:** 45 | **AC:** 15 (chain shirt + DEX) | **Speed:** 30 ft
**STR** 14 (+2) **DEX** 16 (+3) **CON** 14 (+2) **INT** 12 (+1) **WIS** 12 (+1) **CHA** 14 (+2)
**Save Prof:** DEX, CHA | **XP:** 150
**Multiattack:** 2 attacks with Longsword or 2 Crossbow shots

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Longsword | Melee | 5 ft | +6 | 1d8+3 slashing | — |
| Heavy Crossbow | Ranged | 100 ft | +6 | 1d10+3 piercing | — |

**Passives:** Leadership Aura — bandits within 30 ft gain +1 to attack rolls. Cunning Action — can Dash, Disengage, or Hide as a bonus action.
**Actives:** Rally (1/encounter) — all allied bandits within 30 ft regain 1d8 HP. Dirty Fighting (1/encounter) — advantage on next attack, and if it hits: target Blinded 1 round.
**Behavior:** Stays behind bodyguards. Uses crossbow at range, switches to sword when pressed. Commands bandits tactically — has them flank, focus fire, and retreat when losing.
**Morale:** Flees when last bodyguard falls. Surrenders if cornered and outmatched — will offer information or treasure for life. | **Group:** With 3-6 bandits
**Found in:** Roads, forest camps, ruins used as hideouts

**Terrains:** `forest`, `grassland`, `underground`, `farmland`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Coin pouch | 4d6 sp + 1d6 gc | 100% | None |
| Chain shirt | 1 | 100% | None |
| Longsword (quality) | 1 | 100% | None |
| Stolen valuables | varies | 75% | None |
| Treasure map or intel | 1 | 25% | None |

---

#### Thunderbird — Beast, Tier 3

**Level:** 9 | **HP:** 90 | **AC:** 15 | **Speed:** 20 ft, fly 80 ft
**STR** 18 (+4) **DEX** 16 (+3) **CON** 16 (+3) **INT** 6 (-2) **WIS** 14 (+2) **CHA** 10 (+0)
**Save Prof:** DEX, CON | **XP:** 500
**Multiattack:** 2 attacks — one Beak and one Talons

**Attacks:**
| Name | Type | Reach | Hit | Damage | Special |
|---|---|---|---|---|---|
| Beak | Melee | 5 ft | +7 | 2d6+4 piercing | — |
| Talons | Melee | 5 ft | +7 | 1d8+4 slashing | Target grappled (escape DC 15). Thunderbird can fly while grappling — carries target |
| Lightning Breath | Area | 60 ft line | DEX save DC 15 | 4d8 lightning | Half on success. Recharge 5-6. The signature attack |

**Passives:** Flyby (no opportunity attacks when flying away). Lightning Absorption (immune to lightning; heals equal to lightning damage dealt to it). Storm Sense (knows when storms are coming within 6 hours; fights are more common during storms).
**Behavior:** Apex predator of mountain and steppe skies. Dives from extreme altitude, uses Lightning Breath on groups, picks up isolated targets with talons. Intelligent enough to avoid large armed groups.
**Morale:** Retreats to altitude if badly wounded. Returns when healed. Does not fight to the death unless defending nest. | **Group:** Solitary or mated pair
**Found in:** Keldaran mountain peaks, Dravik Steppe (during storms), high altitude everywhere

**Terrains:** `grassland`, `mountain`.

**Loot:**
| Drop | Qty | Chance | Requires |
|---|---|---|---|
| Thunderbird feathers | 2d6 | 100% | None |
| Lightning gland (large) | 1 | 75% | Survival: Expert |
| Thunderbird egg (if nest found) | 1 | 10% | None |
| Storm crystal | 1 | 25% | Arcana: Trained |

---

## Material Catalog Summary

### Material Categories

| Category | Source | Tiers | Crafts Into |
|---|---|---|---|
| Hides & pelts | Beasts | 1-3 | Leather armor, cloaks, bags, straps |
| Bones & teeth | Beasts, some Hollow | 1-3 | Weapons, tools, jewelry, arrowheads |
| Organs & fluids | Beasts (Expert harvest) | 1-4 | Potions, poisons, inks, alchemical reagents |
| Metals & stone | Gathering, purchase, constructs | 1-4 | Weapons, heavy armor, tools, structures |
| Wood & plant | Gathering, some creatures | 1-3 | Staves, bows, shields, building materials |
| Cloth & fiber | Purchase, gathering, humanoid drops | 1-3 | Robes, light armor, bandages, rope |
| Gems & crystals | Gathering, purchase, constructs | 2-4 | Enchantments, holy symbols, spell components |
| Hollow residue | Hollow creatures (Crafting: Expert) | 1-4 | Anti-Hollow weapons, Veil-ward components, research |
| Divine materials | Sacred sites, patron gifts, divine creatures | 2-4 | Blessed weapons, holy water, consecrated armor |
| Arcane components | Magical creatures, arcane sites, purchase | 2-4 | Scrolls, wands, enchanted items, spell ink |

### Hollow Residue Tiers

| Tier | Source | Material | Uses |
|---|---|---|---|
| 1 | Drift (Shadeling) | Drift residue | Detection ink, basic Veil-ward fuel, research samples |
| 2 | Rend (Gnasher, Weaver) | Rend shard, spatial residue, dissolution membrane, woven void fragment | Anti-Hollow weapon coating (3 uses), Veil-ward components, teleportation research |
| 3 | Wrack (Hollowed Knight, Riftbreaker) | Wrack core, corrupted armor, Veil shard | Anti-Hollow weapons (permanent), Veil-ward anchors, priceless research |
| 4 | Named (Choir, Still, Architect) | Named fragment, choir resonance crystal, shard of false paradise, architect's blueprint, living stone | Supreme-tier crafting, legendary enchantments, world-altering research |

### Harvesting Skill Requirements

| Requirement | What You Can Harvest |
|---|---|
| None | Obvious items (coins, fangs, dropped weapons, loose materials) |
| Survival: Trained | Pelts, meat, basic organs, common plant materials |
| Survival: Expert | Venom sacs, intact glands, rare organs, volatile materials |
| Crafting: Trained | Crafting-grade materials from constructs, identify salvageable components |
| Crafting: Expert | Hollow residue, delicate/volatile materials, purification assessment |
| Arcana: Trained | Magical components from magical creatures, identify enchanted materials |
| Arcana: Expert | Named creature fragments, high-tier arcane components, Veil shards |

### Tainted Material Rules

All Hollow-sourced materials are **tainted by default**:
- Using tainted materials in crafting creates items that function but carry corruption risk: passive Resonance generation (+1 per encounter while equipped), Hollow-attracting aura (encounters with Hollow creatures become 25% more frequent), or slow item degradation (loses 1 durability per session)
- **Purification** requires Dispel Corruption (Cleric spell, 3 Focus) or Artificer purification process (3 async Training cycles)
- **Purified Hollow materials** are among the most valuable in the game: Anti-Hollow weapons (bonus damage vs Hollow), Veil-ward components, research materials

---

## Encounter Building Guidelines

### Solo Player Scaling

Divine Ruin is designed for solo play (Phase 1) with a companion NPC. Encounters should be scaled for 1 player + 1 companion:

| Player Level | Standard Encounter | Tough Encounter | Boss Encounter |
|---|---|---|---|
| 1-2 | 2-3 Tier 1 creatures | 4-5 Tier 1 creatures | 1 Tier 2 creature |
| 3-4 | 1 Tier 2 creature | 1 Tier 2 + 2 Tier 1 | 1 Tier 2 (elite variant) |
| 5-8 | 1 Tier 2 + 2-3 Tier 1 | 2 Tier 2 creatures | 1 Tier 3 creature |
| 9-14 | 1 Tier 3 creature | 1 Tier 3 + 2 Tier 2 | 1 Tier 3 (elite) + Tier 2 adds |
| 15-20 | 1 Tier 3 + Tier 2 adds | 2 Tier 3 creatures | 1 Tier 4 creature |

### Pure Catalog Builder

`build_encounter(catalog, tier, party, environment, difficulty, rng)` returns fresh
`{id, creature_id, role}` references. Its caller loads the catalog and supplies a
resolved `{region, terrain}`; combat entry integration follows separately. Candidates
must list both memberships and be requested-tier creatures or tier−1 adds. At least
one requested-tier creature and one non-Minion are required; these may be different
creatures. Species may repeat; at most one Boss is allowed, with none required.
Hollow creatures participate normally. Named creatures (every Tier-4 row today) are never generated.
The composition table above is guidance, including authored encounters outside this
builder's domain, rather than another generation filter.

Budget level is `floor(sum(player levels) / player count)`. Reuse the difficulty
ceiling from `encounter_budget`, multiplied by effective headcount / 1.75; there is
no lower cost bound. Effective headcount is player count plus the sum of companions'
profile `hp_factor`: Kael, Lira and Tam contribute 0.75; Sable contributes 0.50.
`SOLO_PARTY_BASELINE = 1.75` names one player plus a 0.75 companion.

### Expected Damage Reference Progression

`EXPECTED_PLAYER_DAMAGE_PER_ROUND` is keyed by **each level 1–20**, not the floor
of a budget band. It is a reference damage build, equally weighted over all 18
archetypes, not a simulation of a particular player's equipment, prepared spells or
remaining resources. Budget still uses the floor-mean player level independently.

Reference builds start with their archetype row `primary_attribute` score 16 (+3),
all other scores 12 (+1). L4 and L8's two points raise only the primary modifier to
+4 and +5. Weapons use the actual Strength/Dexterity selection in
`check_resolution_attack.weapon_attribute_modifier`; Shillelagh uses Wisdom.
Arcane spells (including Bard's arcane electives) use Intelligence; divine/primal
spells use Wisdom. Off-primary attacks retain +1. Use proficiency from
`rules_engine.proficiency_bonus`: +1 through L6, +2 at L7, +3 at L14. Weapon enhancement
by budget band is 0/0/+1/+1/+2 (Steel Longsword / Veil-Forged Weapon establish the
crafting bonuses). Apply enhancement to attack and damage, retaining the starting
weapon die from the archetype row `starting_kit.main_hand`. The 18 main hands are 1×1d12, 5×1d8,
9×1d6 and 3×1d4, mean 34/9; calculate archetypes separately before averaging.
Opposing midpoint AC by band is 11.5/11.5/13.5/15.5/18, rounded up for d20 comparisons.
Weapon attack modifier is its own attribute modifier + proficiency + enhancement; spells
receive no weapon enhancement. Natural 1 misses, natural 20 hits and adds the damage
dice once. Thus `attack(D,F) = H×(D+F) + 0.05×D`, where D is mean dice damage and F
is flat damage. Advantage uses `H' = 1−(1−H)²`, crit chance `1−0.95²`.

For saves, explicitly assume a neutral target save modifier +2, DC
`8 + spell attribute modifier + proficiency`, natural 1 fails and natural 20 saves.
Enumerate the twenty faces to obtain failure probability Q. A save spell deals
`Q×damage`, or `(Q + (1−Q)/2)×damage` with half on success. This target-save
assumption is a reference, not an assertion about every catalog creature.
No resistance, vulnerability, Resonance bonus dice, reaction damage, multiple area
targets or conditional Hollow bonus contributes. No damage is tuned to an HP cell.

### Five-round reference rotations

Use fresh resource pools from `games/divineruin/content/archetypes.json`: base + matching primary
attribute modifier + floor(level/divisor), or base + modifier when divisor is zero.
Other resource attributes have modifier +1. Enumerate five main actions, spending
Focus and Stamina only when available; choose the largest expected total, divided
by five. Martial-only archetypes recover 2 Stamina after each action, capped at their
pool. Focus does not regenerate. Five rounds budgets expenditure across the longest
standard fight; tough/boss use the same reference, not a fresh burst every round.

Core abilities and costs come from `games/divineruin/content/archetype_abilities.json`; spell costs,
damage and tier come from `games/divineruin/content/spells.json`. Assume this damage-oriented reference
has learned/prepared the listed source electives as its archetype unlocks their tier;
these are build assumptions, **not automatic grants**. Core spells remain available
at their core grant even if the chassis lacks a cantrip tier. Bard's cross-source
reference chooses arcane damage electives. Each spell replaces the main weapon
sequence for its round. The finite rotation options are:

| Archetypes / option | Expected damage and resource accounting |
|---|---|
| All 18 | Starting weapon attack; Warrior, Skirmisher, Paladin, and Guardian get two at L10. Flat governing modifier and enhancement apply per swing. |
| Warrior | Devastating Strike costs 3 Stamina, adds 1d8 once on that round's attack; 2d8 at L10, 3d8 at L17. Extra Attack does not double this bonus. |
| Guardian | Protective Strike has ordinary weapon damage; no extra damage for its defensive rider. |
| Skirmisher | Flanking Strike costs 3 Stamina: one attack with advantage and +1d6, other swing ordinary. Assume the reference companion can flank. |
| Rogue | Weapon hits add Sneak Attack once per round with advantage or a standing ally within 5 ft of the target: +1d6 at L1, 2d6 at L5, 3d6 at L9, 4d6 at L13, 5d6 at L17, using the weapon damage type. Precise Strike spends a declaration and 3 Stamina to prepare advantage on the next attack. |
| Spy | Ordinary weapon; betrayal-dependent Backstab is not routine against a hostile enemy. |
| Warden | Core Shillelagh substitutes a 1d8 staff. Guardian Strike's defensive rider adds no damage. |
| Paladin | Minimum Divine Smite costs 2 Focus for +1d8 once that round, excluding Hollow bonus. Competes with spell options. |
| Beastmaster | Command Companion costs 1 Focus; one 1d6 + governing modifier attack replaces the main action, never an additional party attack. |
| Artificer | Deploy Construct costs 3 Focus and the first action; four later independent 1d6 + INT attacks accompany four main actions. No attack on deployment round or pre-fight summon. |
| Whisper | Mind Spike: scaling cantrip d6 psychic, no flat modifier; use the reference save odds. |
| Bard, Diplomat | Cutting Words: 1d4 psychic, no flat modifier; reference save odds, no invented scaling. Can choose a weapon or eligible spell instead. |
| Marshal | Direct Strike costs 2 Focus. Count only the increment over an ally's ordinary 1d6 + governing modifier attack: advantage plus 1d4; the ordinary ally attack already belongs to party DPR. |
| Arcane (Mage, Artificer, Seeker, Whisper), Bard | Arcane Bolt: Nd6 + modifier. Magic Missile: three auto-hit (1d4+1) darts, cost 2; no invented threshold for its unspecified extra darts. Elemental Burst: 2d6, 3d6/L7, 4d6/L13, half on save, cost 3. Disintegrate: attack for 5d6+20, cost 7. |
| Primal (Druid, Beastmaster, Warden) | Thorn Whip: Nd6 + modifier. Blight: 4d8, half on save, cost 5. Exclude terrain-dependent Call Lightning and unspecified summoned-animal damage. |
| Divine (Cleric, Oracle, Paladin, Diplomat, Marshal) | Sacred Flame: Nd6 + modifier, no damage on save. Flame Strike: 4d6, half on save, cost 5. Divine Judgment: 6d8, half on save, cost 7. Respect each archetype's tier gates (Paladin/Diplomat/Marshal have no supreme tier). |
| Divine, from standard tier | Spiritual Weapon: cost 4 Focus and the first action; four later independent 1d8 + WIS attacks accompany four main actions. No pre-fight cast or deployment-round attack. |

The non-spell psychic core cantrips use their primary Charisma for the reference save DC.
For scaling cantrips N is 1, 2/L5, 3/L11, 4/L17, matching `leveling.cantrip_damage_dice`.
Persistent construct/spiritual weapon attacks use spell attack odds and no weapon
bonuses. The model assumes they survive the five-round reference fight. Healing,
control, elective martial abilities, and specialization choices contribute no extra
damage. These omissions and the reference build assumptions limit the estimate.

Player spell and ability damage is not yet engine-resolved: only weapon attacks
and Extra Attack apply HP damage in general combat. Generated fights therefore run
longer than this intended-damage table certifies until debt `6d3b1d6a` is paid.

For example, L9 primary-attribute attacks have weapon H=0.65, spell H=0.60, save Q=0.60;
off-primary attacks substitute modifier +1 (H=0.45/0.40 and Q=0.40). Its five-round
archetype totals divided by five are:

| Archetype | L9 DPR |
|---|---|
| warrior | 11.600000 |
| guardian | 3.150000 |
| skirmisher | 12.090000 |
| mage | 17.045000 |
| artificer | 17.770000 |
| seeker | 17.045000 |
| druid | 13.030000 |
| beastmaster | 13.030000 |
| warden | 13.030000 |
| cleric | 16.260000 |
| paladin | 10.200000 |
| oracle | 16.260000 |
| rogue | 7.702500 |
| spy | 3.150000 |
| whisper | 10.500000 |
| bard | 10.500000 |
| diplomat | 6.920000 |
| marshal | 7.120000 |

Their sum / 18 is 11.46680556…, rounded only after aggregation to 11.47.
The full level progression follows from the same five-action calculation; rising
AC at L15 can lower the estimate despite better equipment. Use the authored rounded
values at runtime:

| Level | Attribute | Enhancement | Proficiency | Primary weapon H | Primary spell H | Primary save Q | Unrounded mean | Authored DPR |
|---|---|---|---|---|---|---|---|---|
| 1 | 3 | 0 | 1 | 0.65 | 0.65 | 0.45 | 6.310194 | 6.31 |
| 2 | 3 | 0 | 1 | 0.65 | 0.65 | 0.45 | 6.404083 | 6.40 |
| 3 | 3 | 0 | 1 | 0.65 | 0.65 | 0.45 | 6.827417 | 6.83 |
| 4 | 4 | 0 | 1 | 0.70 | 0.70 | 0.50 | 7.600903 | 7.60 |
| 5 | 4 | 1 | 1 | 0.65 | 0.60 | 0.50 | 9.021028 | 9.02 |
| 6 | 4 | 1 | 1 | 0.65 | 0.60 | 0.50 | 9.108083 | 9.11 |
| 7 | 4 | 1 | 2 | 0.70 | 0.65 | 0.55 | 9.586625 | 9.59 |
| 8 | 5 | 1 | 2 | 0.75 | 0.70 | 0.60 | 10.391583 | 10.39 |
| 9 | 5 | 1 | 2 | 0.65 | 0.60 | 0.60 | 11.466806 | 11.47 |
| 10 | 5 | 1 | 2 | 0.65 | 0.60 | 0.60 | 13.072083 | 13.07 |
| 11 | 5 | 1 | 2 | 0.65 | 0.60 | 0.60 | 13.380694 | 13.38 |
| 12 | 5 | 1 | 2 | 0.65 | 0.60 | 0.60 | 13.793750 | 13.79 |
| 13 | 5 | 1 | 2 | 0.65 | 0.60 | 0.60 | 13.829861 | 13.83 |
| 14 | 5 | 1 | 3 | 0.70 | 0.65 | 0.65 | 14.621042 | 14.62 |
| 15 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 14.270500 | 14.27 |
| 16 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 14.309389 | 14.31 |
| 17 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 14.600500 | 14.60 |
| 18 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 14.815417 | 14.82 |
| 19 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 15.025417 | 15.03 |
| 20 | 5 | 2 | 3 | 0.65 | 0.55 | 0.65 | 15.098750 | 15.10 |

Party DPR is `Σ DPR(player's own level) + Σ hp_factor × DPR(companion owner's level)`.
The same players and companion factors drive damage and budget. A L4/L7 party has
budget level 5, but DPR `7.60 + 9.59 + 0.75×7.60 = 22.89` with Kael owned by L4,
or `24.3825` with Kael owned by L7. Companions supply `player_id` and resolved
`hp_factor`; players supply `id`, `type: player`, `level`.

Select exact role-scaled HP using `derive_role_stats`; do not rescale returned references.
Expected rounds (`total enemy HP / party DPR`) must be inclusively 3–5 for standard,
4–6 for tough, 5–7 for boss. This is an expected-HP/DPR estimate. No feasible composition
raises a named no-fit error with tier, level band, difficulty, region, terrain,
headcount, scaled ceiling and party DPR. Candidate absence also names the request;
there is no fallback encounter. Equal RNG seeds and equal inputs give equal references.

### Environment Modifiers

| Condition | Effect on Encounter |
|---|---|
| Hollow corruption (light) | All creatures gain +1 Resonance generation. Drift-tier Hollow may wander into fight |
| Hollow corruption (heavy) | +2 Resonance generation. Rend-tier Hollow reinforcements possible |
| Natural terrain (Druid/Warden home) | Primal casters gain advantage on terrain-related spells. Resonance reduced |
| Urban/indoor | Primal casters lose terrain bonuses. Enclosed spaces favor area denial |
| Night | Nocturnal creatures gain advantage. Hollow creatures more active |
| Sacred site | Veil locally stabilized. All Resonance halved. Hollow creatures at disadvantage |

---

## Design Decisions Log (Bestiary)

> **Extracted to `game_mechanics_decisions.md`.** Decisions 24-29 cover the bestiary and material systems.

## Combat Effect Inventory

This inventory binds selected encounter species to their delivered combat consumers. The source column is the complete audited catalog object. Resolver bindings name mechanical consumers; deferred rows preserve authored effects that lack one. Narrative abilities do not implicitly execute. The Choir authors Harmonic Shield and uses committed range, area, silence and movement geometry; remaining selected species retain the stated DM-adjudicated limits. Choir bindings below describe delivered mechanics, not completed native capstone evidence. Memory Predator target selection, stolen-voice imitation and Hollow class/veil metadata remain guidance. Raw corruption generation and disabling player microphone input are rejected interpretations.

The Hollowed Knight, War Golem and Deepstone Guardian halve nonmagical slashing,
piercing and bludgeoning damage, rounding down. Spells and weapons with the catalog's
`magical` flag bypass this resistance. Basic attacks, martial techniques and opportunity
strikes resolve that flag from the weapon's catalog ID, including older saved loadouts
and prepared rolls resumed after reload.

Lightning absorption healing on Tidecaller Eel and Thunderbird and Cave Drake movement
stay deferred. Their damage immunity and resistance execute. Barkwalker fire vulnerability
and physical resistance, Dire Bear cold resistance and construct poison and psychic
immunities execute.


| Species | Group | Name | Audited source | Status | Effects / representation | Resolver / scheduled story | Deferred reason | Duplicate of |
|---|---|---|---|---|---|---|---|---|
| hollow_shadeling | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant","fire"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_dustwing | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["fire","radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| corrupted_barkwalker | damage_affinities | Typed damage traits | {"resistant":["bludgeoning","piercing"],"immune":[],"vulnerable":["fire"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| cave_drake | damage_affinities | Typed damage traits | {"resistant":["acid"],"immune":[],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| war_golem | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison","psychic"],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| tidecaller_eel | damage_affinities | Typed damage traits | {"resistant":[],"immune":["lightning"],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| deepstone_guardian | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison","psychic"],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| dire_bear | damage_affinities | Typed damage traits | {"resistant":["cold"],"immune":[],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| thunderbird | damage_affinities | Typed damage traits | {"resistant":[],"immune":["lightning"],"vulnerable":[]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_gnasher | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_weaver | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["slashing","piercing","bludgeoning","radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_knight | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_riftbreaker | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_choir | damage_affinities | Typed damage traits | {"resistant":[],"immune":["acid","bludgeoning","cold","fire","lightning","necrotic","piercing","poison","slashing"],"vulnerable":["psychic","radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_still | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant","fire"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_architect | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollowed_scout | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_wisp | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant","fire"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_warden | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_gnasher_young | damage_affinities | Typed damage traits | {"resistant":[],"immune":["poison"],"vulnerable":["radiant","fire"]} | executable | Immune zero; resistant half rounded down; vulnerable double, per component | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_shadeling | attacks | Corrosive Touch | {"name":"Corrosive Touch","type":"melee","reach":5,"to_hit":3,"damage":"1d4+1","damage_type":"necrotic","special":"Organic materials (wood, leather) take double damage","audio":"hlw_corrosive_touch"} | mixed | Base necrotic damage; organic material double damage | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | No item/material-target damage path | none |
| hollow_shadeling | passives | Amorphous | {"name":"Amorphous","description":"Can move through spaces as narrow as 1 inch. Cannot be grappled or restrained.","narration_cue":"","recharge":null,"audio":null} | deferred | Narrow1 inch movement; grapple/restraint immunity | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_shadeling | passives | Corruption Trail | {"name":"Corruption Trail","description":"Organic surfaces crossed take 1 necrotic damage. Leaves visible marks.","narration_cue":"","recharge":null,"audio":null} | deferred | Organic surface damage1 necrotic; visible marks | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_shadeling | passives | Sunlight Sensitivity | {"name":"Sunlight Sensitivity","description":"In direct sunlight: disadvantage on attacks and -2 AC.","narration_cue":"","recharge":null,"audio":null} | deferred | Direct sunlight attack disadvantage; AC minus2 | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| bandit | attacks | Short Sword | {"name":"Short Sword","type":"melee","reach":5,"to_hit":4,"damage":"1d6+2","damage_type":"slashing","special":null,"audio":"bandit_short_sword"} | executable | Base 1d6+2 slashing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| bandit | attacks | Light Crossbow | {"name":"Light Crossbow","type":"ranged","reach":80,"to_hit":4,"damage":"1d8+2","damage_type":"piercing","special":null,"audio":"bandit_light_crossbow"} | executable | Base 1d8+2 piercing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| bandit | actives | Dirty Fighting | {"name":"Dirty Fighting","description":"1/encounter: throw dirt or sand. Target is Blinded for 1 round unless it passes a DEX save DC 12.","narration_cue":"Dirt scatters with a dry hiss before the target cries out.","recharge":{"kind":"encounter","uses":1},"audio":"bandit_dirty_fighting","kind":"attack","damage":"0","damage_type":"none","applies_condition":"blinded","save":"DEX","dc":12,"duration":1} | executable | kind attack; damage0/type none; blinded DEX DC12 duration1; encounter uses1 | combat_enemy_action._resolve_enemy_condition_packet | none | none |
| bandit_captain | attacks | Longsword | {"name":"Longsword","type":"melee","reach":5,"to_hit":6,"damage":"1d8+3","damage_type":"slashing","special":null,"audio":"bandit_captain_longsword"} | executable | Base 1d8+3 slashing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| bandit_captain | attacks | Heavy Crossbow | {"name":"Heavy Crossbow","type":"ranged","reach":100,"to_hit":6,"damage":"1d10+3","damage_type":"piercing","special":null,"audio":"bandit_captain_heavy_crossbow"} | executable | Base 1d10+3 piercing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| bandit_captain | actives | Rally | {"name":"Rally","description":"All allied bandits within 30 ft regain 1d8 HP.","narration_cue":"","recharge":{"kind":"encounter","uses":1},"audio":null,"kind":"healing","reach":30,"target_group":"allied_bandits","healing":"1d8"} | executable | kind healing; reach 30 ft; target_group allied_bandits; healing1d8; encounter uses1 | combat_enemy_active.resolve_active / combat_enemy_active.heal | none | none |
| bandit_captain | actives | Dirty Fighting | {"name":"Dirty Fighting","description":"Advantage on next attack; on hit, target Blinded 1 round.","narration_cue":"","recharge":{"kind":"encounter","uses":1},"audio":null,"kind":"prepare_attack","advantage":true,"on_hit":{"applies_condition":"blinded","duration":1}} | executable | kind prepare_attack; next attack advantage true; on_hit blinded duration1; encounter uses1 | combat_enemy_active.resolve_active / combat_enemy_active.apply_prepared_hit | none | none |
| bandit_captain | passives | Leadership Aura | {"name":"Leadership Aura","description":"Bandits within 30 ft gain +1 to attack rolls.","narration_cue":"","recharge":null,"audio":null} | deferred | Allied bandits within30 ft attack plus1 | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| bandit_captain | passives | Cunning Action | {"name":"Cunning Action","description":"Can Dash, Disengage, or Hide as a bonus action.","narration_cue":"","recharge":null,"audio":null} | deferred | Bonus action Dash/Disengage/Hide | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| bandit_captain | multiattack | 2 attacks with Longsword or 2 Crossbow shots | "2 attacks with Longsword or 2 Crossbow shots" | deferred | Specified weapon count and composition | future multiattack mechanics | No catalog multiattack consumer | none |
| hollow_gnasher | attacks | Claw | {"name":"Claw","type":"melee","reach":10,"to_hit":5,"damage":"1d8+2","damage_type":"slashing","special":"Reach 10 ft (unnaturally long limbs)","audio":"hlw_claw"} | executable | Base damage; reach 10 ft DM adjudicated | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_gnasher | attacks | Dissolution Maw | {"name":"Dissolution Maw","durability_rider":{"save":"CON","dc":13,"dice":"1d4","target":"selected_player_held_item"},"type":"melee","reach":5,"to_hit":5,"damage":"2d6+2","damage_type":"necrotic","special":"DC 13 CON save or item in hand takes 1d4 durability damage","audio":"hlw_dissolution_maw"} | executable | Base damage; CON DC13 item durability 1d4 | combat_packet / combat_durability_rider | none | test_gnasher_durability.py |
| hollow_gnasher | attacks | Lunge | {"name":"Lunge","type":"melee","reach":10,"to_hit":5,"damage":"1d8+2","damage_type":"slashing","special":"Recharge 5-6. Move 15 ft toward target and strike with Claw with advantage; hit grapples target.","audio":"hlw_lunge","properties":["grapple"],"escape_dc":13,"advantage":true,"recharge":{"kind":"roll","die":6,"threshold":5}} | mixed | Single Claw damage; grapple escape_dc13; advantage true; recharge roll d6 threshold5; 15 ft movement DM adjudicated | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137; combat_grapple; advantage/recharge136 | 15 ft movement is DM adjudicated | none |
| hollow_gnasher | actives | Lunge | {"name":"Lunge","description":"Move 15 ft toward target + Claw with advantage. Hit: target grappled (STR DC 13 escape).","narration_cue":"","recharge":"5-6","audio":null} | duplicate | Same grapple/advantage/recharge Claw; zero additional executable actions | attacks/Lunge; producer137 deduplicates | 15 ft movement DM adjudicated | attacks/Lunge |
| hollow_gnasher | actives | Scatter | {"name":"Scatter","description":"Requires 3+ gnashers. All gnashers reposition 15 ft without provoking reactions. Coordinated flank.","narration_cue":"","recharge":"1/encounter","audio":null} | deferred | Requires3+ gnashers; all reposition15 ft; no reactions; coordinated flank | future custom mechanics | No group reposition/flank/reaction suppression consumer | none |
| hollow_gnasher | passives | Unsettling Silence | {"name":"Unsettling Silence","description":"Gnashers make no vocalizations. Advantage on Stealth in low-light.","narration_cue":"","recharge":null,"audio":null} | deferred | No vocalization; low-light Stealth advantage | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_gnasher | passives | Dissolution Field | {"name":"Dissolution Field","turn_start_damage":{"trigger":"grappled_by_source","damage":"1d6","damage_type":"necrotic"},"description":"Creatures starting turn grappled by a gnasher take 1d6 necrotic automatically.","narration_cue":"","recharge":null,"audio":null} | executable | Source-owned grapple: automatic 1d6 necrotic at living ally turn start, including omitted and Fallen victims | combat_turn_start.turn_start / combat_support.apply_attack_result | none | test_gnasher_dissolution_field.py; test_gnasher_field_atomicity.py |
| hollow_gnasher | passives | Adaptive Learning | {"name":"Adaptive Learning","description":"If the same tactic is used against this gnasher twice in one encounter, it gains advantage on saves/AC against that tactic for the rest of the fight.","narration_cue":"","recharge":null,"audio":null} | deferred | Repeated tactic twice grants defensive save/AC advantage for encounter | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_gnasher | multiattack | 2 attacks — one Claw and one Dissolution Maw | {"name":"Multiattack","attacks":["Claw","Dissolution Maw"]} | executable | Ordered Claw and Dissolution Maw with independent targets and receipts; minions retain single actions | combat_hold / combat_multiattack | none | test_gnasher_multiattack.py |
| hollow_knight | attacks | Corrupted Blade | {"name":"Corrupted Blade","type":"melee","reach":5,"to_hit":7,"damage":"1d10+4","damage_type":"slashing","special":"Plus 1d6 necrotic. On crit: DC 14 CON save or Stage 1 Hollowed condition.","audio":"hlw_corrupted_blade"} | mixed | Base damage; extra1d6 necrotic; crit CON DC14 Stage1 Hollowed | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | No crit-conditioned corruption/extra damage consumer | none |
| hollow_knight | attacks | Shield Slam | {"name":"Shield Slam","type":"melee","reach":5,"to_hit":7,"damage":"1d6+4","damage_type":"bludgeoning","special":"DC 14 STR save or knocked prone.","audio":"hlw_shield_slam","applies_condition":"prone","save":"STR","dc":14} | executable | Damage and STR DC14 prone | combat_enemy_action.resolve_combined_attack_action; producer137 | none | none |
| hollow_knight | actives | Command Lesser | {"name":"Command Lesser","kind":"command","description":"As a bonus action, direct up to 4 Drift or Rend Hollow within 60 ft to focus a target or reposition.","narration_cue":"","recharge":{"kind":"round","uses":1},"audio":null} | mixed | kind command; directs up to4 Drift/Rend within60 ft; bonus action | combat_marks.resolve_mark_action; availability136; producer137 | Range, count and bonus-action economy DM adjudicated | none |
| hollow_knight | actives | Dissolution Strike | {"name":"Dissolution Strike","description":"Next attack adds 3d6 necrotic and ignores resistance. On hit, 5 ft of ground becomes corrupted terrain for 1 minute.","narration_cue":"","recharge":"5-6","audio":null} | deferred | Next attack extra3d6 necrotic; ignore resistance; on-hit5 ft corrupted terrain1 minute | future custom mechanics | No extra damage/resistance override/terrain consumer | none |
| hollow_knight | actives | Unholy Fortitude | {"name":"Unholy Fortitude","description":"At 0 HP, CON save DC 10. On success drop to 1 HP; DC increases by 5 each time.","narration_cue":"","recharge":"passive trigger","audio":null} | deferred | At0 HP CON DC10 to1 HP; DC escalates5 each use | future custom mechanics | No zero-HP interception or escalating save state | none |
| hollow_knight | passives | Remnant Tactics | {"name":"Remnant Tactics","description":"Uses combat techniques from former life. Takes Dodge when outnumbered and uses terrain for advantage.","narration_cue":"","recharge":null,"audio":null} | deferred | Dodge outnumbered; terrain advantage decision behavior | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_knight | passives | Corrupted Resilience | {"name":"Corrupted Resilience","description":"Resists non-magical slashing, piercing, and bludgeoning. Magical weapons deal full damage.","narration_cue":"","recharge":null,"audio":null} | executable | Resistance halves nonmagical slashing/piercing/bludgeoning. Catalog magical weapons and spells bypass it. | combat_damage_affinity / equipment_rules.resolve_weapon_profile | none | none |
| hollow_knight | passives | Fragment Voice | {"name":"Fragment Voice","description":"Occasionally speaks from its former life. First time former allies hear this: WIS save DC 12 or Shaken, disadvantage on next attack. Cosmetic thereafter.","narration_cue":"","recharge":null,"audio":null} | deferred | First former-ally contact WIS DC12 Shaken; next attack disadvantage; later cosmetic | future custom mechanics | No dedicated consumer for these authored passive effects | none |
| hollow_knight | multiattack | 2 attacks with Corrupted Blade | "2 attacks with Corrupted Blade" | deferred | Specified weapon count and composition | future multiattack mechanics | No catalog multiattack consumer | none |
| hollowed_scout | attacks | Corrupted Blade | {"name":"Corrupted Blade","type":"melee","reach":5,"to_hit":6,"damage":"1d4","damage_type":"slashing","special":null,"audio":"hollowed-scout-corrupted-blade"} | executable | Base 1d4 slashing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollowed_scout | attacks | Hollow Echo | {"name":"Hollow Echo","type":"melee","reach":5,"to_hit":6,"damage":"1d4","damage_type":"psychic","special":null,"audio":"hollowed-scout-hollow-echo"} | executable | Base 1d4 psychic damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollowed_scout | attacks | Relentless Advance | {"name":"Relentless Advance","type":"melee","reach":5,"to_hit":6,"damage":"1d4","damage_type":"bludgeoning","special":null,"audio":"hollowed-scout-relentless-advance"} | executable | Base 1d4 bludgeoning damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_wisp | attacks | Draining Touch | {"name":"Draining Touch","type":"ranged","reach":30,"to_hit":4,"damage":"2d6","damage_type":"necrotic","special":null,"audio":"hollow-wisp-draining-touch"} | executable | Ranged base damage; no inferred healing | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_wisp | attacks | Hollow Drain | {"name":"Hollow Drain","type":"ranged","reach":30,"to_hit":4,"damage":"1d8","damage_type":"necrotic","special":null,"audio":"hollow-wisp-hollow-drain"} | executable | Ranged base damage; no inferred healing | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_warden | attacks | Void Lash | {"name":"Void Lash","type":"melee","reach":5,"to_hit":6,"damage":"2d6","damage_type":"necrotic","special":null,"audio":"hollow-warden-void-lash"} | executable | Base 2d6 necrotic damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_warden | attacks | Reality Fracture | {"name":"Reality Fracture","type":"melee","reach":5,"to_hit":6,"damage":"1d8","damage_type":"psychic","special":null,"audio":"hollow-warden-reality-fracture"} | executable | Base 1d8 psychic damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| hollow_warden | attacks | Absorb | {"name":"Absorb","type":"melee","reach":5,"to_hit":6,"damage":"1d6","damage_type":"necrotic","special":"Healing: regain HP equal to damage dealt.","audio":"hollow-warden-absorb","self_heal":"damage_dealt"} | executable | Base damage; actual damage dealt self-healing | check_resolution_attack.resolve_attack / combat_enemy_active.heal | none | none |
| hollow_warden | signature_ability | Reality Collapse | {"name":"Reality Collapse","description":"The Warden tears the room in two and for a heartbeat both versions overlap; anyone caught between them must steady their mind or be flung to the ground.","save":"wisdom","narration_cue":"A thunderous crack splits the room before overlapping walls wrench apart."} | narrative | Preserve name/description/save; sound-first cue135; DM signature options | combat_phase._boss_legendaries | No custom room/forced movement/area mechanical resolver | none |
| ashmark_soldier | attacks | Longsword | {"name":"Longsword","type":"melee","reach":5,"to_hit":6,"damage":"1d8+2","damage_type":"slashing","special":null,"audio":"ashmark-soldier-longsword"} | executable | Base 1d8+2 slashing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| ashmark_soldier | attacks | Shield Bash | {"name":"Shield Bash","type":"melee","reach":5,"to_hit":0,"damage":"0","damage_type":"none","special":"Target STRENGTH save DC 12 or prone.","audio":"ashmark-soldier-shield-bash","applies_condition":"prone","save":"strength","dc":12} | executable | Zero damage; STR DC12 prone | combat_enemy_action._resolve_enemy_condition_packet; producer137 | none | none |
| ashmark_sergeant | attacks | Greatsword | {"name":"Greatsword","type":"melee","reach":5,"to_hit":6,"damage":"2d6+2","damage_type":"slashing","special":null,"audio":"ashmark-sergeant-greatsword"} | executable | Base 2d6+2 slashing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| ashmark_sergeant | actives | Rally | {"name":"Rally","description":"Command to allies: A sharp command steadies the line and sharpens their focus fire.","narration_cue":"A sharp whistle snaps the line back into step.","recharge":{"kind":"round","uses":1},"audio":"ashmark-sergeant-rally","kind":"command","properties":["buff"]} | executable | command social focus/narration; no automatic healing or spell buff dice | combat_marks.resolve_mark_action; availability136; producer137 | none | none |
| ashmark_sergeant | actives | Accusation | {"name":"Accusation","description":"Accusation to allies: Names the accused and directs the patrol's focus fire.","narration_cue":"A barked name cracks across the patrol, and every blade turns.","recharge":{"kind":"round","uses":1},"audio":"ashmark-sergeant-accusation","kind":"accusation","properties":[]} | executable | accusation social focus/narration; no automatic healing or spell buff dice | combat_marks.resolve_mark_action; availability136; producer137 | none | none |
| cultist | attacks | Ritual Dagger | {"name":"Ritual Dagger","type":"melee","reach":5,"to_hit":4,"damage":"1d4+1","damage_type":"piercing","special":null,"audio":"cultist-ritual-dagger"} | executable | Base 1d4+1 piercing damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| cult_fanatic | attacks | Mace | {"name":"Mace","type":"melee","reach":5,"to_hit":4,"damage":"1d6","damage_type":"bludgeoning","special":null,"audio":"cult-fanatic-mace"} | executable | Base 1d6 bludgeoning damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| cult_fanatic | attacks | Inflict Wounds | {"name":"Inflict Wounds","type":"melee","reach":5,"to_hit":4,"damage":"2d8","damage_type":"necrotic","special":null,"audio":"cult-fanatic-inflict-wounds"} | executable | Base 2d8 necrotic damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| cult_fanatic | actives | Bless | {"name":"Bless","description":"Command to allies: Murmured fervor steadies the cultists' hands.","narration_cue":"A low hum of fervor passes from cultist to cultist.","recharge":{"kind":"round","uses":1},"audio":"cult-fanatic-bless","kind":"command","properties":["buff"]} | executable | command social focus/narration; no automatic healing or spell buff dice | combat_marks.resolve_mark_action; availability136; producer137 | none | none |
| cult_leader | attacks | Shadow Bolt | {"name":"Shadow Bolt","type":"ranged","reach":30,"to_hit":6,"damage":"2d6","damage_type":"necrotic","special":null,"audio":"cult-leader-shadow-bolt"} | executable | Base 2d6 necrotic damage; metadata137 | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| cult_leader | attacks | Hold Person | {"name":"Hold Person","type":"ranged","reach":60,"to_hit":0,"damage":"0","damage_type":"none","special":"Target WISDOM save DC 12 or paralyzed.","audio":"cult-leader-hold-person","applies_condition":"paralyzed","save":"wisdom","dc":12} | executable | Zero damage; WIS DC12 paralyzed | combat_enemy_action._resolve_enemy_condition_packet; producer137 | none | none |
| cult_leader | attacks | Dark Pulse | {"name":"Dark Pulse","type":"area","reach":15,"to_hit":0,"damage":"1d10","damage_type":"necrotic","special":null,"audio":"cult-leader-dark-pulse"} | executable | Base damage; area property137; area/range DM adjudicated | combat_packet._resolve_one_packet / check_resolution_attack.resolve_attack; producer137 | none | none |
| cult_leader | signature_ability | Mantle of Ruin | {"name":"Mantle of Ruin","description":"Shadow pours from the leader's hands, smothering the light and dragging cold through everything living nearby.","save":"constitution","narration_cue":"A low rushing hiss pours from the leader's hands before shadow smothers the light."} | narrative | Preserve name/description/save; sound-first cue135; DM signature options | combat_phase._boss_legendaries | No custom room/forced movement/area mechanical resolver | none |
| hollow_choir | attacks | Memory Scream | {"name":"Memory Scream","type":"area","reach":60,"to_hit":0,"damage":"3d8","damage_type":"psychic","special":"WIS save DC 18; failed save also Stunned 1 round. The Choir rips out and distorts a memory.","audio":"hlw_memory_scream","save":"WIS","dc":18,"resolution":"save","save_success_damage":"none","conditions_on_failure":[{"applies_condition":"stunned","duration":1}],"conditions_on_success":[]} | executable | 60 ft; WIS DC18; 3d8 psychic; Stunned duration1; success no damage | choir_actions.resolve_area / combat_enemy_action.resolve_save_damage_action | none | none |
| hollow_choir | attacks | Dissonant Chord | {"name":"Dissonant Chord","type":"ranged","reach":120,"to_hit":10,"damage":"2d10+6","damage_type":"psychic","special":"CON save DC 18 or Deafened 1 minute.","audio":"hlw_dissonant_chord","save":"CON","dc":18,"resolution":"hit_then_save","conditions_on_failure":[{"applies_condition":"deafened","duration":10}],"conditions_on_success":[]} | executable | 120 ft; hit then CON DC18; 2d10+6 psychic; Deafened duration10 | choir_actions.require_targets / combat_enemy_action.resolve_combined_attack_action | none | none |
| hollow_choir | passives | No Physical Form | {"name":"No Physical Form","description":"Immune to slashing, piercing, and bludgeoning; only psychic, radiant, thunder, or force harms it. Cannot be grappled, restrained, or targeted by touch spells.","narration_cue":"","recharge":null,"audio":null} | executable | psychic/radiant/thunder/force only; grapple/restraint immunity; touch spells refused | combat_damage_affinity / combat_support.apply_attack_result / choir_encounter.guard_declaration | none | none |
| hollow_choir | passives | Aura of Lost Voices | {"name":"Aura of Lost Voices","description":"Within 200 yards, WIS save DC 15 at each turn start or lose concentration. Insight, Perception, and Investigation have disadvantage outside combat.","narration_cue":"","recharge":null,"audio":null} | executable | 600 ft; turn start WIS DC15; concentration loss; outside-combat skill disadvantage | choir_encounter.turn_start / choir_scene.check_data | none | none |
| hollow_choir | passives | Memory Predator | {"name":"Memory Predator","description":"Gravitates toward strong fear, grief, love, or rage; emotionally engaged creatures become priority targets.","narration_cue":"","recharge":null,"audio":null} | narrative | strong emotion; priority targets | DM narration only | No automatic emotional target selection | none |
| hollow_choir | passives | Resonance Core | {"name":"Resonance Core","description":"Find the hidden core with DC 18 Perception or Arcana. Destroying the core destroys the Choir.","narration_cue":"","recharge":null,"audio":null} | executable | DC18 Perception/Arcana; Search/Exposed/Destroyed; owner-scoped persistence | choir_encounter.search / choir_scene.end | none | none |
| hollow_choir | actives | Stolen Melody | {"name":"Stolen Melody","description":"Recharge 5-6. Mimics a loved or lost voice. WIS save DC 20 or Charmed for 1d4 rounds, moving toward the voice. The DM speaks in that voice.","narration_cue":"","recharge":{"kind":"roll","die":6,"threshold":5},"audio":null,"kind":"charm","save":"WIS","dc":20,"duration_dice":"1d4","movement":"approach_source"} | mixed | recharge5-6; WIS DC20; Charmed duration1d4; approach source once per round; stolen voice | choir_actions.resolve_effect / choir_effects.approach | The DM speaks in the stolen voice; no automatic voice imitation | none |
| hollow_choir | actives | Cacophony | {"name":"Cacophony","description":"1/encounter. All within 60 ft make CON save DC 18: fail 4d8 thunder, Deafened, Stunned 1 round; success half damage and Deafened.","narration_cue":"","recharge":{"kind":"encounter","uses":1},"audio":null,"kind":"attack","type":"area","reach":60,"damage":"4d8","damage_type":"thunder","resolution":"save","save":"CON","dc":18,"save_success_damage":"half","conditions_on_failure":[{"applies_condition":"deafened","duration":10},{"applies_condition":"stunned","duration":1}],"conditions_on_success":[{"applies_condition":"deafened","duration":10}]} | executable | encounter uses1; 60 ft; CON DC18; 4d8 thunder; success half damage; Deafened both outcomes; Stunned failure only duration1 | choir_actions.resolve_area / combat_enemy_action.resolve_save_damage_action | none | none |
| hollow_choir | actives | Silence Void | {"name":"Silence Void","description":"1/encounter. 30 ft radius absolute silence for 3 rounds; no verbal spellcasting or communication.","narration_cue":"","recharge":{"kind":"encounter","uses":1},"audio":null,"kind":"silence","radius_ft":30,"rounds":3} | executable | encounter uses1; 30 ft; 3 rounds; verbal refusal before costs; legal player input remains usable | choir_effects.inflict_silence / choir_effects.advance_round | none | none |
| hollow_choir | reactions | Harmonic Shield | {"name":"Harmonic Shield","description":"When targeted by a spell with a verbal component, caster WIS save DC 16 or spell targets caster instead.","narration_cue":"","recharge":null,"audio":null,"kind":"spell_redirect","save":"WIS","dc":16,"trigger":"verbal_spell","redirect":"caster"} | executable | verbal spell; caster WIS DC16; redirect to caster; single real cast | choir_reaction.effective_declaration | none | none |
| hollow_choir | hollow | hollow | {"class":"named","corruption_aura":600,"resonance_on_death":5,"veil_effect":"Sound is weaponized; every voice in the zone, including companions, may be false.","vulnerable_to":["radiant","psychic","silence_effects"]} | mixed | 600 ft casting aura; death Resonance5; radiant/psychic double damage; silence suppresses one Choir turn; class/veil guidance | combat_hollow_resonance.cast_bonus / hollow_resonance.resolve_resonance_on_death / combat_damage_affinity / combat_support.apply_attack_result / choir_effects.exposure | Class and veil_effect are narrative guidance; raw corruption generation and microphone disabling are rejected | none |
| hollow_dustwing | attacks | Distortion Flutter | {"name":"Distortion Flutter","type":"melee","reach":5,"to_hit":4,"damage":"1","damage_type":"necrotic","special":"No real damage. On hit: target has disadvantage on next Perception check","audio":"hlw_distortion_flutter"} | mixed | Executable base 1 necrotic damage (real 1d1+0); next Perception disadvantage remains DM-narrated | combat_packet / check_resolution_attack.resolve_attack | The prose says no real damage, but the structured damage field is authoritative; no automatic Perception rider | none |
| hollow_dustwing | actives | Blinding Swarm | {"name":"Blinding Swarm","description":"All creatures in 10 ft: DEX save DC 10 or Blinded for 1 round. The swarm coalesces into a disorienting cloud.","narration_cue":"The swarm coalesces into a disorienting cloud.","recharge":"1/encounter","audio":null} | DM-narrated | All creatures in 10 ft: DEX save DC 10 or Blinded for 1 round. The swarm coalesces into a disorienting cloud. | DM narration | No automatic mechanical consumer | none |
| hollow_dustwing | passives | Swarm Signal | {"name":"Swarm Signal","description":"Where dustwings gather, stronger Hollow follows within 1d4 hours. DM receives a staging cue to prepare the next encounter.","narration_cue":"","recharge":null,"audio":null} | DM-narrated | Where dustwings gather, stronger Hollow follows within 1d4 hours. DM receives a staging cue to prepare the next encounter. | DM narration | No automatic mechanical consumer | none |
| hollow_dustwing | passives | High-Frequency Whine | {"name":"High-Frequency Whine","description":"All creatures within 30 ft: -1 to Concentration checks. Stacks with multiple dustwings (max -3).","narration_cue":"","recharge":null,"audio":null} | DM-narrated | All creatures within 30 ft: -1 to Concentration checks. Stacks with multiple dustwings (max -3). | DM narration | No automatic mechanical consumer | none |
| hollow_dustwing | passives | Drawn to Life | {"name":"Drawn to Life","description":"Dustwings cluster around the creature with the highest current HP in range.","narration_cue":"","recharge":null,"audio":null} | DM-narrated | Dustwings cluster around the creature with the highest current HP in range. | DM narration | No automatic mechanical consumer | none |
| hollow_dustwing | hollow | hollow | {"class":"drift","corruption_aura":0,"resonance_on_death":0,"veil_effect":"Barely perceptible high-frequency whine. Faint melodic patterns almost resolve into language but never quite do.","vulnerable_to":["fire","area_damage"]} | mixed | Aura radius 0 ft; death Resonance 0; typed vulnerabilities execute; class, veil and non-type selectors remain guidance | combat_hollow_resonance.cast_bonus / hollow_resonance.resolve_resonance_on_death | Class, veil_effect and non-type vulnerability selectors remain DM guidance; damage-type affinities execute at the HP boundary | none |
| hollow_weaver | attacks | Spatial Lash | {"name":"Spatial Lash","type":"melee","reach":15,"to_hit":4,"damage":"1d6+2","damage_type":"force","special":"The space between the weaver and target compresses violently","audio":"hlw_spatial_lash"} | mixed | Executable 1d6+2 force damage at 15 ft; space-compression prose is narration | combat_packet / check_resolution_attack.resolve_attack | No automatic position rewriting from attack prose | none |
| hollow_weaver | actives | Rearrange | {"name":"Rearrange","description":"Shift one doorway, corridor, or passage within 30 ft to a different real location. Creatures in the passage arrive at the new destination.","narration_cue":"","recharge":"1/round","audio":null} | DM-narrated | Shift one doorway, corridor, or passage within 30 ft to a different real location. Creatures in the passage arrive at the new destination. | Architect sprint: position-rewriting terrain | No automatic mechanical consumer | none |
| hollow_weaver | actives | Spatial Fold | {"name":"Spatial Fold","description":"Target within 30 ft: WIS save DC 13 or teleport 30 ft in random direction. If destination is solid matter, take 2d6 force and move to nearest open space.","narration_cue":"","recharge":"5-6","audio":null} | DM-narrated | Target within 30 ft: WIS save DC 13 or teleport 30 ft in random direction. If destination is solid matter, take 2d6 force and move to nearest open space. | Architect sprint: position-rewriting terrain | No automatic mechanical consumer | none |
| hollow_weaver | passives | Spatial Distortion | {"name":"Spatial Distortion","description":"Warps space in a 30 ft radius. Ranged attacks have disadvantage. Movement through the zone costs double; terrain is perception-based, not physical.","narration_cue":"","recharge":null,"audio":null} | DM-narrated | Warps space in a 30 ft radius. Ranged attacks have disadvantage. Movement through the zone costs double; terrain is perception-based, not physical. | DM narration | No automatic mechanical consumer | none |
| hollow_weaver | passives | Anchored | {"name":"Anchored","description":"Attaches to a surface and does not move voluntarily. It must be approached.","narration_cue":"","recharge":null,"audio":null} | DM-narrated | Attaches to a surface and does not move voluntarily. It must be approached. | DM narration | No automatic mechanical consumer | none |
| hollow_weaver | passives | Fragile Form | {"name":"Fragile Form","description":"Vulnerable to all physical damage. Easy to kill if reached.","narration_cue":"","recharge":null,"audio":null} | executable | Vulnerable to all physical damage. Easy to kill if reached. | combat_damage_affinity / combat_support.apply_attack_result | none | none |
| hollow_weaver | hollow | hollow | {"class":"rend","corruption_aura":30,"resonance_on_death":1,"veil_effect":"Reverb characteristics change — small rooms echo like cathedrals, large spaces go acoustically dead. The player's own footsteps sound wrong.","vulnerable_to":["physical_damage"]} | mixed | Aura radius 30 ft; death Resonance 1; typed vulnerabilities execute; class, veil and non-type selectors remain guidance | combat_hollow_resonance.cast_bonus / hollow_resonance.resolve_resonance_on_death | Class, veil_effect and non-type vulnerability selectors remain DM guidance; damage-type affinities execute at the HP boundary | none |

Structured recharge is `{kind: "roll", die: 6, threshold: 5}`, `{kind: "encounter", uses: 1}`, or `{kind: "round", uses: 1}`. Thresholds are integers 1–6; uses are positive integers. Attacks may carry boolean `advantage`. Typed condition-only actives require positive integer `duration`; legacy encounter attack duration remains optional. Executable active kinds are `attack`, `healing`, and `prepare_attack`; social `command` and `accusation` and untyped narrative abilities retain nullable textual recharge. Healing accepts positive `NdM` with an optional nonnegative `+bonus`. Preparation carries `advantage: true` and a known-condition `on_hit` rider with positive integer duration. Every present catalog signature requires a nonblank cue; legacy encounter-template signatures remain cue-optional until story-138.

Faction habitats: Ashmark soldiers and sergeants use `grassland`, `farmland`; cultists, cult fanatics and cult leaders use `underground`, `village`, `city`.

## Encounter Creature Stat Blocks

These authored spec blocks adapt the eight encounter-only enemy types. All eight are catalog rows; encounter templates retain their flat combat entries.

### Hollowed Scout

```json
{
  "terrains": ["ancient_forest", "forest", "grassland", "mountain", "coast", "wetland", "underground", "farmland", "village", "city"],
  "id": "hollowed_scout",
  "name": "Hollowed Scout",
  "category": "hollow",
  "tier": 2,
  "home_region": "ashmark",
  "regions": [
    "ashmark",
    "greyvale"
  ],
  "description": "A scout returned from the Veil with practiced footwork and an empty voice.",
  "level": 5,
  "hp": 24,
  "ac": 13,
  "speed": 30,
  "attributes": {
    "STR": 15,
    "DEX": 14,
    "CON": 14,
    "INT": 8,
    "WIS": 12,
    "CHA": 4
  },
  "save_proficiencies": [
    "CON",
    "WIS"
  ],
  "attacks": [
    {
      "name": "Corrupted Blade",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d4",
      "damage_type": "slashing",
      "special": null,
      "audio": "hollowed-scout-corrupted-blade"
    },
    {
      "name": "Hollow Echo",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d4",
      "damage_type": "psychic",
      "special": null,
      "audio": "hollowed-scout-hollow-echo"
    },
    {
      "name": "Relentless Advance",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d4",
      "damage_type": "bludgeoning",
      "special": null,
      "audio": "hollowed-scout-relentless-advance"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "hollow": {
    "class": "rend",
    "corruption_aura": 30,
    "resonance_on_death": 2,
    "veil_effect": "Nearby voices fall half a beat out of step, and the Veil frays along its route.",
    "vulnerable_to": [
      "radiant",
      "blessed_weapons",
      "turn_undead_hollow"
    ]
  },
  "behavior": {
    "tactics": "Presses the nearest isolated target, alternating sword cuts with disorienting echoes.",
    "morale": "Fights to destruction.",
    "group_size": "pair",
    "environment": [
      "ashmark",
      "greyvale"
    ]
  },
  "narration": {
    "first_sighting": "Wrong footsteps scrape the stone before a familiar scout steps into view.",
    "attack_cue": "A blade whistles through the air over the scrape of a boot.",
    "wounded_cue": "A hollow rasp leaks from the rents in its armor.",
    "death_cue": "A brittle crack sounds as the scout folds into ash.",
    "ambient_cue": "A scrape of uneven footsteps carries along an empty route."
  },
  "audio": {
    "ambient": "hollow_wrong_footsteps",
    "attack": "hollowed-scout-attack",
    "hit": "hollowed-scout-hit",
    "death": "hollowed-scout-death",
    "special": {}
  },
  "loot_table_id": "loot_hollow_rend",
  "xp_reward": 125
}
```

### Hollow Wisp

```json
{
  "terrains": ["ancient_forest", "forest", "grassland", "mountain", "coast", "wetland", "underground", "farmland", "village", "city"],
  "id": "hollow_wisp",
  "name": "Hollow Wisp",
  "category": "hollow",
  "tier": 1,
  "home_region": "underground",
  "regions": [
    "underground",
    "greyvale"
  ],
  "description": "A thin drift of stolen warmth that gathers around living breath.",
  "level": 3,
  "hp": 18,
  "ac": 12,
  "speed": 40,
  "attributes": {
    "STR": 1,
    "DEX": 16,
    "CON": 10,
    "INT": 12,
    "WIS": 14,
    "CHA": 10
  },
  "save_proficiencies": [
    "CON",
    "WIS"
  ],
  "attacks": [
    {
      "name": "Draining Touch",
      "type": "ranged",
      "reach": 30,
      "to_hit": 4,
      "damage": "2d6",
      "damage_type": "necrotic",
      "special": null,
      "audio": "hollow-wisp-draining-touch"
    },
    {
      "name": "Hollow Drain",
      "type": "ranged",
      "reach": 30,
      "to_hit": 4,
      "damage": "1d8",
      "damage_type": "necrotic",
      "special": null,
      "audio": "hollow-wisp-hollow-drain"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "hollow": {
    "class": "drift",
    "corruption_aura": 15,
    "resonance_on_death": 1,
    "veil_effect": "Warmth bleeds from the air around it, and the Veil thins wherever it lingers.",
    "vulnerable_to": [
      "radiant",
      "fire",
      "area_damage"
    ]
  },
  "behavior": {
    "tactics": "Slips past a front line to drain exposed casters.",
    "morale": "Dissipates only when destroyed.",
    "group_size": "pair",
    "environment": [
      "underground",
      "greyvale"
    ]
  },
  "narration": {
    "first_sighting": "A thin hum gathers near the floor, carrying the smell of cold iron.",
    "attack_cue": "A hiss follows its touch as warmth drains from skin.",
    "wounded_cue": "The hum stutters and a sharp ozone smell escapes it.",
    "death_cue": "A soft crack breaks the silence as the wisp vanishes.",
    "ambient_cue": "A faint whine circles the room without a source."
  },
  "audio": {
    "ambient": "hollow_whisper",
    "attack": "hollow-wisp-attack",
    "hit": "hollow-wisp-hit",
    "death": "hollow-wisp-death",
    "special": {}
  },
  "loot_table_id": "loot_hollow_drift",
  "xp_reward": 40
}
```

### Hollow Warden

```json
{
  "terrains": ["ancient_forest", "forest", "grassland", "mountain", "coast", "wetland", "underground", "farmland", "village", "city"],
  "id": "hollow_warden",
  "name": "Hollow Warden",
  "category": "hollow",
  "tier": 2,
  "home_region": "underground",
  "regions": [
    "underground"
  ],
  "description": "A fixed guardian that folds the space around a ruined threshold.",
  "level": 7,
  "hp": 55,
  "ac": 15,
  "speed": 25,
  "attributes": {
    "STR": 16,
    "DEX": 10,
    "CON": 16,
    "INT": 12,
    "WIS": 14,
    "CHA": 8
  },
  "save_proficiencies": [
    "CON",
    "WIS"
  ],
  "attacks": [
    {
      "name": "Void Lash",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "2d6",
      "damage_type": "necrotic",
      "special": null,
      "audio": "hollow-warden-void-lash"
    },
    {
      "name": "Reality Fracture",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d8",
      "damage_type": "psychic",
      "special": null,
      "audio": "hollow-warden-reality-fracture"
    },
    {
      "name": "Absorb",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d6",
      "damage_type": "necrotic",
      "special": "Healing: regain HP equal to damage dealt.",
      "audio": "hollow-warden-absorb",
      "self_heal": "damage_dealt"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "signature_ability": {
    "name": "Reality Collapse",
    "description": "The Warden tears the room in two and for a heartbeat both versions overlap; anyone caught between them must steady their mind or be flung to the ground.",
    "save": "wisdom",
    "narration_cue": "A thunderous crack splits the room before overlapping walls wrench apart."
  },
  "hollow": {
    "class": "rend",
    "corruption_aura": 30,
    "resonance_on_death": 2,
    "veil_effect": "The Veil folds around its ward, so the guarded room holds two overlapping versions of itself.",
    "vulnerable_to": [
      "radiant",
      "blessed_weapons",
      "divine"
    ]
  },
  "behavior": {
    "tactics": "Holds a doorway, lashes at intruders and feeds on wounded targets.",
    "morale": "Never abandons its ward.",
    "group_size": "solitary",
    "environment": [
      "underground"
    ]
  },
  "narration": {
    "first_sighting": "A deep metallic groan rolls through the ruined doorway.",
    "attack_cue": "A void lash snaps and the air falls silent.",
    "wounded_cue": "A grinding pulse beats unevenly beneath the stone.",
    "death_cue": "A heavy crack splits the stillness as the Warden unravels.",
    "ambient_cue": "A low hum throbs behind the walls."
  },
  "audio": {
    "ambient": "hollow_deep_resonance",
    "attack": "hollow-warden-attack",
    "hit": "hollow-warden-hit",
    "death": "hollow-warden-death",
    "special": {
      "Reality Collapse": "hollow-warden-signature"
    }
  },
  "loot_table_id": "loot_hollow_warden",
  "xp_reward": 200
}
```

### Ashmark Soldier

```json
{
  "terrains": ["grassland", "farmland"],
  "id": "ashmark_soldier",
  "name": "Ashmark Soldier",
  "category": "humanoid",
  "tier": 2,
  "home_region": "ashmark",
  "regions": [
    "ashmark"
  ],
  "description": "A drilled Ashmark infantry fighter with a sword and shield.",
  "level": 5,
  "hp": 28,
  "ac": 13,
  "speed": 30,
  "attributes": {
    "STR": 14,
    "DEX": 12,
    "CON": 14,
    "INT": 10,
    "WIS": 11,
    "CHA": 10
  },
  "save_proficiencies": [
    "STR"
  ],
  "attacks": [
    {
      "name": "Longsword",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "1d8+2",
      "damage_type": "slashing",
      "special": null,
      "audio": "ashmark-soldier-longsword"
    },
    {
      "name": "Shield Bash",
      "type": "melee",
      "reach": 5,
      "to_hit": 0,
      "damage": "0",
      "damage_type": "none",
      "special": "Target STRENGTH save DC 12 or prone.",
      "audio": "ashmark-soldier-shield-bash",
      "applies_condition": "prone",
      "save": "strength",
      "dc": 12
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "hollow": null,
  "behavior": {
    "tactics": "Keeps formation and bashes a foe prone for the next soldier.",
    "morale": "Withdraws on the sergeant’s order or when outnumbered.",
    "group_size": "patrol_3_5",
    "environment": [
      "ashmark"
    ]
  },
  "narration": {
    "first_sighting": "Shield rims clatter in step before the patrol rounds the corner.",
    "attack_cue": "Steel clatters against a guard as the soldier drives forward.",
    "wounded_cue": "A labored breath slips through the soldier’s helm.",
    "death_cue": "Armor rattles against the ground as the soldier falls.",
    "ambient_cue": "Boots scrape in a measured patrol rhythm beyond the door."
  },
  "audio": {
    "ambient": "ashmark_soldier_advance",
    "attack": "ashmark-soldier-attack",
    "hit": "ashmark-soldier-hit",
    "death": "ashmark-soldier-death",
    "special": {}
  },
  "loot_table_id": "loot_humanoid_soldier",
  "xp_reward": 100
}
```

### Ashmark Sergeant

```json
{
  "terrains": ["grassland", "farmland"],
  "id": "ashmark_sergeant",
  "name": "Ashmark Sergeant",
  "category": "humanoid",
  "tier": 2,
  "home_region": "ashmark",
  "regions": [
    "ashmark"
  ],
  "description": "An Ashmark patrol commander whose orders concentrate the line.",
  "level": 6,
  "hp": 38,
  "ac": 14,
  "speed": 30,
  "attributes": {
    "STR": 15,
    "DEX": 12,
    "CON": 15,
    "INT": 11,
    "WIS": 12,
    "CHA": 13
  },
  "save_proficiencies": [
    "STR"
  ],
  "attacks": [
    {
      "name": "Greatsword",
      "type": "melee",
      "reach": 5,
      "to_hit": 6,
      "damage": "2d6+2",
      "damage_type": "slashing",
      "special": null,
      "audio": "ashmark-sergeant-greatsword"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [
    {
      "name": "Rally",
      "description": "Command to allies: A sharp command steadies the line and sharpens their focus fire.",
      "narration_cue": "A sharp whistle snaps the line back into step.",
      "recharge": {
        "kind": "round",
        "uses": 1
      },
      "audio": "ashmark-sergeant-rally",
      "kind": "command",
      "properties": [
        "buff"
      ]
    },
    {
      "name": "Accusation",
      "description": "Accusation to allies: Names the accused and directs the patrol's focus fire.",
      "narration_cue": "A barked name cracks across the patrol, and every blade turns.",
      "recharge": {
        "kind": "round",
        "uses": 1
      },
      "audio": "ashmark-sergeant-accusation",
      "kind": "accusation",
      "properties": []
    }
  ],
  "reactions": [],
  "hollow": null,
  "behavior": {
    "tactics": "Marks a target, rallies allies and closes with a greatsword.",
    "morale": "Orders retreat if the patrol loses half its strength.",
    "group_size": "one_per_patrol",
    "environment": [
      "ashmark"
    ]
  },
  "narration": {
    "first_sighting": "A sharp whistle cuts across the patrol’s marching cadence.",
    "attack_cue": "A sharp whistle rises over the greatsword’s swing.",
    "wounded_cue": "A rough rasp interrupts the next command.",
    "death_cue": "A sword clatters down as the sergeant falls silent.",
    "ambient_cue": "Clipped commands rasp through the camp."
  },
  "audio": {
    "ambient": "ashmark_sergeant_order",
    "attack": "ashmark-sergeant-attack",
    "hit": "ashmark-sergeant-hit",
    "death": "ashmark-sergeant-death",
    "special": {
      "Rally": "ashmark-sergeant-rally",
      "Accusation": "ashmark-sergeant-accusation"
    }
  },
  "loot_table_id": "loot_humanoid_soldier",
  "xp_reward": 150
}
```

### Cultist

```json
{
  "terrains": ["underground", "village", "city"],
  "id": "cultist",
  "name": "Cultist",
  "category": "humanoid",
  "tier": 1,
  "home_region": "greyvale",
  "regions": [
    "greyvale",
    "ashmark"
  ],
  "description": "A nervous initiate carrying a notched ritual dagger.",
  "level": 1,
  "hp": 10,
  "ac": 11,
  "speed": 30,
  "attributes": {
    "STR": 11,
    "DEX": 12,
    "CON": 11,
    "INT": 10,
    "WIS": 11,
    "CHA": 10
  },
  "save_proficiencies": [
    "WIS"
  ],
  "attacks": [
    {
      "name": "Ritual Dagger",
      "type": "melee",
      "reach": 5,
      "to_hit": 4,
      "damage": "1d4+1",
      "damage_type": "piercing",
      "special": null,
      "audio": "cultist-ritual-dagger"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "hollow": null,
  "behavior": {
    "tactics": "Surrounds a distracted target while senior cultists chant.",
    "morale": "Flees when the leader falls.",
    "group_size": "cell_3_6",
    "environment": [
      "greyvale",
      "ashmark"
    ]
  },
  "narration": {
    "first_sighting": "A nervous rasp leaks from the chamber before the initiate appears.",
    "attack_cue": "A dagger scrapes stone as the cultist lunges.",
    "wounded_cue": "A ragged breath breaks the ritual chant.",
    "death_cue": "A metal blade clatters away from the fallen cultist.",
    "ambient_cue": "A low rasp repeats the same broken prayer."
  },
  "audio": {
    "ambient": "cult_murmur",
    "attack": "cultist-attack",
    "hit": "cultist-hit",
    "death": "cultist-death",
    "special": {}
  },
  "loot_table_id": "loot_humanoid_cultist",
  "xp_reward": 20
}
```

### Cult Fanatic

```json
{
  "terrains": ["underground", "village", "city"],
  "id": "cult_fanatic",
  "name": "Cult Fanatic",
  "category": "humanoid",
  "tier": 1,
  "home_region": "greyvale",
  "regions": [
    "greyvale",
    "ashmark"
  ],
  "description": "A ritual enforcer who channels fervor through touch and command.",
  "level": 3,
  "hp": 19,
  "ac": 13,
  "speed": 30,
  "attributes": {
    "STR": 11,
    "DEX": 12,
    "CON": 13,
    "INT": 12,
    "WIS": 15,
    "CHA": 13
  },
  "save_proficiencies": [
    "WIS"
  ],
  "attacks": [
    {
      "name": "Mace",
      "type": "melee",
      "reach": 5,
      "to_hit": 4,
      "damage": "1d6",
      "damage_type": "bludgeoning",
      "special": null,
      "audio": "cult-fanatic-mace"
    },
    {
      "name": "Inflict Wounds",
      "type": "melee",
      "reach": 5,
      "to_hit": 4,
      "damage": "2d8",
      "damage_type": "necrotic",
      "special": null,
      "audio": "cult-fanatic-inflict-wounds"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [
    {
      "name": "Bless",
      "description": "Command to allies: Murmured fervor steadies the cultists' hands.",
      "narration_cue": "A low hum of fervor passes from cultist to cultist.",
      "recharge": {
        "kind": "round",
        "uses": 1
      },
      "audio": "cult-fanatic-bless",
      "kind": "command",
      "properties": [
        "buff"
      ]
    }
  ],
  "reactions": [],
  "hollow": null,
  "behavior": {
    "tactics": "Blesses allies before closing to deliver necrotic wounds.",
    "morale": "Fights to death while the leader stands.",
    "group_size": "pair_in_cell",
    "environment": [
      "greyvale",
      "ashmark"
    ]
  },
  "narration": {
    "first_sighting": "A steady chant fills the hall with the smell of tallow.",
    "attack_cue": "A mace thuds as the chant rises into a shout.",
    "wounded_cue": "The chant catches on a wet breath.",
    "death_cue": "A final syllable rasps out as the fanatic drops.",
    "ambient_cue": "A low hum of blessing threads through the room."
  },
  "audio": {
    "ambient": "cult_chant",
    "attack": "cult-fanatic-attack",
    "hit": "cult-fanatic-hit",
    "death": "cult-fanatic-death",
    "special": {
      "Bless": "cult-fanatic-bless"
    }
  },
  "loot_table_id": "loot_humanoid_cultist",
  "xp_reward": 45
}
```

### Cult Leader

```json
{
  "terrains": ["underground", "village", "city"],
  "id": "cult_leader",
  "name": "Cult Leader",
  "category": "humanoid",
  "tier": 2,
  "home_region": "greyvale",
  "regions": [
    "greyvale",
    "ashmark"
  ],
  "description": "A cell leader who shapes shadow into bolts and a suffocating mantle.",
  "level": 8,
  "hp": 48,
  "ac": 14,
  "speed": 30,
  "attributes": {
    "STR": 9,
    "DEX": 14,
    "CON": 13,
    "INT": 16,
    "WIS": 13,
    "CHA": 14
  },
  "save_proficiencies": [
    "WIS"
  ],
  "attacks": [
    {
      "name": "Shadow Bolt",
      "type": "ranged",
      "reach": 30,
      "to_hit": 6,
      "damage": "2d6",
      "damage_type": "necrotic",
      "special": null,
      "audio": "cult-leader-shadow-bolt"
    },
    {
      "name": "Hold Person",
      "type": "ranged",
      "reach": 60,
      "to_hit": 0,
      "damage": "0",
      "damage_type": "none",
      "special": "Target WISDOM save DC 12 or paralyzed.",
      "audio": "cult-leader-hold-person",
      "applies_condition": "paralyzed",
      "save": "wisdom",
      "dc": 12
    },
    {
      "name": "Dark Pulse",
      "type": "area",
      "reach": 15,
      "to_hit": 0,
      "damage": "1d10",
      "damage_type": "necrotic",
      "special": null,
      "audio": "cult-leader-dark-pulse"
    }
  ],
  "multiattack": null,
  "passives": [],
  "actives": [],
  "reactions": [],
  "signature_ability": {
    "name": "Mantle of Ruin",
    "description": "Shadow pours from the leader's hands, smothering the light and dragging cold through everything living nearby.",
    "save": "constitution",
    "narration_cue": "A low rushing hiss pours from the leader's hands before shadow smothers the light."
  },
  "hollow": null,
  "behavior": {
    "tactics": "Pins one intruder with Hold Person and strikes clustered foes with dark force.",
    "morale": "Fights until the cell breaks, then escapes if possible.",
    "group_size": "one_per_cell",
    "environment": [
      "greyvale",
      "ashmark"
    ]
  },
  "narration": {
    "first_sighting": "A measured hum silences the cell’s whispers.",
    "attack_cue": "A hiss of cold air follows the shadow bolt.",
    "wounded_cue": "The incantation falters between painful breaths.",
    "death_cue": "A hollow crack sounds as the mantle gutters out.",
    "ambient_cue": "A soft rasp carries beyond the closed door."
  },
  "audio": {
    "ambient": "cult_leader_incant",
    "attack": "cult-leader-attack",
    "hit": "cult-leader-hit",
    "death": "cult-leader-death",
    "special": {
      "Mantle of Ruin": "cult-leader-signature"
    }
  },
  "loot_table_id": "loot_cult_leader",
  "xp_reward": 180
}
```
