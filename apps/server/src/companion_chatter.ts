/** A stable idle line for this player and this UTC hour, drawn from their companion's pool. */
export function getCompanionIdleChatter(playerId: string, pool: readonly string[]): string {
  const hour = new Date().getUTCHours();
  let hash = hour;
  for (let i = 0; i < playerId.length; i++) {
    hash = (hash * 31 + playerId.charCodeAt(i)) | 0;
  }
  return pool[Math.abs(hash) % pool.length]!;
}
