import { SQL } from "bun";
import { captureCraftBlessing } from "./activity_crafting_patron.ts";
import { consumeMaterials } from "./inventory_allocation.ts";
import { inventorySnapshot } from "./inventory_snapshot.ts";
import { sql } from "./db.ts";
import { logError } from "./env.ts";
import {
  VALID_ACTIVITY_TYPES,
  getTrainingProgram,
  getErrandTemplate,
} from "./activity_templates.ts";
import { getRecipe, recipeMaterialIds, craftingDurationSeconds } from "./recipes.ts";
import { isSpellTierUnlocked } from "@divineruin/shared";
import { validateErrandDispatch } from "./errand_risk.ts";
import { accessibleWorkspaceTier } from "./workspace.ts";
import { startTrainingCycle } from "./training_state_machine.ts";
import { resolveAssignedCompanion } from "./assigned_companion.ts";
import { getSpell } from "./spells.ts";
import { getArchetypeChassis } from "./archetypes.ts";
import { parseJsonb } from "./parse-jsonb.ts";

function randomInt(min: number, max: number): number {
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function makeActivityId(prefix: string): string {
  return `${prefix}_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
}

export async function handleCreateActivity(req: Request, playerId: string): Promise<Response> {
  try {
    const body = (await req.json().catch(() => null)) as {
      type?: string;
      parameters?: Record<string, unknown>;
    } | null;

    if (!body?.type) {
      return Response.json({ error: "type is required" }, { status: 400 });
    }

    if (!VALID_ACTIVITY_TYPES.has(body.type)) {
      return Response.json({ error: "Invalid activity type" }, { status: 400 });
    }

    // Capture into a const so the narrowed string type survives into the
    // sql.begin() async closures below (TS widens body.type back to
    // string | undefined across the closure boundary otherwise).
    const activityType = body.type;
    const params = body.parameters ?? {};

    // Training uses its own table and transaction — handle separately and return early
    if (body.type === "training") {
      const programId = params.program_id as string | undefined;
      if (!programId) {
        return Response.json({ error: "program_id is required for training" }, { status: 400 });
      }
      const program = getTrainingProgram(programId);
      if (!program) {
        return Response.json({ error: "Unknown training program" }, { status: 400 });
      }

      const rawSpellId = params.spell_id;
      if (rawSpellId !== undefined && (typeof rawSpellId !== "string" || rawSpellId.length === 0)) {
        return Response.json({ error: "spell_id must be a non-empty string" }, { status: 400 });
      }
      const spellId = rawSpellId;
      const isSpellProgram = program.training_activity_type.startsWith("spell_");
      if (!isSpellProgram && spellId !== undefined) {
        return Response.json({ error: "Non-spell training forbids spell_id" }, { status: 400 });
      }
      if (isSpellProgram) {
        if (spellId === undefined) {
          return Response.json(
            { error: "spell_id is required for spell training" },
            { status: 400 },
          );
        }
        let spell: ReturnType<typeof getSpell>;
        try {
          spell = getSpell(spellId);
        } catch {
          return Response.json({ error: `Unknown spell: ${spellId}` }, { status: 400 });
        }
        if (program.training_activity_type !== `spell_${spell.spell_tier}`) {
          return Response.json(
            { error: "Spell tier does not match the training program" },
            { status: 400 },
          );
        }

        const playerRows = await sql<{ class: string | null; level: string | null }[]>`
          SELECT data->>'class' AS class, data->>'level' AS level
          FROM players WHERE player_id = ${playerId}
        `;
        const archetypeId = playerRows[0]?.class;
        const level = Number(playerRows[0]?.level);
        const chassis = archetypeId ? getArchetypeChassis(archetypeId) : undefined;
        if (
          !chassis ||
          !Number.isInteger(level) ||
          level < 1 ||
          (chassis.magic_source !== "cross" && chassis.magic_source !== spell.source)
        ) {
          return Response.json(
            { error: `${archetypeId ?? "Player"} cannot study ${spellId}` },
            { status: 400 },
          );
        }
        if (!isSpellTierUnlocked(chassis, spell.spell_tier, level)) {
          return Response.json(
            { error: `${spell.spell_tier} spells are not available at level ${level}` },
            { status: 400 },
          );
        }
        const knownRows = await sql<{ spell_id: string }[]>`
          SELECT spell_id FROM character_spells
          WHERE player_id = ${playerId} AND spell_id = ${spellId}
        `;
        if (knownRows.length > 0) {
          return Response.json({ error: `Player already knows ${spellId}` }, { status: 400 });
        }
      }

      const txnResult = await sql.begin(async (tx) => {
        const [{ slot }] = await tx<[{ slot: string }]>`
          SELECT claim_activity_slot(${playerId}, ${activityType}) AS slot
        `;

        const now = new Date();
        const cycle = startTrainingCycle(program.training_activity_type, now);
        const activityId = makeActivityId("train");

        const data = {
          slot,
          program_id: program.id,
          program_name: program.name,
          first_half_seconds: cycle.first_half_seconds,
          stat: program.stat,
          skill: program.skill ?? null,
          dc: program.dc,
          mentor_id: program.mentor_id,
          ...(isSpellProgram ? { spell_id: spellId } : {}),
        };

        await tx`
          INSERT INTO training_activities (id, player_id, activity_type, state, data, transition_at)
          VALUES (${activityId}, ${playerId}, ${program.training_activity_type}, ${cycle.state}, ${data}, ${cycle.transition_at})
        `;

        return { activityId, state: cycle.state, transitionAt: cycle.transition_at } as const;
      });

      return Response.json({
        activity_id: txnResult.activityId,
        status: "in_progress",
        state: txnResult.state,
        transition_at: txnResult.transitionAt,
      });
    }

    // Crafting and companion_errand — both go through async_activities
    let durationMin: number;
    let durationMax: number;
    let activityParams: Record<string, unknown>;
    let materialsToConsume: string[] = [];
    if (body.type === "crafting") {
      const recipeId = params.recipe_id as string | undefined;
      if (!recipeId) {
        return Response.json({ error: "recipe_id is required for crafting" }, { status: 400 });
      }
      const recipe = getRecipe(recipeId);
      if (!recipe) {
        return Response.json({ error: "Unknown recipe" }, { status: 400 });
      }

      const duration = craftingDurationSeconds(recipe);
      materialsToConsume = recipeMaterialIds(recipe);

      // Capture the resolution gate inputs (story-005) so resolve_crafting can
      // re-check workspace access + tainted-Expert at completion — the live REST
      // path skips pre-flight, so these are its only gate evidence. Snapshot reads
      // outside the txn (parity with the in-memory recipe fetch); mirrors the
      // Python producer (crafting_tools.py) for a byte-identical parameters shape.
      // workspace_access is sorted so the stored JSONB is deterministic.
      const playerRows = await sql<
        {
          location_id: string | null;
          proficiencies: unknown;
          divine_favor: unknown;
        }[]
      >`
        SELECT data->>'location_id' AS location_id,
               data->'proficiencies' AS proficiencies, data->'divine_favor' AS divine_favor
        FROM players WHERE player_id = ${playerId}
      `;
      const blessing = captureCraftBlessing(playerRows[0]?.divine_favor);
      const durationMultiplier = blessing ? 0.75 : 1;
      durationMin = duration.min * durationMultiplier;
      durationMax = duration.max * durationMultiplier;
      const locationId = playerRows[0]?.location_id ?? "unknown";
      const parsedProficiencies = parseJsonb<unknown>(playerRows[0]?.proficiencies);
      const proficiencies = Array.isArray(parsedProficiencies) ? parsedProficiencies : [];

      const labRows = await sql<{ owned: number }[]>`
        SELECT 1 AS owned FROM player_inventory
        WHERE player_id = ${playerId} AND item_id = 'artificers_portable_lab' AND tainted = false
          AND COALESCE((data->>'quantity')::int, 1) >= 1
        LIMIT 1
      `;
      const hasPortableLab = labRows.length > 0;
      const workspaceAccess = [
        ...(await accessibleWorkspaceTier(playerId, locationId, { hasPortableLab })),
      ].sort();

      // Workspace gate (story-006, AC#3): reject before the txn — before any material
      // consumption — when the recipe's required workspace is not accessible. Exact-type
      // membership, matching the agent-tool pre-flight Check 3 (crafting_gates.workspace_accessible).
      if (!workspaceAccess.includes(recipe.workspace_required)) {
        return Response.json(
          { error: `no access to a ${recipe.workspace_required} workspace` },
          { status: 400 },
        );
      }

      // `tier <> 'untrained'` mirrors Python db_queries._hydrate_skill_tiers: a tier-less
      // INSERT leaves a row at the column DEFAULT, and honouring it would shadow the
      // proficiency fallback below and read a crafting-proficient character back as
      // untrained. Dropping it is lossless — untrained IS that fallback's floor.
      const skillRows = await sql<{ tier: string }[]>`
        SELECT tier FROM skill_advancement
        WHERE player_id = ${playerId} AND skill_id = 'crafting' AND tier <> 'untrained'
      `;
      const craftingTier =
        skillRows[0]?.tier ??
        (proficiencies.some(
          (proficiency) =>
            typeof proficiency === "string" && proficiency.toLowerCase() === "crafting",
        )
          ? "trained"
          : "untrained");

      // skill/npc_id are intentionally omitted — the resolver defaults them
      // (arcana / grimjaw_blacksmith). Per-recipe skill+NPC were dropped from the
      // M5.1 Recipe schema; revisit in M5.2 (decision crafting-check-skill).
      activityParams = {
        recipe_id: recipe.id,
        result_item_id: recipe.output_item,
        result_item_name: recipe.name,
        required_materials: materialsToConsume,
        dc: recipe.crafting_dc,
        workspace_required: recipe.workspace_required,
        workspace_access: workspaceAccess,
        crafting_tier: craftingTier,
        tainted_materials: recipe.tainted_materials,
        ...(blessing && { craft_blessing: blessing }),
      };
    } else {
      // companion_errand
      const errandType = params.errand_type as string | undefined;
      const destination = params.destination as string | undefined;
      if (!errandType) {
        return Response.json({ error: "errand_type is required" }, { status: 400 });
      }
      const template = getErrandTemplate(errandType);
      if (!template) {
        return Response.json({ error: "Unknown errand type" }, { status: 400 });
      }
      if (!destination) {
        return Response.json({ error: "destination is required" }, { status: 400 });
      }
      if (!template.valid_destinations.includes(destination)) {
        return Response.json({ error: "Invalid destination for errand type" }, { status: 400 });
      }

      // The blocked_companions gate is checked against the player's ASSIGNED companion.
      const assigned = await resolveAssignedCompanion(playerId, { requireMeeting: true });
      if (!assigned.ok) {
        return Response.json({ error: assigned.error }, { status: assigned.status });
      }
      const companionId = assigned.companionId;
      const claimedCompanionId = params.companion_id as string | undefined;
      if (claimedCompanionId && claimedCompanionId !== companionId) {
        return Response.json(
          {
            error: `${claimedCompanionId} is not this player's companion; the assigned companion is ${companionId}`,
          },
          { status: 400 },
        );
      }
      const validation = validateErrandDispatch(errandType, destination, companionId);
      if (!validation.valid) {
        return Response.json({ error: validation.error }, { status: 400 });
      }

      durationMin = template.duration_min_seconds;
      durationMax = template.duration_max_seconds;
      // Risk is rolled by the Python worker at resolution (ADR 0006), not here.
      activityParams = {
        errand_type: errandType,
        destination,
      };
    }

    // Atomic transaction: check slot availability, verify+consume materials, insert activity
    const txnResult = await sql.begin(async (tx) => {
      const [{ slot }] = await tx<[{ slot: string }]>`
        SELECT claim_activity_slot(${playerId}, ${activityType}) AS slot
      `;

      // Verify and consume materials atomically for crafting. materialsToConsume
      // is the recipe's material-id list flattened by quantity, so tally it into
      // required counts and check/decrement owned quantities — a recipe needing
      // 2 iron_ingot must not be craftable with 1 (debt 2f7e39e1806a).
      if (materialsToConsume.length > 0) {
        const error = await consumeMaterials(
          tx,
          playerId,
          materialsToConsume,
          activityParams.tainted_materials === true,
        );
        if (error) return { error } as const;
      }

      const now = new Date();
      const durationSeconds = randomInt(durationMin, durationMax);
      const resolveAt = new Date(now.getTime() + durationSeconds * 1000);
      const activityId = makeActivityId("activity");

      const data = {
        status: "in_progress",
        activity_type: activityType,
        slot,
        start_time: now.toISOString(),
        duration_min_seconds: durationMin,
        duration_max_seconds: durationMax,
        resolve_at: resolveAt.toISOString(),
        parameters: activityParams,
        outcome: null,
        narration_text: null,
        narration_audio_url: null,
        decision_options: null,
      };

      await tx`
        INSERT INTO async_activities (id, player_id, data)
        VALUES (${activityId}, ${playerId}, ${data})
      `;

      const snapshot =
        activityType === "crafting" ? await inventorySnapshot(playerId, tx) : undefined;
      return { activityId, resolveAt: resolveAt.toISOString(), snapshot } as const;
    });

    if ("error" in txnResult) {
      return Response.json({ error: txnResult.error }, { status: 400 });
    }

    return Response.json({
      activity_id: txnResult.activityId,
      status: "in_progress",
      resolve_at_estimate: txnResult.resolveAt,
      ...txnResult.snapshot,
    });
  } catch (err) {
    if (err instanceof SQL.PostgresError && err.errno === "P7501") {
      return Response.json({ error: err.message }, { status: 400 });
    }
    logError("[activities] create failed:", err);
    return Response.json({ error: "Internal server error" }, { status: 500 });
  }
}
