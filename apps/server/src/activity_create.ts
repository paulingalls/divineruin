import { validateAsyncActivityRow } from "./async_activity_row.ts";
import { validateTrainingActivityRow } from "./training_activity_row.ts";
import { SQL } from "bun";
import { inventorySnapshot } from "./inventory_snapshot.ts";
import { sql } from "./db.ts";
import { logError } from "./env.ts";
import {
  VALID_ACTIVITY_TYPES,
  getTrainingProgram,
  getErrandTemplate,
} from "./activity_templates.ts";
import { availableRecipes, unfinishedStudyIds } from "./activity-retirement.ts";
import { getRecipe, recipeMaterialIds } from "./recipes.ts";
import { displayName } from "@divineruin/shared";
import { resolveAssignedCompanion } from "./assigned_companion.ts";
import { readPlayerSpellTiers } from "./player_spell_tiers.ts";
import { getSpell } from "./spells.ts";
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
        if (
          spell.retired !== undefined &&
          !(await unfinishedStudyIds(playerId, [spell])).has(spellId)
        ) {
          return Response.json(
            { error: `Spell ${spellId} is retired and cannot be studied.` },
            { status: 400 },
          );
        }
        if (program.training_activity_type !== `spell_${spell.spell_tier}`) {
          return Response.json(
            { error: "Spell tier does not match the training program" },
            { status: 400 },
          );
        }

        const player = await readPlayerSpellTiers(playerId);
        if (!player.ok) return Response.json({ error: player.error }, { status: player.status });
        const { archetypeId, level, tiers, sources } = player;
        if (!sources.includes(spell.source)) {
          return Response.json(
            { error: `${archetypeId ?? "Player"} cannot study ${spellId}` },
            { status: 400 },
          );
        }
        if (!tiers.includes(spell.spell_tier)) {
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

        const [{ started }] = await tx<[{ started: unknown }]>`
          SELECT start_training_cycle(${program.training_activity_type}) AS started
        `;
        const cycle = parseJsonb<{
          state: string;
          first_half_seconds: number;
          transition_at: string;
        }>(started);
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

        await validateTrainingActivityRow({
          id: activityId,
          activity_type: program.training_activity_type,
          state: cycle.state,
          data,
        });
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

      if ((await availableRecipes(playerId, [recipe])).length === 0) {
        return Response.json(
          { error: `Recipe ${recipeId} is retired and cannot be crafted.` },
          { status: 400 },
        );
      }

      const [narrator] = await sql<{ id: string }[]>`
        SELECT id FROM npcs WHERE id = ${recipe.crafting_npc_id}
      `;
      if (!narrator) {
        return Response.json(
          {
            error: `Recipe ${recipeId}: crafting narrator '${recipe.crafting_npc_id}' is missing from seeded NPCs`,
          },
          { status: 400 },
        );
      }

      materialsToConsume = recipeMaterialIds(recipe);

      // The resolver uses the access snapshot captured at creation, even if a rental later expires.
      const [player] = await sql<{ proficiencies: unknown; workspace_access: string[] }[]>`
        SELECT data->'proficiencies' AS proficiencies,
               accessible_workspaces(player_id, data->>'location_id') AS workspace_access
        FROM players WHERE player_id = ${playerId}
      `;
      if (!player) throw new Error(`No player row for craft request (${playerId})`);
      durationMin = recipe.duration_min_seconds;
      durationMax = recipe.duration_max_seconds;
      const parsedProficiencies = parseJsonb<unknown>(player.proficiencies);
      const proficiencies = Array.isArray(parsedProficiencies) ? parsedProficiencies : [];

      const workspaceAccess = player.workspace_access;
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

      activityParams = {
        recipe_id: recipe.id,
        npc_id: recipe.crafting_npc_id,
        result_item_id: recipe.output_item,
        result_item_name: recipe.name,
        required_materials: materialsToConsume,
        dc: recipe.crafting_dc,
        workspace_required: recipe.workspace_required,
        workspace_access: workspaceAccess,
        crafting_tier: craftingTier,
        tainted_materials: recipe.tainted_materials,
      };
    } else {
      // companion_errand
      const errandType = params.errand_type as string | undefined;
      const destination = params.destination as string | undefined;
      if (!errandType) {
        return Response.json({ error: "errand_type is required" }, { status: 400 });
      }
      if (!destination) {
        return Response.json({ error: "destination is required" }, { status: 400 });
      }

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
      const [{ refusal }] = await sql<[{ refusal: string | null }]>`
        SELECT errand_dispatch_refusal(${errandType}, ${destination}, ${companionId}) AS refusal
      `;
      if (refusal !== null) {
        return Response.json({ error: refusal }, { status: 400 });
      }
      const template = getErrandTemplate(errandType);
      if (!template) {
        throw new Error(`Admitted errand template is missing from the catalog: ${errandType}`);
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

      let minSeconds = durationMin;
      let maxSeconds = durationMax;
      const parameters = { ...activityParams };
      if (activityType === "crafting") {
        const [{ bounds }] = await tx<[{ bounds: unknown }]>`
          SELECT blessed_craft_bounds(${playerId}, ${durationMin}::int, ${durationMax}::int) AS bounds
        `;
        const craft = parseJsonb<{
          duration_min_seconds: number;
          duration_max_seconds: number;
          craft_blessing?: Record<string, unknown>;
        }>(bounds);
        minSeconds = craft.duration_min_seconds;
        maxSeconds = craft.duration_max_seconds;
        if (craft.craft_blessing) parameters.craft_blessing = craft.craft_blessing;
      }

      if (materialsToConsume.length > 0) {
        const allocation = new Map<string, number>();
        for (const id of materialsToConsume) allocation.set(id, (allocation.get(id) ?? 0) + 1);
        const [{ shortfall }] = await tx<[{ shortfall: unknown }]>`
          SELECT consume_materials(${playerId}, ${Object.fromEntries(allocation)}::jsonb, ${activityParams.tainted_materials === true}) AS shortfall
        `;
        if (shortfall !== null) {
          const { item_id, need, have, stolen_held } = parseJsonb<{
            item_id: string;
            need: number;
            have: number;
            stolen_held: number;
          }>(shortfall);
          const reason = stolen_held > 0 ? ". Stolen materials cannot be used for crafting." : "";
          return {
            error: `Insufficient material: ${displayName(item_id)} (need ${need}, have ${have})${reason}`,
          } as const;
        }
      }

      const now = new Date();
      const durationSeconds = randomInt(minSeconds, maxSeconds);
      const resolveAt = new Date(now.getTime() + durationSeconds * 1000);
      const activityId = makeActivityId("activity");

      const data = {
        status: "in_progress",
        activity_type: activityType,
        slot,
        start_time: now.toISOString(),
        duration_min_seconds: minSeconds,
        duration_max_seconds: maxSeconds,
        resolve_at: resolveAt.toISOString(),
        parameters,
        outcome: null,
        narration_text: null,
        narration_audio_url: null,
        decision_options: null,
      };

      await validateAsyncActivityRow(activityId, data);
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
