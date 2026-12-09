import archetypes from "../../../content/archetypes.json";
import implementations from "../../../content/engine_implementations.json";

export const godTestFacts = { archetypeIds: archetypes.map(({ id }) => id), implementations };
