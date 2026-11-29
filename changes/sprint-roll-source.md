Bump: minor

`dice.roll` draws from one roll source, so tests script rolls instead of patching each module that rolls. Production still rolls with SystemRandom, and an explicit `rng=` still takes precedence. ADR 0009 records the design and lists the 35 modules that use `random` directly as cutover candidates.

Zhael's tests script their rolls through the shared `rolls` fixture, with no `dice.roll` patches left and 144 fewer test lines. A scripted face a test never consumes now fails that test, and about 25 rows that had patched rolls they never made were corrected. The commit check counts dice patches written as `patch("…")` with a literal target and requires that count to match the tracked ceiling. The count fell from 1,342 to 1,202.

Release steps: none.
