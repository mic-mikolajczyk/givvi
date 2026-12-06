# Wishlist Item Reservation Incremental Plan

## Purpose and Authority

Deliver the approved behavior in [spec.md](spec.md) as small, reviewable increments. [idea.md](idea.md) explains the problem and intended user experience. The feature specification governs product scope; phase checkpoints record implementation and verification progress.

This is a dependency-ordered backlog, not a release schedule. It refines the existing wishlist and event behavior in the [main plan](../base_implementation/plan.md). The feature specification explicitly supersedes the main plan's instruction not to implement reservations for this feature.

## Implementation Principles

- Preserve the existing event-context access rules, wishlist editing, budget display, and event-specific participant privacy.
- Keep authorization and the owner's surprise server-enforced; client-side hiding is not sufficient.
- Use PostgreSQL constraints and transactional coordination for uniqueness and membership changes; SQLite tests alone do not prove concurrency behavior.
- Keep the reservation global to the gift, not tied to an event or assignment.
- Deliver English and Polish text, responsive layout, keyboard access, and failure states with the feature.
- Reuse existing patterns for migrations, API errors, CSRF, polling, tests, and localization; do not introduce notification or overview infrastructure.
- Do not retain reservation history or expose reservation identity to another viewer.

## Definition of Ready

- [x] Global scope, anonymous status, one reservation per item, and owner secrecy are agreed.
- [x] Manual cancellation, edit/delete behavior, loss of all access, and absence of expiry are agreed.
- [x] Archived and cancelled event access paths permit reservation actions; notifications and an overview are out of scope.

## Definition of Done

- [ ] All feature acceptance criteria in [spec.md](spec.md) are met end to end.
- [ ] Relevant backend, PostgreSQL integration, frontend, and browser tests pass, including privacy and race cases.
- [ ] Existing wishlist/event behavior remains intact; English and Polish, mobile layout, and keyboard interaction are verified.
- [ ] Migrations and rollback behavior are checked, and affected operational or architectural documentation is updated where needed.
- [ ] No unauthorized response, error, log, or telemetry exposes reservation information.

## Phase 0: Confirm Contracts and Existing Access Paths

**Outcome:** Implementers have a precise access and lifecycle contract before adding persistence.

### Step 0.1: Trace the existing flows

- [x] P0.1a: Trace participant wishlist access, including claimed users, owner access through an event, event admin without a participant claim, and archived/cancelled events.
- [x] P0.1b: Identify every operation that can remove an access path: claim correction, participant removal, event deletion, account deletion, and any other existing membership-changing path.
- [x] P0.1c: Identify owner-facing serializers, errors, polling, and gift deletion paths so that reservation data cannot leak through them.
- [x] P0.1d: Design a transaction and lock ordering strategy that coordinates reservation creation with access removal and item deletion, including changes to different shared events.

The findings and transaction contract are recorded in [ADR-021](../adr.md#adr-021-global-wishlist-reservations--phase-0-proposal). Phase 2 implemented and tested the coordination strategy; release verification remains open.

**Acceptance:** The implementation uses the same definition of wishlist access for reads, reservation actions, and loss-of-access cleanup. The concurrency strategy prevents a reservation from surviving loss of its final access path and avoids introducing unsafe lock ordering.

### Phase 0 Verification Checkpoint

- [x] Review the access-path and transaction design against the privacy, archived/cancelled event, and all-access-lost requirements. Approved by the user on 2026-12-04; concurrency remains to be verified during implementation.
- [x] Identify required database migration and any ADR or operational changes before implementation.

## Phase 1: Persist and Authorize Global Reservations

**Outcome:** The backend can safely create, display, and cancel a global reservation. Depends on Phase 0.

**Interim safety gate:** Phase 1 initially restricted the endpoints and viewer projection to test mode. Phase 2 removed that gate after integrating access-loss cleanup; the participant interface remains a Phase 3 task.

### Step 1.1: Add reservation persistence

- [x] P1.1a: Add a migration and model for an active reservation associated with a gift and reserver, independent of events.
- [x] P1.1b: Enforce at most one active reservation per gift in the database; remove reservations when the gift or reserver is deleted.
- [x] P1.1c: Verify upgrade and downgrade behavior and existing gift/account deletion constraints.

### Step 1.2: Add authorized reservation operations

- [x] P1.2a: Add authenticated, CSRF-protected reserve and cancel operations scoped to an accessible participant wishlist. Validate the gift belongs to the target wishlist; reject owner actions and unauthorized access without disclosing reservation information.
- [x] P1.2b: Make creation atomic; return an explicit conflict when another user has reserved the item. Restrict cancellation to the current reserver.
- [x] P1.2c: Extend participant wishlist responses with anonymous status and current-user ownership only for eligible non-owner viewers. Keep all owner-facing projections and responses free of reservation data.
- [x] P1.2d: Preserve reservations on edits and reordering; delete them with their items without changing owner-facing responses or sending notifications.
- [x] P1.2e: Add focused API and database tests for access, owner denial, wrong wishlist/item, anonymity, global cross-event visibility, cancellation, and item deletion.

**Acceptance:** Authorized viewers can reserve and cancel; other viewers see anonymous state across events; owners receive no reservation information and normal owner operations are unchanged.

### Phase 1 Verification Checkpoint

- [x] Run targeted backend tests and migration checks, including database uniqueness and a PostgreSQL concurrent reservation test.
- [x] Inspect owner and non-owner response shapes and error paths for leaks.

Verification on 2026-12-04: `pytest -q tests/test_reservations.py tests/test_wishlist.py tests/test_events.py tests/accounts/test_profile.py` passed (68 tests). An isolated PostgreSQL 17 container passed the reservation integration tests and existing full migration upgrade/downgrade test (3 tests); the competing requests were observed waiting on the advisory guard before release. Phase 2 subsequently added access-revocation race verification.

## Phase 2: Access-Loss and Lifecycle Safety

**Outcome:** A reservation exists only while its reserver can access the owner's wishlist. Depends on Phases 0 and 1.

### Step 2.1: Integrate access changes

- [x] P2.1a: Reevaluate affected reservations when claims, roster membership, events, or accounts are removed or changed. Delete only reservations whose reserver has no remaining shared-event access to the owner.
- [x] P2.1b: Preserve reservations when another access path remains, including an archived or cancelled event whose participant wishlist is readable. Do not release merely because an event ends, is archived, or is cancelled.
- [x] P2.1c: Integrate cleanup transactionally with the relevant membership mutations; retain consistent locking across access changes, creation, cancellation, and item/account deletion.
- [x] P2.1d: Verify restored access does not recreate a removed reservation and neither party's deletion leaves orphaned reservation data.

### Step 2.2: Test lifecycle races

- [x] P2.2a: Test loss of one of multiple shared events and loss of the final access path, for both reserver-side and owner-side membership changes.
- [x] P2.2b: Test claim correction, participant removal, event deletion, and both account-deletion roles as applicable to existing flows.
- [x] P2.2c: Add PostgreSQL race tests for reservation creation versus final access removal, removal of different access paths concurrently, cancellation versus competing reservation, and item deletion versus reservation.

**Acceptance:** Cleanup is correct across all access paths and races; a reservation cannot survive loss of all access or be accidentally released while access remains.

### Phase 2 Verification Checkpoint

- [x] Run targeted lifecycle and PostgreSQL integration tests, including migration and account deletion regression coverage.
- [x] Verify archived and cancelled event access does not mutate event data.

Verification on 2026-12-06: targeted reservation, wishlist, event, and account tests passed (78 tests). An isolated PostgreSQL 17 container passed reservation, event and wishlist concurrency tests, migration checks, and encrypted restore/deletion-ledger replay (25 tests). Guarded races observed both requests waiting before release; the item-deletion race blocked both requests on the wishlist row. Existing frontend wishlist tests passed (7 tests). These checks do not replace Phase 3 UI or Phase 4 release verification.

## Phase 3: Participant Wishlist Experience

**Outcome:** Participants can understand and manage reservations from the existing wishlist view. Depends on Phases 1 and 2.

### Step 3.1: Add localized interaction

- [x] P3.1a: Add available, reserved-by-me, and anonymously reserved-by-another states to the participant wishlist, with reserve and own-cancellation controls.
- [x] P3.1b: Handle pending operations, errors, lost access, and reservation conflicts; refresh stale state after a conflict and integrate with existing polling.
- [x] P3.1c: Keep the owner's view and event-context self-view free of reservation controls and status; preserve existing owner edit, reorder, and deletion flows.
- [x] P3.1d: Add English and Polish text and verify accessible controls, keyboard interaction, and responsive layout.
- [x] P3.1e: Add focused frontend tests for status rendering, successful actions, conflict refresh, and secrecy in the owner view.

**Acceptance:** The existing wishlist view supports the agreed flows in both languages without adding an overview or notifications.

### Phase 3 Verification Checkpoint

- [x] Run targeted frontend tests, lint, type-check, and build.
- [x] Exercise desktop and mobile browser flows, including two shared events, owner secrecy, and an archived or cancelled event.

Verification on 2026-12-06: the full frontend unit suite passed (58 tests), and the build and type-check passed. Frontend lint completed with 0 errors and 157 existing warnings; lint on the changed wishlist files produced no warnings. The wishlist browser suite passed all 12 English/Polish desktop/mobile cases against an isolated PostgreSQL 17 database, including two shared read-only events, anonymous conflict refresh, owner secrecy, keyboard actions, and overflow checks. Full release and accessibility review remain Phase 4.

## Phase 4: Release Verification

**Outcome:** The complete feature is demonstrably safe and ready for review. Depends on Phases 1-3.

### Step 4.1: Verify the full contract

- [x] P4.1a: Run relevant backend/API, PostgreSQL concurrency, frontend, and browser suites; investigate regressions rather than weakening checks.
- [ ] P4.1b: Verify all acceptance criteria in [spec.md](spec.md), including simultaneous reservation attempts, deletion, loss of the final shared access path, and no reservation history.
- [ ] P4.1c: Inspect owner-visible responses and interactions, viewer anonymity, server logs, and localized error messages for leaks.
- [x] P4.1d: Update relevant main specification, operating notes, and ADRs to reflect the delivered feature and any implementation decisions, without claiming tests or deployment that did not occur.

### Phase 4 Verification Checkpoint

- [x] Record the actual commands and results, including any unrun checks and limitations.
- [ ] Demonstrate the feature and request user review before release.

Phase 4 verification:

- `.venv/bin/pytest -q`: 131 passed, 35 deselected. Renaming the PostgreSQL reservation test file resolved a duplicate module-name error during full collection.
- `GIVVI_TEST_DATABASE_URL=<isolated PostgreSQL 17 URL> .venv/bin/pytest -m integration -q`: 35 passed, 131 deselected. The temporary database container was stopped afterward. This includes migration, recovery, and reservation/access concurrency tests.
- `.venv/bin/pytest -q tests/test_reservations.py`: 19 passed, including anonymous response equality, state-independent unauthorized errors, structured request log redaction, and removal without queued notifications.
- `.venv/bin/ruff check tests/test_reservations.py tests/integration/test_reservation_concurrency.py`: passed. Repository-wide `flake8` reports three pre-existing long lines in the reservation unit tests; repository-wide `isort --check-only` reports existing import-format mismatches, including those test files. Both issues are also present at the pre-Phase 4 baseline.
- Frontend unit tests: 58 passed; production build and type-check passed. Frontend lint reported 0 errors and 157 existing warnings. The Playwright wishlist suite passed 12 English/Polish desktop/mobile cases against isolated PostgreSQL, including keyboard actions and overflow checks.

The automated checks do not replace user review, a manual accessibility review (including assistive technology), verification of deployment-specific logs/telemetry, or the existing production deployment and release gates. The development server's raw-path access logs are not suitable for production. No deployment or release approval has occurred.

## Requirement Coverage

| Requirement | Delivery |
| --- | --- |
| Global anonymous reservation, one per gift | Phases 1 and 3 |
| Owner secrecy and server-side authorization | Phases 0, 1, 3, and 4 |
| Edit/delete behavior and no history | Phases 1 and 4 |
| All-access-lost cleanup and event lifecycle | Phase 2 |
| Transactional and concurrent correctness | Phases 0-2 and 4 |
| English/Polish, responsive interaction and existing wishlist behavior | Phases 3 and 4 |

## Backlog After First Release

Purchased or delivered states, expiry, notifications, reservation history, and a cross-wishlist reservations overview are not part of this release. Any future addition requires a separate product and privacy decision.
