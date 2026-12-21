Bump: patch

Session entry and reconnection now send a declared character snapshot. The agent and mobile HUD validate session hydration against the same schema. Native test sessions now hydrate both character and inventory for the connected player.

Deploy the agent before releasing the mobile build with strict session-init validation.

Release steps: none.
