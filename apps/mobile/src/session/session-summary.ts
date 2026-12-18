import validate, {
  schemaSource,
  type SessionSummary as WireSummary,
} from "@divineruin/shared/wire/session_summary";
import { wireIssue } from "@/audio/wire-diagnostic";
import type { SessionSummary } from "@/stores/session-store";

export function mapSessionSummary(payload: unknown, lastLocationId: string): SessionSummary | null {
  if (!validate(payload)) {
    console.error("[session-summary] Invalid session summary:", wireIssue(schemaSource, validate));
    return null;
  }

  return mapAdmittedSessionSummary(payload, lastLocationId);
}

export function mapAdmittedSessionSummary(
  payload: WireSummary,
  lastLocationId: string,
): SessionSummary {
  return {
    summary: payload.summary,
    xpEarned: payload.xp_earned,
    itemsFound: payload.items_found,
    questProgress: payload.quest_progress,
    duration: payload.duration,
    nextHooks: payload.next_hooks,
    lastLocationId,
    storyMoments: payload.story_moments.map((moment) => ({
      momentKey: moment.moment_key,
      description: moment.description,
      imageUrl: moment.image_url,
    })),
  };
}
