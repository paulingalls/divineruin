Bump: minor

People in Aethos now keep hours. If someone has stepped away, ask the DM where they went or when they will return. The market quiets after dark, and the DM describes the change in atmosphere and danger. Quest markers for moving people can lag until the next update. Quests started during play gain their marker on the next session snapshot.

For local stacks, run `bun run seed` from the repository root before restarting the agent. This refreshes the local database and location cache without paid calls. The old market row fails the stricter location schema.

Release steps:

1. After the standard agent deploy, promptly release the iOS build. From `apps/mobile` run `bunx eas-cli@20.1.0 build --platform ios --profile production` and then `bunx eas-cli@20.1.0 submit --platform ios --id <that-build-id>`, using the completed build ID. This uploads to App Store Connect and uses the team's EAS build capacity. Old mobile builds reject quest updates carrying the new marker field. The new build rejects the market snapshot from an old agent because it still carries the retired condition field.
