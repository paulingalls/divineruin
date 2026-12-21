Bump: patch

Every sample session-start payload in the tests and dev tools now derives from one shared wire sample. The temporary-HP, patron and native transport variants are small deltas over it, location included, and the browser tests and debug console compose their own overrides. A field added to session start is now edited in one place. The debug console's two session-start buttons work again: they send to the entered Player ID and refuse when it is empty. The Claude roles in the XP workflow now run on Opus 5.6.

Release steps: none.
