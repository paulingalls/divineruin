# Phase 18 — Player Data: Requests, Deletion and Retention

**Status: ADOPTED (human 2026-12-26).** Measured as "Player data" in `.xp/milestones.md`.

**Goal (human 2026-12-26):** "we should keep the transcripts for 90. we will need to build GDPR compliant data request and delete functionality."

**What this phase is.** A player can get a copy of everything we hold about them, and can have it deleted, from the app. Data we no longer need is deleted without anyone asking. This phase builds the functions and the records behind them. It is not legal advice: a lawyer reviews the policy text and the open points below before the game opens to the public.

---

## Rules this phase must meet

Read at the source on 2026-12-26.

| Rule | What it asks | Source |
|---|---|---|
| Deadline | Answer a request without undue delay and within one month. Two more months are possible if the person is told why within the first. Free of charge. | [GDPR Art. 12](https://gdpr-info.eu/art-12-gdpr/) |
| Access | A copy of the data, plus purposes, categories, recipients, retention, rights, sources and any automated decisions. It must not harm the rights of others. | [Art. 15](https://gdpr-info.eu/art-15-gdpr/) |
| Erasure | Delete without undue delay when a ground applies, with narrow exceptions such as legal obligations and legal claims. | [Art. 17](https://gdpr-info.eu/art-17-gdpr/) |
| Recipients | Tell each recipient of the data about the erasure, unless impossible or disproportionate. | [Art. 19](https://gdpr-info.eu/art-19-gdpr/) |
| Portability | Data the person provided, in a structured, commonly used, machine-readable format. | [Art. 20](https://gdpr-info.eu/art-20-gdpr/) |
| Children | Where consent is the legal basis, a parent consents below 16. A member state may lower that to no less than 13. | [Art. 8](https://gdpr-info.eu/art-8-gdpr/) |
| App Store | An app with accounts lets people start account deletion inside the app. Deactivation is not enough. | [Apple](https://developer.apple.com/support/offering-account-deletion-in-your-app/) |
| Google Play | Deletion inside the app and also at a web link. | [Google](https://support.google.com/googleplay/android-developer/answer/13327111) |

## Audit: where player data is

Read on 2026-12-26 at v0.138.1, from the migrations and the local database schema.

- **No delete or export exists.** Only test fixtures and probes delete players. The app's settings screen offers sign-out only.
- **Most player tables follow the player.** They reference `players` with `ON DELETE CASCADE`.
- **These do not:** `companion_relationships` has a `player_id` and no foreign key. `accounts`, `auth_codes`, `signin_allowlist` and `waitlist` hold or point to an email address, and nothing removes them. `players.account_id` has no cascade, so deleting an account with a character fails.
- **The cascade also deletes other people's data.** `sessions` cascades from its host, and `session_members` cascades from `sessions`. Deleting a host removes the attendance record of every guest. `fight_members` cascades from the fight's start event in the same way.
- **Transcripts are files.** `apps/agent/transcript.py` writes one file per session into the agent's container, named by time, not by player. Nothing removes them, and `deploy/compose.yml` mounts no volume for them. A development checkout held 1,424.
- **Free text can name a player outside their own rows:** session summaries, companion memories, whispers, narration audio files, and combat snapshots while a fight is open.
- **Valkey** holds short-lived keys by player: `session_outcome`, `player_room` and `session_lock`.
- **A sign-in token outlives its account.** Tokens last 30 days and `requireAuth` does not check that the account still exists.
- **Outside our database:** Deepgram, OpenAI, Anthropic, Inworld, LiveKit, Resend, push delivery, container logs, and managed Postgres backups.

---

## Milestones

### Milestone 18.1 — Every place is known and expires

**Goal:** One inventory names every place player data lives, and data past its period is gone.

- [ ] One inventory lists each table, column, file store and Valkey key that holds player data, with its purpose, its retention period and what deletion does to it. Export and deletion read the inventory. Neither keeps its own list.
- [ ] A new table with a player, account or email column fails a check until the inventory names it.
- [ ] Transcripts are deleted 90 days after they were spoken (human 2026-12-26), by a job that runs daily, records what it removed and reports an error if it falls behind.
- [ ] Every other category has a stated period: sign-in codes, waitlist, play events, session records, narration audio and logs.
- [ ] Transcript lines are stored by speaker, so one player's words can be exported or deleted without touching another's.

### Milestone 18.2 — Give me my data

**Goal:** A player asks in the app and receives a complete copy.

- [ ] A signed-in player requests their data from settings. The request is confirmed with a fresh emailed code, because a 30-day token alone is weak proof of identity.
- [ ] The copy holds everything the inventory names for that player as JSON, with a plain-language summary of purposes, recipients, retention and rights.
- [ ] The copy leaves out other players' words, names and email addresses. An acceptance test exports one member of a two-player session and finds nothing of the other's.
- [ ] The download link works only for that player, expires, and the prepared file is then deleted.
- [ ] A person with no working sign-in, including someone who only joined the waitlist, can make the same request by email, and an operator runs it with one command.

### Milestone 18.3 — Delete me

**Goal:** A player asks in the app and is gone from every store we control.

- [ ] A signed-in player deletes their account from settings, confirmed with a fresh emailed code. A web page offers the same.
- [ ] Deletion covers every place in the inventory, including files, Valkey, sign-in rows and the waitlist. An acceptance test plays a session, deletes the player and searches every store for their id, email and spoken words.
- [ ] Deletion leaves the other players' attendance, fight records and progress intact, whether the deleted player was the host or a guest.
- [ ] The account's tokens stop working at once, and a live session ends for that player.
- [ ] A failed step is retried until every store is clear, and the failure is reported.
- [ ] A restored backup does not bring a deleted player back: deletions made since that backup are applied again before the stack takes traffic.
- [ ] Each provider that keeps player data is sent the deletion where it offers a way. The record says which do not.

### Milestone 18.4 — Say it and prove it

**Goal:** Players are told what happens to their data, and we can show what we did.

- [ ] Every request is a row with its kind, dates, due date and outcome, and holds no more personal data than proof requires. A request nearing one month raises an alert.
- [ ] A privacy policy, linked from the app, the site and both stores, states purposes, legal bases, providers, transfers, retention and rights. It matches the inventory.
- [ ] A record of each provider holds its data processing agreement, its region, its own retention and whether it trains on our data, with those settings turned off where offered.
- [ ] A minimum age is stated and asked at sign-up.
- [ ] A runbook covers a request by email, a wrong deletion and a data breach.

**Measure:** unchecked boxes in this phase.

---

## Sequence

1. The M17.5 transcript card stores transcripts by speaker and ships the 90-day deletion. Doing this first avoids moving old transcripts later.
2. The rest of M18.1, then M18.3, then M18.2. Deletion comes before export because both stores require it.
3. M18.4 text and provider records can start at any time.

**M18.1–M18.4 finish before the game opens to the public.** Until then an operator answers requests by hand.

## Open points

- **Who gets these rights.** Proposed: every player, wherever they live. One path is simpler than deciding by country.
- **What stays after deletion.** Proposed: nothing linked to the player. Balance totals may stay only if they cannot be traced back to a person.
- **Minimum age.** Undecided. 16 avoids parental consent in every EU country.
- **The affect analyzer.** `docs/player_resonance_system.md` plans to read a player's speech for mood and says not to surface it in the app beyond the privacy policy. The [EU AI Act, Art. 50](https://artificialintelligenceact.eu/article/50/), asks that people be told clearly, at first exposure, about a system that infers emotions from biometric data. Whether that covers ours is a question for the lawyer. The silent-feature decision needs a second look before EU players join.
