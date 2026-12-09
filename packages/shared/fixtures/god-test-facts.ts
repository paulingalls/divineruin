import { packFile } from "./pack-file.ts";

const archetypes = (await Bun.file(packFile("archetypes.json")).json()) as { id: string }[];
const implementations = (await Bun.file(packFile("engine_implementations.json")).json()) as Record<
  string,
  string
>;

export const godTestFacts = { archetypeIds: archetypes.map(({ id }) => id), implementations };
