export { packFile } from "../../../scripts/game-pack.cjs";

export function fixturePackFile(filename: string): string {
  return Bun.fileURLToPath(new URL(`../../../games/fixture/content/${filename}`, import.meta.url));
}

// The Bun test selector reads these declarations before importing the file.
export function packAcceptanceFile(): void {}

export function shippedPackPendingFile(): void {}
