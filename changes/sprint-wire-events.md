Bump: minor

Every game event the agent sends to the mobile HUD now follows one schema, except the session-start hydration, which stays open until next sprint. The agent checks each event before it reaches the bus or the room, and mobile checks it on arrival with validators and TypeScript types generated from the same files. A malformed event is refused with a logged diagnostic and leaves the HUD unchanged, where mobile used to fill in defaults. This includes a malformed end-of-session summary, which no longer moves the session to ended. The session room and outcome keys in Valkey now come from one schema that the agent and the server both read. Material rarities must come from the item rarity list, so seeding refuses an unknown one.

During the deploy window, a mobile build from this release that talks to an agent from an earlier release refuses packets the earlier agent shaped loosely. So deploy the agent before shipping the mobile build. The Valkey key names are unchanged, so live sessions and stored outcomes carry across the deploy.

Release steps: none.
