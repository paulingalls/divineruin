import { LOCATION_ART } from "@/generated/media";

export const LOADING_ART = require("../../assets/images/locations/loading_abstract.png") as number;

export function resolveLocationArt(locationId: string): number | null {
  return Object.hasOwn(LOCATION_ART, locationId)
    ? LOCATION_ART[locationId as keyof typeof LOCATION_ART]
    : null;
}
