# Architecture Decision Records

## Status and Scope

These records describe the **target implementation**, not a claim that every strategy exists in code. The product authority is [spec.md](spec.md); delivery tasks are in [plan.md](plan.md). Phase 0 implements the foundation; Phase 1 adds accounts, sessions, profile controls, account-email delivery, migrations, and the localized navigation shell. Later-phase decisions remain planning defaults until their delivery phase. Phase 0 product clarifications are recorded in spec section 14; ADR-018 records the MVP signup change.

Each record states context, decision/pattern, rationale and alternatives, implementation, and verification. Update or supersede a record when evidence changes; do not silently introduce another strategy.

## ADR-001: Modular Monolith and Application Factory

**Context:** A small-group product needs maintainability without distributed-system overhead.

**Decision/pattern:** Use one Flask API and a Vue client. Organize backend capabilities into accounts, events, invitations, wishlists, and assignments. Use a Flask application factory and dependency injection through explicit service construction/configuration.

**Rationale/alternatives:** A modular monolith keeps transactions local and deployments simple. Microservices would introduce network failures and duplicated authorization; a single unstructured module would couple unrelated behavior.

**Implementation:** Keep Python code in `givvi`, isolated unit tests under mirrored root `tests/`, and frontend code in a separate frontend directory. Inject clock, randomness, email adapter, and transaction/session dependencies where they vary or need controlled tests. Prefer composition and functions over deep inheritance. Do not build a general dependency-injection framework.

**Verification:** Independent app instances use isolated test configuration; domain behavior can be exercised without starting HTTP servers or contacting providers.

## ADR-002: MVC, Service Layer, and Explicit Projections

**Context:** HTTP handlers must not become the only place where business rules live or leak ORM records.

**Decision/pattern:** Use MVC separation: models represent persisted/domain data, controllers handle HTTP validation and identity, response serializers are API views, and Vue renders the user interface. Application services own use cases and transactions. Authorization policies and state guards are reusable explicit functions.

**Rationale/alternatives:** This separates transport from decisions and makes rules testable. Generic repositories and a full CQRS framework add no demonstrated value; direct ORM usage inside narrowly scoped services is sufficient. Read projections are a data-minimization technique, not a separate CQRS deployment.

**Implementation:** Controllers call services and return allowlisted response objects. Never serialize entire user or assignment models. Provide distinct event-status and own-recipient projections. Vue uses feature components and small composables for shared session, API, and polling behavior; avoid a global store unless shared state actually needs one.

**Verification:** Service tests assert outcomes; API tests assert status, schema, and absence of private fields across roles.

## ADR-003: PostgreSQL, Migrations, and Relational Invariants

**Context:** Claims, assignments, ordering, and admin ownership require reliable consistency.

**Decision/strategy:** Use SQLAlchemy with Alembic migrations and PostgreSQL as the authoritative database. Use explicit relational constraints alongside domain validation.

**Rationale/alternatives:** ORM mapping and migration tooling avoid handwritten persistence scaffolding. SQLite may support lightweight tests but cannot establish PostgreSQL locking or constraint semantics.

**Implementation:** Model users, sessions, tokens, events, roster entries, draw generations, assignments, gifts, and outbox messages. Use an event admin foreign key for single ownership; unique wishlist ownership; unique `(event_id, user_id)` for non-null claims; unique giver and recipient per draw generation; no-self checks; and foreign keys ensuring assignments refer to the correct event roster. Use tombstoned roster references rather than deleting assignment identities. Store money as decimal/numeric, require currency with a known price, and represent unknown price as null.

**Ownership simplification (2026-11-04):** The creator is the sole event administrator; admin transfer is removed from the API and UI. Set the existing admin foreign key at creation and do not reassign it. Account deletion requires cancellation of every administered event, including archived events; cleanup still detaches the deleted account from retained cancelled events. No schema migration is required. Previously transferred events retain their current administrator because no separate original-creator identity was stored; do not guess or silently reassign legacy ownership.

**Verification:** Run migrations from an empty PostgreSQL database and upgrade fixtures. Assert constraint violations and referential integrity, not just ORM validation. Production-equivalent integration tests cannot be replaced by SQLite tests.

## ADR-004: State Guards and Transactional Concurrency

**Context:** Reveal versus reset and competing claims can violate product rules if implemented as separate read/write operations.

**Decision/pattern:** Represent lifecycle explicitly and apply a lightweight state-machine strategy through named transitions and guard functions. Treat event mutations as a unit of work, using a consistent event-row lock before reading mutable event state.

**Rationale/alternatives:** In-process locks fail across workers. Optimistic UI checks alone cannot protect server invariants. Database transactions and constraints are sufficient without distributed locks.

**Implementation:** Keep exchange-date grouping separate from drawing, archive, and cancellation state. Lock the event first for claims, roster changes, enable/reset/reveal, cancellation, and deletion; then validate and mutate in one transaction. Reveal is idempotent; repeated enable cannot regenerate an active draw. Reset is allowed after reveals while the event remains writable; under the event lock it deletes all assignments and the generation row, then clears both drawing flags. Use version checks for event-detail and wishlist-order edits to prevent lost updates. Keep external network calls outside transactions and define a consistent lock order for account cleanup.

**Verification:** Use independent PostgreSQL connections to force racing operations. Prove no partial draw, double claim, reset/reveal ordering that leaves stale assignments, or multiple-admin outcome is possible. A reset that serializes after reveal succeeds and deletes the revealed generation. Return a recoverable conflict rather than hiding a race.

## ADR-005: Unbiased Secret Santa Generation

**Status:** Implemented for Phase 5.

**Context:** Every roster entry must give and receive exactly once without self-pairing, even if the entry is unclaimed when drawing is enabled; custom exclusions are deferred.

**Decision/strategy:** Use secure standard-library randomness to shuffle all recipients uniformly, rejecting permutations with fixed points. Validate the completed derangement before persistence.

**Rationale/alternatives:** Rejection sampling is simple and yields uniform valid permutations for the small rosters in scope; its expected trial count stays small. A shuffled cycle would exclude valid multi-cycle assignments and change the distribution. Do not promise fresh pairings on reset or invent a general constraint solver.

**Implementation:** Eligibility requires at least three roster entries and does not depend on claims. Production uses `secrets.SystemRandom().shuffle`; tests inject controlled shuffles and never rely on statistical outcomes. Generation rejects fixed points with a bounded 1,000-attempt safeguard and aborts without partial assignments rather than introducing a biased fallback. `event_draws` stores the active generation, while `event_assignments` enforces unique givers/recipients, same-event participant references, no-self checks, and per-assignment reveal timestamps. An unclaimed entry is assigned as both giver and possible recipient, but only the account claiming a giver entry can reveal. A warning-confirmed reset is allowed after reveals: it deletes the active generation and assignments, clears drawing history flags, restores setup/deletion eligibility, and requires all participants to reveal again after the next draw. Participants may already know old recipients. Admin status exposes aggregate reveal counts only; the dedicated reveal endpoint loads only the requesting participant's recipient. Frontend animation never computes or downloads the complete mapping.

**Verification:** Parameterized invariants across roster sizes, deterministic controlled cases, failure rollback, and recipient-response privacy. Avoid flaky statistical tests as a correctness gate.

## ADR-006: Same-Origin Sessions and Credential Security

**Context:** A browser-first application needs revocable authentication without exposing long-lived credentials to JavaScript.

**Decision/strategy:** Deploy frontend and API under one origin. Use random opaque session identifiers in HttpOnly cookies backed by PostgreSQL session records; use CSRF tokens for state-changing requests. Hash passwords with maintained Argon2id tooling.

**Rationale/alternatives:** Server sessions simplify logout/revocation and account deletion. Browser-local JWT storage increases credential exposure and complicates revocation. SameSite cookies are helpful but do not replace CSRF protection.

**Implementation:** Store session/token digests rather than raw secrets, rotate on signup/login, expire sessions, and revoke after reset/deletion. Set Secure, HttpOnly, and SameSite=Lax in production; verify request origin and CSRF token. Use expiring single-use email-change/reset tokens and reauthentication for sensitive changes. Verify new email before replacement, but do not require verification of the registration email in the MVP. Never implement cryptographic primitives or password hashing manually.

**Verification:** Immediate signup login, cookie settings, session fixation, expiration, reset replay, CSRF, logout, and unauthenticated-user access tests. Protect secret configuration and prevent debug mode in production.

## ADR-007: Authorization, Invitations, and Data Minimization

**Context:** Link possession must not expose the event, and admin privileges must not reveal assignment recipients.

**Decision/strategy:** Deny by default with explicit ownership/membership policies at each service boundary. Invitation capability grants only the approved claim-entry view until membership is established.

**Rationale/alternatives:** UI hiding and guess-resistant IDs are not authorization. A broad admin serializer risks accidental assignment disclosure.

**Implementation:** Require authenticated accounts for protected operations. Registration email is not proof of address ownership. Allowlist event roster names and reveal status; exclude account names/emails and assignment mapping. Store invitation secret digests and rotate/revoke the capability; do not auto-claim entries from emailed addresses. Keep secrets out of query/access logs and referrers using redaction and Referrer-Policy. Use a dedicated current-user reveal route rather than an arbitrary participant-recipient lookup. Limit invitation attempts and recheck access on every request.

**Verification:** Build a role/action matrix for outsider, invite holder, member, owner, and admin. Test cross-event identifier substitution, revoked links, claim correction, and all response fields. The promise applies to app roles, not unrestricted database operators; document and tightly restrict infrastructure access.

## ADR-008: Input Safety, Abuse Controls, and Browser Defenses

**Context:** Descriptions, gift links, auth endpoints, and email sending are untrusted inputs and abuse surfaces.

**Decision/strategy:** Validate structured input server-side, escape text, and use defense in depth.

**Rationale/alternatives:** Client validation improves usability but is bypassable. Server-side link previews would add SSRF risk and are unnecessary in v1.

**Implementation:** Use schema validation, length/range limits, parameterized ORM queries, strict EUR/PLN event currency, and IANA time-zone validation. Permit HTTP/HTTPS gift URLs only; do not fetch external URLs. Use safe external-link attributes, a restrictive CSP, HTTPS/HSTS once HTTPS deployment is verified, and no permissive credentialed CORS. Apply shared-storage rate limiting to login, registration, resets, invitations, and claims; Phase 1 uses atomic SQLAlchemy upserts in PostgreSQL. Normalize email counters consistently with credential lookup. In-memory counters alone are not a production multi-worker guarantee. Use generic auth/recovery messages to reduce enumeration.

**Verification:** Invalid payload, XSS, scheme injection, open redirect, rate limit, and oversized request tests; check production headers and proxy trust configuration.

## ADR-009: Transactional Outbox and Email Adapter

**Context:** Email-address changes and recovery must survive email-provider outages without holding database locks. Signup must not depend on email delivery.

**Decision/pattern:** Use the transactional outbox pattern and a small email-provider adapter. Store delivery intent with the business transaction; a separate worker sends committed messages.

**Rationale/alternatives:** Direct sends can succeed before a failed commit or disappear after one. A PostgreSQL outbox avoids needing a message broker for v1; a worker adds operations but provides recoverable delivery.

**Implementation:** Worker claims messages safely, sends with provider timeouts, tracks attempts, and retries transient failures with capped exponential backoff/jitter. Permanent failures become operator-visible. Use provider idempotency keys where supported; otherwise acknowledge possible duplicate delivery under at-least-once semantics. Encrypt temporary token-bearing payloads with a managed deployment secret and purge after delivery/expiry; never log bodies or tokens. Development uses a local inbox and integration tests use an adapter fake.

**Verification:** Transaction rollback queues nothing; worker crash/restart, provider timeouts, duplicate delivery, redaction, and payload expiry are tested. Templates support both languages and English fallback.

**Phase 7 implementation defaults (2026-10-28):** At most five leased delivery attempts; expired leases are recoverable but an exhausted final lease is not sent again. Retry delays start at 30 seconds, double up to 600 seconds, and add 0-30 seconds of secure jitter. Payloads are purged after delivery, expiry, or terminal failure. Non-payload terminal rows are removed after seven days. Error-level exhausted/permanent-delivery logs and protected aggregate outbox metrics are monitoring inputs, not a substitute for configuring an external alert receiver. SMTP delivery is at least once: a crash after provider acceptance can duplicate an email. No exactly-once claim is made.

## ADR-010: Localization, Money, and Time

**Context:** Polish is a primary target language, but language is not the same thing as an event's currency or time zone.

**Decision/strategy:** Use Vue internationalization catalogs for UI and localized backend email templates. Store language, currency, and time zone separately.

**Rationale/alternatives:** Translating after implementation leaves inaccessible flows. Implicit currency conversion or language-driven changes to stored money would violate the spec.

**Implementation:** Default to English, support Polish, and use stable error codes translated by the client. Set event currency once from user language, then retain explicit selection. Use decimal arithmetic; compare prices only for equal currencies and known values. Keep exchange date as an event-local date, optional time separate, and technical timestamps in UTC. Render localized dates/numbers without changing stored values.

**Verification:** Catalog completeness, Polish email/browser flows, unknown-price display, equal/above/mismatched currency cases, and date boundaries including daylight-saving changes.

## ADR-011: API Errors, Recovery, and Logging

**Context:** Expected conflicts need actionable feedback; unexpected failures must be observable without disclosing private data.

**Decision/pattern:** Use typed domain errors mapped centrally to a consistent API error envelope. Use structured JSON logging and request correlation.

**Rationale/alternatives:** Scattered exception handlers yield inconsistent responses. Raw exceptions expose internals; swallowing them masks defects. Error reporting and user messaging have different audiences.

**Implementation:** Return `code`, safe `message`, allowlisted `field_errors`, and `request_id`. Map malformed input to 400, missing authentication to 401, disallowed operations to 403, inaccessible/missing resources to a consistent 404 policy, stale/state conflicts to 409, schema validation to 422, throttling to 429 with retry guidance, and dependency unavailability to 503. Unexpected exceptions produce a generic 500 and one redacted server-side stack trace. Roll back transactions before responding; translate known constraint violations rather than broadly treating all database errors as conflicts.

Frontend pages show loading/empty/error states, preserve user input, handle expired sessions, and refresh on conflicts. Retry safe reads and transient worker failures with bounds; do not blindly retry mutations or invalid credentials. A repeated reveal safely returns the existing result.

Log request ID, route template, status, duration, operation, and opaque identifiers only when needed. Log security/lifecycle audit actions separately from detailed diagnostics; never log passwords, session/invite/reset secrets, bodies, emails, wishlist content, or giver-recipient pairs. Do not record raw URLs with secret query parameters. Configure access-controlled retention and redact provider/database exception details. No silent exception handling; expected rejections use appropriate informational/warning levels rather than noisy stack traces.

**Verification:** Error-envelope contract tests, input preservation, transaction rollback, sensitive-value log scans, and trace correlation during simulated outages.

## ADR-012: Polling and Measured Performance

**Context:** Small groups need fresh state, not a push-event platform; unchecked polling and ORM loading can still overload the API.

**Decision/strategy:** Use visibility-aware polling and efficient bounded reads. Optimize from measurements, not speculative caches or sharding.

**Rationale/alternatives:** WebSockets add connection management and synchronization complexity. Shared caching of private event projections risks leakage and stale authorization.

**Implementation:** Poll active event pages at a configurable interval, pause in background, cancel obsolete requests, back off after errors, and immediately invalidate relevant client queries after mutations. Use conditional requests where useful, private/no-store caching for recipient and sensitive responses, and no shared sensitive-response cache. Paginate event/gift lists where needed, bound request payloads/rosters, eager-load only required relationships, and index membership, assignment lookup, ordered gifts, token/session expiry, and pending outbox access based on query plans. Keep transactions short and avoid provider calls under locks. Use deployment-sized database pools and request/statement timeouts.

**Verification:** Count queries to detect N+1 behavior; use PostgreSQL query plans and representative load tests. Measure p95 latency, error rates, lock waits, and polling load before agreeing numeric release budgets. Do not advertise unmeasured capacity.

**Phase 7 implementation defaults (2026-10-28):** Visible event/list/wishlist views refresh every 15 seconds, backing off to at most 120 seconds after failed reads. Hide/unmount/route changes and mutations abort obsolete refreshes; generation checks reject stale results. Editing pauses refresh to preserve input. Allowlisted authorized event projections support ETags after authorization; the browser retains at most 20 projections in session-local memory and invalidates them on mutations/session changes. Server responses remain `no-store`; invite links and recipients never receive validators. A GET of `/reveal` returns only an already revealed current-user recipient and cannot reveal a new assignment. Event-list rosters are batched into one page-scoped query, avoiding measured N+1 behavior. PostgreSQL connections use bounded pools (5 plus 5 overflow per process), three-second connection/pool/lock waits and ten-second statement timeouts; deployment sizing must account for API workers and mail workers together.

## ADR-013: Account Deletion and Retained History

**Context:** Deleting an account must remove personal data without changing other participants' assignments.

**Decision/strategy:** Separate event roster references from live account identities and use anonymized tombstones for retained history.

**Rationale/alternatives:** Cascading deletion of assignments invalidates the exchange. Retaining a profile with a deleted flag does not meet the intended personal-data removal.

**Implementation:** After approved admin-departure handling, revoke sessions/tokens, remove wishlist/profile data, detach user references, and replace retained identity labels consistently. Remove pending personal email payloads. Preserve opaque participant/assignment references. Apply the approved policy to names that themselves contain personal data. Keep only the opaque account ID and deletion timestamp in the deletion ledger; restore tooling reapplies those records before access is reopened. Keep the ledger separately from restorable snapshots, expire backups within 30 days, and do not promise immediate physical deletion from retained backups.

**Verification:** Deletion fixtures before and after drawing, required cancellation of administered events, stale-token rejection, history integrity, and checks for retained identifying fields. Product ambiguities must be settled through plan step 0.1 before implementation.

## ADR-014: Risk-Based Testing and Continuous Delivery

**Context:** The largest risks involve access boundaries, cross-request races, and browser flows rather than raw line coverage.

**Decision/strategy:** Use a layered test strategy: focused domain tests, Flask API contracts, PostgreSQL transaction tests, Vue component tests, and a small set of Playwright journeys.

**Rationale/alternatives:** Mock-only tests cannot prove persistence or authorization behavior. Browser-only suites are slow and poor at forcing race conditions. A 100% coverage target encourages low-value tests.

**Implementation:** Follow pytest conditions/action/expectations and shared fixtures under root `tests/`. Mock external adapters, not the function under test. Use real PostgreSQL for locking, migrations, and constraints. Use controlled clocks/randomness for deterministic tests. Check EN/PL mobile/desktop journeys and reduced-motion accessibility. Run lint, type/build, tests, dependency checks, and migration checks in CI; require behavior evidence for each slice.

**Verification:** Every acceptance area has mapped checks in the plan. No skipped critical integration scenario can count as a completed release gate.

## ADR-015: Docker Deployment, Observability, and Recovery

**Context:** V1 needs dependable operation with a small operational footprint.

**Decision/strategy:** Use Docker-packaged frontend/API and outbox worker, same-origin HTTPS routing, and managed PostgreSQL. Defer Kubernetes and service decomposition.

**Rationale/alternatives:** Simple deployment reduces maintenance; production still requires an explicit migration, backup, and rollback process. Containers alone do not supply these guarantees.

**Implementation:** Use non-root containers, a production WSGI server, least-privilege database credentials, external secrets, pinned/scanned dependencies, and no debug mode. Run migrations as a controlled deployment step, not from every worker startup. Use expand/contract changes where rollback compatibility matters. Collect protected aggregate metrics for latency, failures, pool/lock pressure, outbox backlog, and delivery failures without sensitive labels. Separate liveness from dependency readiness; provider outage should not kill healthy API processes. Configure automated encrypted backups and test restoration in isolation.

**Verification:** Rehearse deployment/rollback, restore a backup, simulate database/email outages, and verify alerts and redaction. Record actual recovery objectives and capacity after rehearsal rather than asserting unsupported guarantees.

**Phase 7 deployment contract (2026-10-28):** Non-root Gunicorn API/mail images and a non-root Caddy frontend provide same-origin HTTPS. Production mode rejects debug/testing, insecure cookies/origins, non-PostgreSQL databases, database TLS without `verify-full`, plaintext SMTP, the example encryption key, and missing/short metrics credentials. Secrets are supplied as mounted files, not image build arguments. Metrics require a separate bearer credential and expose aggregates only. Application request logs allowlist route templates, duration, status, and generated request IDs; neither proxy nor WSGI raw-URL access logs are enabled. Database migration/restore tasks use a separate owner credential; runtime roles have DML only. Backup and deletion-ledger exports must be encrypted and retained separately off-site, with backup expiry within 30 days. Local rehearsal does not certify a managed-provider backup schedule, external alert receiver, or a closed-group pilot; those remain explicit release gates.

## ADR-016: Deliberate Scope Control

**Context:** The original idea includes functionality explicitly deferred during product refinement.

**Decision/strategy:** Keep v1 focused on the event-to-reveal loop and reusable wishlists. Use backlog prioritization rather than speculative plugin systems or dormant features.

**Rationale/alternatives:** Global reservations create cross-event privacy and concurrency requirements. Exclusions change assignment feasibility. Kubernetes, social login, payments, and push notifications add unrelated dependencies.

**Implementation:** Do not add reservation status, conversion, exclusions, notification center, or payment schemas/UI for v1. Existing module boundaries allow later extension without predicting its full design. Any future feature needs an approved spec change, dedicated acceptance criteria, and a new or superseding ADR.

**Verification:** Release review checks both included requirements and absence of deferred behavior. Update this record only when scope is deliberately revised.

## ADR-017: Phase 0 Foundation and Verification Checkpoint

**Status:** Implemented foundation; user review is required before Phase 1.

**Context:** The repository initially contained planning documents only. The first increment must prove the development toolchain and frontend-to-database path without pretending account or event features exist.

**Decision/strategy:** Expose separate `/api/health/live` and `/api/health/ready` endpoints. Readiness executes a database query and returns only `ready` or `unavailable`; liveness does not require PostgreSQL. Serve a minimal bilingual status view through Vite's same-origin development API proxy.

**Implementation:** Each Flask factory call creates an independent SQLAlchemy engine. Missing database configuration fails at startup; PostgreSQL connections use a three-second connection timeout. Readiness failure logs a constant warning without connection details, returns 503, and disables caching. The Vue view has loading, success, unavailable, and retry states, a bounded cancellable request, and English/Polish text. Use the maintained `@lucide/vue` package rather than its deprecated predecessor. Local PostgreSQL and Mailpit bind only to loopback with persistent database storage; example passwords are placeholders, never production credentials.

**Rationale/alternatives:** A process-only readiness check would hide database outages. A mock database cannot validate the integration path. Production WSGI, structured application errors/logging, authentication, migrations, and email delivery remain in their planned phases; the local Flask server is development-only.

**Verification:** Backend tests begin with a missing-package failure; component tests begin with missing-view/translation failures. PostgreSQL integration tests explicitly fail without their configured database, rather than silently skipping. Browser tests exercise actual readiness and error recovery on desktop/mobile. CI installs browser dependencies; hosts without those libraries can use the version-matched Playwright Docker image. Migration checks begin when Phase 1 introduces migrations.

## ADR-018: Immediate Signup Login for the MVP

**Status:** Accepted by the user on 2026-10-07; supersedes registration-verification requirements in earlier planning.

**Context:** The MVP should not make users wait for an email or leave the application before their first session.

**Decision:** Create the user, one wishlist, and authenticated session in one transaction. Rotate the anonymous session and CSRF token, return 201, and route directly to the dashboard or a validated internal return destination. Signup creates no email or verification token. Duplicate registration returns a generic 409 failure and never authenticates an existing account.

**Security tradeoff:** Signup no longer proves email ownership. A mistyped or impersonated address can be registered, and successful versus failed signup can reveal address availability. Keep rate limits, password hashing, CSRF, session expiry, and explicit event membership. Do not grant membership based only on an email match. Recovery still requires inbox access; changing an address requires the current password and confirmation at the new address. Broader anti-abuse/address-ownership measures remain future product decisions.

**Cleanup and migration:** Remove verification gates, resend controls/templates, and the user verification flag. Keep `/verify` only for email-change confirmation. Migration `0002_no_signup_verification` removes old signup tokens and the obsolete column without deleting accounts. The worker discards account emails whose tokens are missing, expired, or no longer supported, including old queued signup emails. Original migrations remain unchanged. Downgrade restores the nullable column and old constraint, not consumed/discarded tokens or prior verification timestamps; reverting to the old policy requires fresh verification.

**Verification:** Test immediate protected access, session rotation, no signup email, duplicate-account isolation, complete rollback on session failure, retained recovery/email-change behavior, and PostgreSQL migration/concurrency invariants. Browser journeys cover immediate signup and the remaining real-email flows in English and Polish on desktop/mobile.

## ADR-019: Revocable Event Invitations and Self-Service Claims

**Status:** Accepted for Phase 3 implementation.

**Context:** Invitees need to choose a pre-created roster entry without gaining event membership or private event details merely by possessing a link. Accepted members must be able to share the active link even though raw invite secrets must not be stored in plaintext.

**Decision:** Generate a random capability token, store its SHA-256 digest for validation, and store a Fernet-encrypted copy solely to return the active link to authorized event members. Put the token in the URL fragment, never its path or query. The browser stores it in tab-scoped session storage and removes it from the address bar before making API requests. Preview uses a rate-limited POST body and an allowlisted projection containing only roster names and availability. Claiming requires authentication, CSRF, an existing unclaimed entry, and the active link token.

**Claim and sharing behavior:** Serialize claims, corrections, and roster mutations on the event row, retaining the database uniqueness constraint as defense in depth. Claim correction releases the mistaken claim; the participant can then claim the intended available entry. Invitations are link-only; the email invitation UI, API endpoint, and queue producer have been removed. The worker discards legacy queued invitation emails without invalidating shared links. Links remain valid until event state blocks them or the admin revokes/regenerates them.

**Rationale/alternatives:** Digest-only storage would prevent members from retrieving the still-active link for sharing. Plaintext storage would make a database read sufficient to impersonate an invite holder. Keeping the digest authoritative and encrypting the recoverable copy under the existing managed outbox key provides validation and controlled sharing without adding a new secret-management subsystem. A token in query/path risks access-log and referrer disclosure; a fragment is not sent in HTTP requests. Email matching does not establish membership; the recipient must still sign in and explicitly claim.

**Verification:** Assert the preview schema excludes event details and account data, invalidated tokens stop working, only admins can regenerate/revoke, and members can retrieve the active link. Verify the removed email endpoint returns 404 and the worker discards legacy invitation emails while preserving account emails. Use PostgreSQL races to verify one winner for competing claims, at most one entry per account, and serialization against roster removal. Browser tests cover fragment scrubbing, login/registration continuation, claim conflicts, and the authorized event transition.

## ADR-020: Wishlist Ordering and Event-Scoped Viewing

**Status:** Accepted for Phase 4 implementation.

**Context:** Owners need reusable prioritized gifts, while event members need a read-only view that does not disclose account identity or let organizer status bypass a participant claim.

**Decision:** Persist zero-based gift positions with a unique `(wishlist_id, position)` constraint. Serialize mutations on the owning wishlist row and increment an `order_version` whenever membership or order changes. Reorder requests submit the complete gift ID list and expected version; reject stale versions and duplicate, missing, or foreign IDs. Gift prices use decimal storage and require EUR or PLN exactly when a price is known. Validate HTTP/HTTPS gift links without fetching them. Event-scoped reads recheck that both the requester and target roster entry are claimed in that event, then return an allowlisted event budget/currency, roster name, and gift projection. Viewer pages expose no mutation controls.

**Reservation refinement:** ADR-021 adds reservation-only controls for eligible non-owner viewers; owner gift editing remains unavailable in participant views.

**Rationale/alternatives:** Parent-row locking serializes create/delete/reorder across workers, while the version check gives stale browser tabs a recoverable conflict rather than silently overwriting priority. Relational constraints remain a defense against invalid persisted prices and duplicate positions. A membership-checked projection prevents event admins who have not claimed an entry from being treated as participants and avoids exposing account names or email. Server-side link fetching is unnecessary and would create an SSRF boundary.

**Verification:** SQLite/API tests cover owner isolation, validation, deletion compaction, projection privacy, membership revocation, and budget comparison. PostgreSQL tests cover migrations, currency/price and position constraints, and simultaneous stale reorders. Desktop/mobile browser flows cover EN/PL owner management and participant viewing. Descriptions render as escaped Vue text; reservation behavior was added later under ADR-021, while purchase state remains absent.

## ADR-021: Global Wishlist Reservations — Phase 0 Proposal

**Status:** Phase 0 design approved on 2026-12-04. The feature is implemented; Phase 4 verification and user review are in progress. This feature refines ADR-020's read-only viewer scope without changing the existing access rules.

**Existing access contract:** `get_participant_wishlist` checks that the requester has a claimed entry in the requested event and that the target entry in that event is claimed and has a wishlist. A claimed user may view their own entry; an unclaimed event admin and an outsider receive `not_found`. There is no archived, cancelled, drawing, assignment, or date filter. Thus a shared path exists exactly when both accounts have claimed entries in the same existing event, including archived or cancelled events. Extract this predicate for authorization and cleanup; event-scoped operations must additionally validate the specific event and target entry. Owner self-views must use the ordinary gift projection.

**Existing access-changing paths:** Claim creation adds a path. Admin claim correction clears a claim; direct roster removal currently rejects claimed entries and therefore removes no access path. Event deletion cascades its roster and is blocked if drawing is or was enabled. Account deletion detaches all of the account's participant entries, deletes its gifts and wishlist, and deletes the user; retained events are not generally deleted. Recovery also calls the same account-erasure logic through deletion-ledger reapplication. Archive, cancellation, date changes, draw transitions, and invitation revocation do not remove claimed membership and must not release reservations.

**Privacy and response boundaries:** Owner wishlist GET, gift create/edit/delete and reorder use `gift_view` or reservation-independent codes. Event-context wishlist GET currently uses that same projection, returning an event-specific name and budget. Keep `gift_view` reservation-free and add an explicit viewer-only projection after authorization and owner exclusion. Mutation authorization, target and gift ownership checks must precede any reservation lookup or conflict response. Owners and inaccessible resources get a reservation-independent rejection; other viewers receive only anonymous state and whether it is theirs. Do not log reservation data. The event wishlist response is hashed for an ETag only after authorization; the frontend caches it per path in session memory, clears the cache on mutations/session changes, and polls with backoff. Preserve these properties and ensure the owner response and ETag are independent of reservations.

**Coordination:** For the first release, use one dedicated PostgreSQL transaction-scoped advisory lock as a coarse reservation/access guard. Acquire it after CSRF validation where applicable but **before** `require_user`, since `require_user` takes a user row lock. All participant-wishlist reads, reservation create/cancel, claim creation/release, event deletion, account deletion and deletion-ledger reapplication must participate; future membership-changing paths must do so too. Reads need the guard to avoid projecting a target whose claim changes between authorization and serialization. Use a documented, application-specific advisory-lock key; never depend on process-local locking. SQLite may exercise functional paths but cannot establish this contract. The guard serializes these operations across events and users, including access additions, and is held until commit or rollback; test and monitor contention and the existing three-second PostgreSQL lock timeout.

After the guard, preserve existing actor-user then event-row ordering for event mutations. Reservation mutations recheck the requested event membership and target after acquiring the guard, reject the owner, then lock the owner's wishlist and gift in that order before checking or changing the reservation. Owner gift mutations already lock actor, wishlist, then gift; they need not take the guard, and reservation operations must not subsequently lock the owner's user or an event row. Account deletion takes the guard before the actor lock and retains its existing erasure transaction. Do not acquire the guard from inside a service after caller-held user, event, wishlist, or gift locks. Review all entry points, including direct service callers, and preserve the order when implementing; a lock timeout or database failure must be surfaced, not reported as success.

For claim release and event deletion, identify affected claimed users before changing membership, flush the change, then remove only affected reservations whose reserver and owner no longer share any event. Check both owner and reserver roles and all surviving event states. The guard prevents another claim, revocation, or reservation mutation from invalidating that check, including concurrent removals in different events. Account deletion relies on cascades for reservations on its gifts and those made by the deleted user; ledger reapplication must do the same, including when a restored account no longer exists. No cleanup is needed for deleting an unclaimed roster entry. Reservation cancellation and item deletion are serialized by the wishlist/gift locks and foreign keys; an insert must recheck the gift after locking it.

**Persistence and deployment:** A new migration after `0009_event_linked_outbox` should add an active-reservations table with a unique or primary-key gift reference, a non-null indexed reserver reference, and cascading foreign keys to the gift and user; it must not contain an event or history. Downgrade drops the table and permanently discards active reservations; verify both directions on PostgreSQL. Deploy migration and all cooperating application writers as a coordinated change: older workers do not take the guard, so mixed-version writes cannot uphold the invariant. Recovery/restore procedures must run the compatible schema and deletion-ledger cleanup before reopening access.

**Phase 2 implementation:** Participant wishlist reads and reservation actions, claims and claim releases, event deletion, account deletion, and deletion-ledger reapplication take the advisory guard before user or event row locks. Claim release and event deletion flush the membership change before removing affected reservations lacking a remaining shared path; account erasure removes the account's reservations and cascades its gifts. Roster removal is limited to unclaimed entries and needs no reservation cleanup. The Phase 1 test-only gate is removed. Service callers performing membership or account mutations must acquire the guard before acquiring user or event row locks; recovery reapplication acquires it itself.

**Phase 3 interface:** Participant wishlists display reservation controls only when the server supplies a reservation state; owner and self-view projections remain status-free. Actions pause polling, prevent duplicate submissions, and refresh authoritative state after success or failure. Conflicts and lost access are reported without revealing identity; failed refreshes hide stale controls until polling recovers. English and Polish controls have item-specific accessible names.

**Phase 4 privacy review:** Structured application request logs contain a route template and status but no raw path, gift, event, or user identifiers, or reservation payload. Status still signals an attempted reservation action, so logs require restricted access. Gunicorn and Caddy access logs are not enabled in the supplied production configuration; Flask's development server does log raw paths. External proxy, monitoring, and database logging remain deployment review gates. API tests compare unauthorized error bodies before and after reservation, inspect anonymous projections and formatted logs, and check removal without queued notifications.

**Verification:** Focused API tests cover access, owner secrecy, archived/cancelled paths and lifecycle cleanup. PostgreSQL tests exercise overlapping reservation, claim/event removal, cancellation, gift/account deletion, migration, and deletion-ledger recovery; see the feature plan for commands and results. These tests establish the covered scenarios, not a measured contention limit or deployment readiness. User review and remaining interface/release checks are still required.
