export function retryDelay(attempt: number): number {
  return Math.min(30_000, 500 * 2 ** attempt);
}
