Bump: patch

Five data-channel payloads now follow one schema file each under schema/wire/: the patron snapshot, HP updates, inventory snapshots, session summaries and player hints. The agent checks each payload before it sends it, and mobile checks it on arrival with a validator generated from the same file. A malformed packet is refused with a logged diagnostic instead of rendering blank or default values.

During the deploy, a recap stored before this release that fails the new summary schema returns an error instead of a partial recap. That exposure lasts at most until the two-hour session outcome key expires.

Release steps: none.
