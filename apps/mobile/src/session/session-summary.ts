import type { SessionSummary } from "@/stores/session-store";

export function mapSessionSummary(
  payload: Record<string, unknown>,
  lastLocationId: string,
): SessionSummary | null {
  if (typeof payload.summary !== "string") return null;

  const moments = Array.isArray(payload.story_moments)
    ? (payload.story_moments as Record<string, unknown>[])
    : [];
  return {
    summary: payload.summary,
    xpEarned: typeof payload.xp_earned === "number" ? payload.xp_earned : 0,
    itemsFound: Array.isArray(payload.items_found) ? (payload.items_found as string[]) : [],
    questProgress: Array.isArray(payload.quest_progress)
      ? (payload.quest_progress as string[])
      : [],
    duration: typeof payload.duration === "number" ? payload.duration : 0,
    nextHooks: Array.isArray(payload.next_hooks) ? (payload.next_hooks as string[]) : [],
    lastLocationId,
    storyMoments: moments.map((moment) => ({
      momentKey: typeof moment.moment_key === "string" ? moment.moment_key : "",
      description: typeof moment.description === "string" ? moment.description : "",
      imageUrl: typeof moment.image_url === "string" ? moment.image_url : null,
    })),
  };
}
