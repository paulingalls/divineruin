# Constraints

Reversing one of these makes it a different project. Cap the entire UTF-8 file at
4,500 bytes to fit Codex's 10,000-byte SessionStart hook limit. Reviewers enforce
these — cite the item. The incident behind each one is `.xp/system.md` →
Constraint case law.

1. **Test behavior at the outermost boundary that reaches it, once.** When an
   integration or acceptance test covers a behavior, delete the unit tests that
   duplicate it. Unit tests are TDD scaffolding, not a permanent asset.
2. **Each kept test earns its place.** Name each test's behavior and boundary.
   Each kept test catches a defect no other test catches: remove the code it
   covers and it goes red where the others stay green. Delete a test a higher
   boundary covers. Never compress a test, drop an assertion or why-comment, or
   move test data where it is not counted, to save lines. The commit hook
   finishes in under a minute; everything slower runs at story land, push,
   sprint close, PR CI, or scheduled fresh super. A slow test is a defect in the
   test.
3. **A product guard is fault-injected once, when it is added, in its own test
   file, and only if its failure would be silent or corrupting.** A test of a
   test, a hook, a gate or a dev tool is build-time scaffolding: record its red
   and green in the handback, never commit it into a regular run. Delete
   meta-tests on sight. A loud failure needs no guard at all.
4. **Small files: target 300 lines, hard cap 500, tests included.** An agent
   reads one file whole. Meet the cap by moving out a second responsibility that
   changes for its own reason, never by cutting at a line count. CODE ONLY
   (human 2026-09-04): authored data (`content/*.json`, fixtures, generated
   files) is exempt.
5. **Comments carry only what neither a test nor a name can** — the why, an
   external constraint, a rejected design. Restates the code → delete. Narrates
   history → delete (git holds it). Checkable claim → make it a test.
6. **Fail fast, fail loud** — raise instead of returning None/empty when
   something is wrong; no fallback that masks a defect. REPLACING A CRASH WITH
   TOLERANCE MEANS ENUMERATING WHAT YOU NOW TOLERATE, and leaving a floor that
   still fails: "produced nothing usable".
7. **Name the producer.** A capability the DM invokes by id is not shipped
   until something surfaces that id — a tool response, a prompt, or an event
   payload.
8. **One owner per rule across languages.** A rule, price, schema or kind list
   lives in one language; the other side reads its result from the database or
   validates against the one schema file. Never write a second copy. A
   cross-language AC names the owner and the reader, and tests the reader on
   the owner's real output.
9. **Replacing a literal means an inventory, not a path.** A card that replaces
   a hardcoded id — a companion, a tier tuple, a name — lists every site of that
   literal repo-wide (code, prompts, content, tests) or says which it leaves and
   why.
10. **A guard that models someone else's contract certifies the model, not the
   contract.** Where the real thing can be executed — a vendor type, a live
   endpoint, a schema the provider compiles — the test constructs or calls it.
   Mock our own seams; never the other side's shape, in or out. A VENDOR LIMIT
   IS PER REQUEST, NOT PER PROJECT.
11. **A claim about code is a code claim — RUN it, don't read it.**
12. **A failure that RECURS is a defect, not variance.** Fix what produces it,
   never the guard that caught it. A note naming an owner is not a schedule: if
   it must be fixed, it is a card.
13. **Wall clock is a quality budget.** Each check runs once, in the cheapest
   tier that catches its failure: commit (under a minute), story land (fast
   lane), push, sprint close (acceptance, Playwright), PR CI (static), scheduled
   fresh super. Local selections reuse keyed proofs; super deliberately
   revalidates fresh. Other tiers do not re-prove a lower tier on the same tree.
   Harness cost — containers, seeding,
   process spawns — is test cost: share it, never pay it per test.
