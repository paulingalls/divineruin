import { plugin } from "bun";
import { packFile } from "../../scripts/game-pack.cjs";

plugin({
  name: "game-pack",
  setup(build) {
    build.onResolve(
      { filter: /^@game-pack\/(action_sounds|combat_sounds)\.json$/ },
      ({ path }) => ({
        path: packFile(path.slice("@game-pack/".length)),
      }),
    );
  },
});
