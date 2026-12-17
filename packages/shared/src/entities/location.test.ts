import { test, expect } from "bun:test";
import type { Location } from "./location";

test("navigation is an optional string", () => {
  const navigation: Location["navigation"] = "dense_forest";
  const absent: Location["navigation"] = undefined;
  const optional = {} satisfies Pick<Location, "navigation">;
  const acceptsString: string extends Location["navigation"] ? true : false = true;
  const onlyOptionalString: Location["navigation"] extends string | undefined ? true : false = true;
  expect([navigation, absent, optional, acceptsString, onlyOptionalString]).toEqual([
    "dense_forest",
    undefined,
    {},
    true,
    true,
  ]);
});

test("terrain is a required string", () => {
  const required: Record<never, never> extends Pick<Location, "terrain"> ? false : true = true;
  const acceptsString: string extends Location["terrain"] ? true : false = true;
  expect([required, acceptsString]).toEqual([true, true]);
});
