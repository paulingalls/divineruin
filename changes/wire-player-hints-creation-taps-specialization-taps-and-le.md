Bump: patch

Creation taps, specialization taps and leave requests use the same wire contract on mobile and in the agent. The agent logs malformed hints and drops them before they consume a valid tap or start a departure.

Release steps: none.

<!--
Player hint literal census

Protocol values
- schema/wire/player_hints.schema.json: creation_card_tap (creationTap.type), specialization_choice_tap (specializationTap.type), leave_requested (leaveRequest.type), player_hints (topic).
- packages/shared/src/wire/generated/player_hints.js: all four values are generated from those definitions.
- apps/agent/tests/test_card_tap_handler.py: creation_card_tap in wrong topic, outside creation, unknown card, rapid tap, after cooldown and the specialization listener's valid alternate branch. specialization_choice_tap in SPEC_TAP and the malformed semantic ID case.
- apps/agent/tests/test_guest_social.py: specialization_choice_tap in the guest fork resolution.
- apps/agent/tests/acceptance/test_leave_summary.py: leave_requested in the shared real-room sender and the authorized extra-field case. player_hints in those two publish calls and the handoff collector.
- e2e/specs/session-summary.e2e.ts: leave_requested and player_hints in the browser's explicit leave packet.
- apps/mobile/src/__tests__/specialization-choice.test.ts and apps/mobile/src/__tests__/use-creation-hints.test.ts: no retained literals. The real producers replace the positive and copied expectations.
- apps/server/src/debug-page.ts and packages/shared/fixtures/event_wire.json: none of the four values.

Other raw player_hints hits identify files or modules
- apps/agent/card_tap_handler.py and apps/agent/event_types.py: schema filename in the parser and the three schema const reads.
- apps/agent/tests/test_event_payload_owners.py and apps/agent/tests/acceptance/test_leave_summary.py: schema filename in the declaration check and warning expectation.
- apps/mobile/src/audio/event-types.ts, apps/mobile/src/audio/player-hints.ts and apps/mobile/src/__tests__/wire-player-hints.integration.test.ts: schema imports, validator imports, diagnostic filename and the integration's Python bridge path.
- packages/shared/package.json and scripts/proof-bun-tasks.json: validator export, generated file paths and the Python bridge path.
- schema/wire/player_hints.schema.json and docs/milestones/16_one_owner_per_rule.md: schema ID and milestone link.
-->
