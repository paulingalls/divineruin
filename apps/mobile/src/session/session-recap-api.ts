import { API_BASE, authHeaders } from "@/utils/api";

export async function fetchSessionRecap(
  signal: AbortSignal,
): Promise<{ data: unknown } | "live" | null> {
  const response = await fetch(`${API_BASE}/api/session/recap`, {
    headers: authHeaders(),
    signal,
  });
  if (response.status === 202) return "live";
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Recap request failed (${response.status})`);
  return { data: await response.json() };
}
