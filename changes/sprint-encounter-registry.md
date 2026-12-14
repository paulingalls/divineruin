Bump: minor

The combat engine no longer names the Architect, Choir and Still encounters. Each encounter registers its hooks with the engine from its game pack: start, end and reload, declarations and special actions, turn and round effects, and damage, defeat and targeting. Fights play out as before. A creature that names an unknown encounter family, or whose family disagrees with its owner, now stops the agent at startup with a message naming both. A land-tier guard refuses new content imports in the combat core outside a shrinking allowlist. The core's content imports fell from 134 to 61.

Release steps:
- Local stacks: run migration `scripts/migrations/094_encounter_families.sql` and reseed both packs before starting the agent, after deploy of the merge. Not paid; there is no production database yet.
