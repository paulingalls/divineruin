import {
  computePercentComplete,
  type DecisionOption,
  type FeedItemProgress,
} from "@divineruin/shared";

export interface FeedItem {
  id: string;
  type:
    | "resolved"
    | "pending_decision"
    | "in_progress"
    | "world_news"
    | "companion_idle"
    | "god_whisper";
  title: string;
  summary: string;
  timestamp: string;
  relativeTime: string;
  hasAudio: boolean;
  audioUrl: string | null;
  decisionOptions: DecisionOption[] | null;
  activityType: string | null;
  progress: FeedItemProgress | null;
}

export function getRelativeTime(timestamp: string): string {
  const now = Date.now();
  const then = new Date(timestamp).getTime();
  const diffMs = now - then;
  const diffMinutes = Math.floor(diffMs / 60_000);

  if (diffMinutes < 1) return "just now";
  if (diffMinutes < 60) return `${diffMinutes}m ago`;

  const diffHours = Math.floor(diffMinutes / 60);
  if (diffHours < 24) return `${diffHours}h ago`;

  const diffDays = Math.floor(diffHours / 24);
  return `${diffDays}d ago`;
}

export function str(val: unknown, fallback: string): string {
  return typeof val === "string" ? val : fallback;
}

function activityTitle(data: Record<string, unknown>): string {
  switch (data.activity_type) {
    case "crafting":
      return (data.parameters as { result_item_name: string }).result_item_name;
    case "purification":
      return "Purification";
    case "companion_errand": {
      const { errand_type: errandType } = data.parameters as { errand_type: string };
      return errandType
        ? `${errandType.charAt(0).toUpperCase() + errandType.slice(1)} Errand`
        : "Companion Errand";
    }
    default:
      throw new Error(`No title for activity type ${String(data.activity_type)}`);
  }
}

function pickProgressText(data: Record<string, unknown>): string | null {
  const stages = data.progress_stages as string[] | undefined;
  if (!stages || stages.length === 0) return null;

  const startTime = data.start_time as string;
  const resolveAt = data.resolve_at as string;
  const now = Date.now();
  const start = new Date(startTime).getTime();
  const end = new Date(resolveAt).getTime();

  if (end <= start) return stages[0] ?? null;

  const elapsed = now - start;
  const total = end - start;
  const pct = Math.min(1, Math.max(0, elapsed / total));

  const index = Math.min(Math.floor(pct * stages.length), stages.length - 1);
  return stages[index] ?? null;
}

function computeProgress(data: Record<string, unknown>): FeedItemProgress | null {
  const startTime = data.start_time as string | undefined;
  const resolveAt = data.resolve_at as string | undefined;
  if (!startTime || !resolveAt) return null;

  return {
    startTime,
    resolveAtEstimate: resolveAt,
    progressText: pickProgressText(data),
    percentEstimate: computePercentComplete(startTime, resolveAt),
  };
}

export function activityToFeedItem(id: string, data: Record<string, unknown>): FeedItem {
  const status = data.status as string;
  const hasDecisions =
    status === "resolved" &&
    Array.isArray(data.decision_options) &&
    (data.decision_options as unknown[]).length > 0;

  const timestamp = str(data.resolve_at, str(data.start_time, new Date().toISOString()));
  const audioUrl = typeof data.narration_audio_url === "string" ? data.narration_audio_url : null;

  // 'resolving' is a transient worker-claim state — surface it as in_progress
  // so the HUD keeps showing the row while the LLM+TTS finish (10-30s window).
  const isInFlight = status === "in_progress" || status === "resolving";

  let type: FeedItem["type"];
  if (isInFlight) {
    type = "in_progress";
  } else if (hasDecisions) {
    type = "pending_decision";
  } else {
    type = "resolved";
  }

  const title = activityTitle(data);
  return {
    id,
    type,
    title,
    summary: (data.narration_summary as string) || title,
    timestamp,
    relativeTime: getRelativeTime(timestamp),
    hasAudio: audioUrl !== null,
    audioUrl,
    decisionOptions: hasDecisions ? (data.decision_options as DecisionOption[]) : null,
    activityType: typeof data.activity_type === "string" ? data.activity_type : null,
    progress: isInFlight ? computeProgress(data) : null,
  };
}
