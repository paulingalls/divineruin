Bump: minor

The spell family's tests now script dice through the shared `rolls` fixture instead of patching each module that rolls. Every row kept its assertions. Call-count and notation checks became finite queues and receipt evidence, so a premature or extra draw fails the row. Eight of nine `D20Roll` overrides are gone; the Harmonic Shield override is kept on purpose. The commit ratchet's dice-patch ceiling drops from 1,098 to 1,023.

Release steps: none.
