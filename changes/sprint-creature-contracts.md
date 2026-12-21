Bump: patch

Creature, enemy-action and encounter rules now have one owner: the agent's Python admission. The shared TypeScript package's copies of those validators had no production caller, so they're deleted, along with its copies of the damage-type, action-kind, Still-kind, resistance-tag and encounter-role lists. Each rule those copies checked now has a Python test that refuses the same input with the owner's exact diagnostic. The remaining TypeScript types use plain strings where they used to restate a list. No content, wire or gameplay change.

Release steps: none.
