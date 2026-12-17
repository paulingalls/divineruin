import validate from "@divineruin/shared/wire/session_summary";
import type { SessionSummary } from "@/stores/session-store";

interface WireSummary {
  summary: string;
  xp_earned: number;
  items_found: string[];
  quest_progress: string[];
  duration: number;
  next_hooks: string[];
  story_moments: { moment_key: string; description: string; image_url: string | null }[];
}

export function mapSessionSummary(payload: unknown, lastLocationId: string): SessionSummary | null {
  if (!validate(payload)) {
    const issue = validate.errors?.[0];
    console.error(
      "[session-summary] Invalid session summary:",
      `wire/session_summary.schema.json: ${issue?.instancePath || "/"}: ${issue?.message ?? "Invalid session summary"}`,
    );
    return null;
  }

  const summary = payload as WireSummary;
  return {
    summary: summary.summary,
    xpEarned: summary.xp_earned,
    itemsFound: summary.items_found,
    questProgress: summary.quest_progress,
    duration: summary.duration,
    nextHooks: summary.next_hooks,
    lastLocationId,
    storyMoments: summary.story_moments.map((moment) => ({
      momentKey: moment.moment_key,
      description: moment.description,
      imageUrl: moment.image_url,
    })),
  };
}
