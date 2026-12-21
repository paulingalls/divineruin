Bump: patch

Seeding now validates every catalog table the seeder writes. The seed gate takes its table list from the seeder's own table map instead of a hand-kept copy, and it passes the whole snapshot to the server's TypeScript parsers, which pick their own tables. A reader-required table such as `prompt_world` can no longer seed empty. Quest completion conditions must now carry the fields their type needs, for example a `location` for `location_reached`. The content checker and seed refuse a condition that lacks one, and mobile's generated session validator follows the same quest schema. The shared TypeScript package's unread creature, encounter and quest type trees are deleted, along with the two compile tests that restated the content schemas. Every content rule now has one owner, which closes the one-owner-per-rule milestone.

Release steps: none.
