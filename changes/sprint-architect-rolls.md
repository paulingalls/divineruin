Bump: minor

The Architect encounter's tests now script dice through the shared `rolls` fixture instead of patching each module that rolls. Every row kept its assertions. A scripted face a test never consumes now fails that test. The commit ratchet's dice-patch ceiling drops from 1,202 to 1,098. The patches that remain watch real save and attack inputs, inject rollback faults, or cover `combat_maneuver`'s direct `random` use.

The Testable design milestone now measures structural coupling (mocks, literal patches of our own modules and private imports) instead of the retired 2x test-line ratio.

Release steps: none.
