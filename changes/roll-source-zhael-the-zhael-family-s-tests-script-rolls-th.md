Bump: patch

Zhael's tests now script real dice through a scoped fixture. The tests check consumed faces across Fate choices, reloads, Rally saves, and guest microphone commands.

Direct random patches cover shove, reaction contests, and experimentation. See `apps/agent/tests/_zhael_fate_exclusions.py:61`, `apps/agent/tests/_zhael_fate_exclusions.py:93`, `apps/agent/tests/_zhael_fate_exclusions.py:108`, and `apps/agent/tests/test_zhael_marshal_rally_guards.py:82`.

Release steps: none.
