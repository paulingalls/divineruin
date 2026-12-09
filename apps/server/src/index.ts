import { errorLine } from "./error-line.ts";
import "./config.ts";
import { validateMediaDir } from "./media-dir.ts";
import { handleGetInventory } from "./inventory-api.ts";
import { serve } from "bun";
import { handleHealth } from "./health.ts";
import { handleLivekitToken } from "./livekit.ts";
import { handleCreateInvite, handleRedeemInvite } from "./invite.ts";
import { handleGetCharacter } from "./character.ts";
import { handleRepairQuote } from "./repair.ts";
import { handleRequestCode, handleVerifyCode, handleGetMe, requireAuth } from "./auth.ts";
import { handleJoinWaitlist } from "./waitlist.ts";
import { handlePreflight, withCors } from "./middleware.ts";
import { checkRateLimit, clientIP } from "./rate-limit.ts";
import { handleCreateActivity } from "./activity_create.ts";
import {
  handleListActivities,
  handleGetActivity,
  handleActivityDecision,
  handleAudioFile,
} from "./activities.ts";
import { handleGetSessionRecap } from "./session-recap.ts";
import { handleGetCatchUpFeed } from "./catchup.ts";
import { handleImageAsset } from "./image-assets.ts";
import { handleGenerateImage } from "./image-gen-api.ts";
import { sql } from "./db.ts";
import { handleGetActivityTemplates } from "./activity-templates-api.ts";
import { handleGetContentCatalog } from "./content-catalog-api.ts";
import { handleStorePushToken, handleInternalPush } from "./push.ts";
import { loadDestinationDangerLevels } from "./errand_risk.ts";
import { loadLocations } from "./locations.ts";
import { loadTrainingActivityTypes } from "./training_state_machine.ts";
import { loadTrainingPrograms, loadErrandTemplates } from "./activity_templates.ts";
import { loadRecipes } from "./recipes.ts";
import { loadMaterialsCatalog } from "./materials-catalog.ts";
import { loadItems } from "./items.ts";
import { loadGods } from "./gods.ts";
import { loadArchetypes } from "./archetypes.ts";
import { loadAbilities } from "./abilities.ts";
import { loadSpells } from "./spells.ts";
import { loadMentorVariants } from "./mentor_variants.ts";
import { loadRoleArchetypes } from "./role_archetypes.ts";
import { loadMilestones } from "./milestones.ts";
import { loadPricing } from "./pricing.ts";
import { isDev } from "./env.ts";

const enableDebug = isDev && Bun.env.ENABLE_DEBUG_CONSOLE === "true";

const CHARACTER_RE = /^\/api\/character\/([a-zA-Z0-9_-]+)$/;
const REPAIR_RE = /^\/api\/repair\/([a-zA-Z0-9_-]+)$/;
const ACTIVITY_ID_RE = /^\/api\/activities\/([a-zA-Z0-9_]+)$/;
const ACTIVITY_DECIDE_RE = /^\/api\/activities\/([a-zA-Z0-9_]+)\/decide$/;
const AUDIO_FILE_RE = /^\/api\/audio\/([a-zA-Z0-9_.-]+)$/;
const IMAGE_ASSET_RE = /^\/api\/assets\/images\/([a-zA-Z0-9_]+)$/;
const GOD_WHISPER_PLAYED_RE = /^\/api\/god-whispers\/([a-zA-Z0-9_]+)\/played$/;

export async function handleRequest(req: Request, ip: string): Promise<Response> {
  const url = new URL(req.url);
  const path = url.pathname;

  if (req.method === "OPTIONS") {
    return handlePreflight();
  }

  console.log(`[${req.method}] ${path}`);
  const identity = await requireAuth(req);
  const rateLimited =
    identity instanceof Response
      ? await checkRateLimit("ip", clientIP(req, ip), path)
      : await checkRateLimit("player", identity.playerId, path);
  if (rateLimited) return rateLimited;

  if (path === "/api/health" && req.method === "GET") {
    return withCors(await handleHealth());
  }

  // --- Unauthenticated routes ---

  if (path === "/api/auth/request-code" && req.method === "POST") {
    return withCors(await handleRequestCode(req));
  }
  if (path === "/api/auth/verify-code" && req.method === "POST") {
    return withCors(await handleVerifyCode(req));
  }
  if (path === "/api/waitlist" && req.method === "POST") {
    return withCors(await handleJoinWaitlist(req));
  }

  // --- Authenticated routes ---

  if (path === "/api/me" && req.method === "GET") {
    return withCors(await handleGetMe(req));
  }

  if (path === "/api/session/recap" && req.method === "GET") {
    if (identity instanceof Response) return withCors(identity);
    return withCors(await handleGetSessionRecap(identity.playerId));
  }

  if (path === "/api/livekit/token" && req.method === "POST") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleLivekitToken(req, auth.playerId));
  }

  if (path === "/api/livekit/invite" && req.method === "POST") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleCreateInvite(req, auth.playerId));
  }

  if (path === "/api/livekit/redeem" && req.method === "POST") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleRedeemInvite(req, auth.playerId));
  }

  if (path.startsWith("/api/character/") && req.method === "GET") {
    const charMatch = path.match(CHARACTER_RE);
    if (charMatch) {
      const auth = await requireAuth(req);
      if (auth instanceof Response) return withCors(auth);
      return withCors(await handleGetCharacter(req, auth.playerId));
    }
  }

  // --- Repair quote (NPC blacksmith) ---

  if (path.startsWith("/api/repair/") && req.method === "GET") {
    const repairMatch = path.match(REPAIR_RE);
    if (repairMatch) {
      const auth = await requireAuth(req);
      if (auth instanceof Response) return withCors(auth);
      return withCors(await handleRepairQuote(req, auth.playerId, repairMatch[1]!));
    }
  }

  // --- Catch-up feed ---

  if (path === "/api/catchup" && req.method === "GET") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleGetCatchUpFeed(req, auth.playerId));
  }

  if (path.startsWith("/api/god-whispers/") && path.endsWith("/played") && req.method === "POST") {
    const whisperMatch = path.match(GOD_WHISPER_PLAYED_RE);
    if (whisperMatch) {
      const auth = await requireAuth(req);
      if (auth instanceof Response) return withCors(auth);
      try {
        await sql`
            UPDATE god_whispers
            SET data = jsonb_set(data, '{status}', '"played"'::jsonb)
            WHERE id = ${whisperMatch[1]!} AND player_id = ${auth.playerId}
          `;
        return withCors(Response.json({ ok: true }));
      } catch (error) {
        errorLine("Server request failed", error);
        return withCors(Response.json({ error: "Internal server error" }, { status: 500 }));
      }
    }
  }

  if (path === "/api/activity-templates" && req.method === "GET") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleGetActivityTemplates(auth.playerId));
  }

  // Content catalogs (role-archetypes, archetypes, abilities, milestones): auth-gated
  // read of a fail-loud-parsed boot catalog — the production consumer for loaders that
  // were previously validation-only (debt e43ada4fac62).
  if (path.startsWith("/api/content/") && req.method === "GET") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(handleGetContentCatalog(path.slice("/api/content/".length)));
  }

  // --- Push notifications ---

  if (path === "/api/push-token" && req.method === "POST") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleStorePushToken(req, auth.playerId));
  }

  if (path === "/api/internal/push" && req.method === "POST") {
    return withCors(await handleInternalPush(req));
  }

  if (path === "/api/images/generate" && req.method === "POST") {
    return withCors(await handleGenerateImage(req));
  }

  // --- Activity routes (auth required) ---

  if (path === "/api/inventory" && req.method === "GET") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleGetInventory(req, auth.playerId));
  }

  if (path === "/api/activities" && req.method === "POST") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleCreateActivity(req, auth.playerId));
  }

  if (path === "/api/activities" && req.method === "GET") {
    const auth = await requireAuth(req);
    if (auth instanceof Response) return withCors(auth);
    return withCors(await handleListActivities(req, auth.playerId));
  }

  if (path.startsWith("/api/activities/") && path.endsWith("/decide") && req.method === "POST") {
    const decideMatch = path.match(ACTIVITY_DECIDE_RE);
    if (decideMatch) {
      const auth = await requireAuth(req);
      if (auth instanceof Response) return withCors(auth);
      return withCors(await handleActivityDecision(req, auth.playerId, decideMatch[1]!));
    }
  }

  if (path.startsWith("/api/activities/") && req.method === "GET") {
    const actMatch = path.match(ACTIVITY_ID_RE);
    if (actMatch) {
      const auth = await requireAuth(req);
      if (auth instanceof Response) return withCors(auth);
      return withCors(await handleGetActivity(req, auth.playerId, actMatch[1]!));
    }
  }

  // --- File serving (unauthenticated) ---

  if (path.startsWith("/api/audio/") && req.method === "GET") {
    const audioMatch = path.match(AUDIO_FILE_RE);
    if (audioMatch) {
      return withCors(await handleAudioFile(audioMatch[1]!));
    }
  }

  if (path.startsWith("/api/assets/images/") && req.method === "GET") {
    const imgMatch = path.match(IMAGE_ASSET_RE);
    if (imgMatch) {
      return withCors(await handleImageAsset(imgMatch[1]!));
    }
  }

  // --- Debug routes (dev-only, no auth) ---

  if (enableDebug) {
    const { handleDebugPage, handleDebugRooms, handleDebugSendEvent } = await import("./debug.ts");

    if (path === "/debug" && req.method === "GET") {
      return withCors(handleDebugPage());
    }
    if (path === "/api/debug/rooms" && req.method === "GET") {
      return withCors(await handleDebugRooms());
    }
    if (path === "/api/debug/event" && req.method === "POST") {
      return withCors(await handleDebugSendEvent(req));
    }
  }

  return withCors(Response.json({ error: "Not found" }, { status: 404 }));
}

export async function startServer() {
  await validateMediaDir();
  // Danger levels derive from the loaded locations; spell-backed abilities parse against
  // the spell catalog. Keep those dependencies ahead of the concurrent loaders.
  await loadLocations();
  loadDestinationDangerLevels();
  await loadSpells();
  await loadArchetypes();
  await loadGods();
  await loadTrainingActivityTypes();
  await Promise.all([
    loadTrainingPrograms(),
    loadErrandTemplates(),
    loadRecipes(),
    loadItems(),
    loadMaterialsCatalog(),
    loadAbilities(),
    loadMentorVariants(),
    loadRoleArchetypes(),
    loadMilestones(),
    loadPricing(),
  ]);
  const server = serve({
    hostname: process.env.SERVER_HOST ?? "0.0.0.0",
    port: Number(process.env.PORT ?? 3001),
    idleTimeout: 120,
    error(error) {
      errorLine("Server request failed", error);
    },
    fetch(req, activeServer) {
      return handleRequest(req, activeServer.requestIP(req)?.address ?? "unknown");
    },
  });
  console.log(`Server running at ${server.url.href}`);
  return server;
}

if (import.meta.main) {
  await startServer();
}
