# Wishlist Item Reservation Specification

## 1. Overview

This specification defines the first release of secret, global reservations for wishlist items. A wishlist belongs to one account and is reused across events; a reservation belongs to an item, not an event or Secret Santa assignment.

This feature specification supersedes the statements excluding reservation status in the [main product specification](../spec.md) for this feature only. Existing requirements remain in force unless this document explicitly refines them. The [implementation plan](plan.md) describes delivery, not additional product requirements.

## 2. Product Goals

- Reduce duplicate gifts across events by making an item's reservation visible to eligible viewers in every event.
- Preserve the owner's surprise by keeping reservation information out of the owner's interface and API responses.
- Allow the reserver to recognize and cancel their own reservation without revealing their identity to other viewers.
- Preserve the existing wishlist and event experiences, including event-specific participant names and budget highlighting.

## 3. Users and Access

### Wishlist owner

The owner manages their own wishlist. They cannot reserve their own items and must not be told whether their items are reserved. This also applies if they access their own wishlist through an event participant URL.

### Eligible viewer

An eligible viewer is a signed-in user, other than the wishlist owner, who can view the owner's wishlist under the existing server-side access rules. Currently this requires both users to have claimed participant entries in a common event; an event administrator who is not a participant does not gain wishlist access merely by being an administrator. The target participant must be associated with an account.

Any eligible viewer may reserve an available item, regardless of Secret Santa assignment or whether the assignment has been revealed. An unclaimed participant has no accessible account wishlist under the existing rules.

### Reserver

The reserver is the eligible viewer who created the active reservation. Only this user can manually cancel it. A reserver can distinguish their own reservation from another user's reservation, but no viewer is shown another reserver's identity.

## 4. First-Release Scope

### Included

- One active reservation per wishlist item, shared across all events.
- Reservation and cancellation from an accessible participant wishlist.
- Anonymous reserved/available status for eligible non-owner viewers, plus an indication of the current viewer's own reservation.
- Automatic removal when the item is deleted or the reserver loses all access to its owner's wishlist.
- Server-side authorization, privacy, and concurrent reservation protection.
- English and Polish interface text and existing polling-based refresh.

### Out of scope

- Purchased or delivered status, automatic expiry, and expiry based on an event date.
- Reservation history and a separate overview of a user's reservations.
- Notifications about reservation changes, item edits, or item deletion.
- Multiple simultaneous reservations for an item.
- Revealing a reserver's identity or using a Secret Santa assignment as an access restriction.

## 5. Reservation Requirements

### Creation and visibility

- An eligible viewer may reserve an available item. The reservation is global for that item and must be reflected when another eligible viewer opens the same wishlist through any shared event.
- At most one active reservation may exist for an item, including when requests occur concurrently.
- Eligible viewers see whether each item is available, reserved by themselves, or reserved by someone else. The latter state must not identify the reserver.
- A viewer cannot modify another user's wishlist or cancel another person's reservation.
- The owner sees the normal wishlist without reservation status, ownership indicators, reservation controls, counts, or other reservation-derived data.
- Reserving an item is an intention to buy, not proof that it was purchased or delivered.

### Cancellation and duration

- The reserver may cancel their reservation while they retain access to the wishlist. Once cancelled, the item is available to other eligible viewers.
- The reservation does not expire automatically, including after an event's exchange date or after a gift is delivered. The reserver must cancel it manually unless another removal rule applies.
- The first release does not keep reservation history for this feature after cancellation or automatic removal. This does not promise immediate physical removal from existing backups, which remain subject to the application's existing backup and deletion policy.

### Owner changes

- Editing any item field, including name, description, link, price, or currency, preserves the reservation. Reordering also preserves it.
- The reserver is not notified about edits. An edit can substantially change the item, so the reserver must revisit the list to see its current details.
- Deleting an item removes its reservation. The owner receives the same deletion experience as for an unreserved item: no reservation-specific warning, blocking, or notification. The reserver is not notified.

### Access and event lifecycle

- Access is determined by the existing participant-wishlist read rules, not by whether an event is current or a draw is active.
- Archived and cancelled events remain usable as access paths when their existing wishlist read rules permit access. Reserving or cancelling through them is permitted: it changes a global wishlist reservation, not the event itself. This is a specific clarification of the main specification's read-only event rule.
- If an access path disappears, including through claim correction, participant removal, event deletion, or account deletion, keep the reservation if another shared event still grants the reserver access to the owner's wishlist.
- If the reserver loses access through every shared event, remove the reservation automatically. Reclaiming access later does not restore a removed reservation.
- Deleting the reserver's account removes their reservations. Deleting the owner's account or wishlist removes its items and their reservations under the existing deletion policy.

## 6. Interface and Navigation

- Extend the existing participant wishlist view; do not introduce a separate reservations page.
- Show an available item with a reserve action, an item reserved by the current viewer with a cancel action, and an item reserved by another viewer with an anonymous reserved state and no cancel action.
- Handle loading, failed requests, lost access, and stale reservation state explicitly. If a competing user wins a reservation, inform the viewer that the item is already reserved and refresh the displayed state.
- Preserve owner editing and ordering, event navigation, matching-currency budget highlighting, responsive layout, and keyboard accessibility.
- Provide English and Polish text. Periodic refresh should update status without disrupting existing owner edit/save behavior.

## 7. Privacy and Security Requirements

- Enforce membership, target ownership, item ownership, and mutation authorization on the server for every request. Authentication and existing CSRF protection apply to mutations.
- Do not return reservation data to the owner in any owner-facing response, including the event-context wishlist, owner CRUD/order responses, mutation errors, or reservation endpoints. Do not expose it through reservation-specific warnings or changes to owner operations.
- Other viewers receive only the status needed for the interface and whether a reservation is their own; do not disclose the reserver's user ID, name, email, or other identifying information.
- Do not use logs, telemetry, or errors to disclose reservation status or reserver identity to unauthorized users. Error responses for inaccessible resources must not reveal their existence or reservation state.
- Protecting the surprise applies to application access and responses. It cannot prevent the owner from seeing information on another person's device or being told by another person.

## 8. Data and Concurrency Requirements

- Persist an active reservation against the item and reserving user, independently of any event. Database constraints must enforce at most one active reservation per item.
- Remove active reservation data when the item or reserver is deleted. Do not store a separate historical record for this feature.
- Creation must be atomic: simultaneous attempts for the same item yield at most one successful reservation, and the losing eligible viewer receives an appropriate conflict response.
- Cancellation, item deletion, access revocation, and reservation creation must remain correct when they race. Recheck authorization and access under a consistent transactional concurrency strategy; no active reservation may remain after the reserver has lost all access.
- Do not treat the event used for the request as the reservation's owner or as the only possible access path. A reservation remains valid while any shared event grants access.

## 9. Acceptance Criteria

- A viewer reserves an item through one event; an eligible viewer through a different event sees it as reserved without seeing the reserver's identity.
- The reserver can identify and cancel their reservation; another viewer and the owner cannot cancel it.
- The owner sees no reservation information through either owner or event-context APIs and can edit, reorder, and delete items normally.
- Two concurrent reservation attempts cannot create two active reservations; the loser receives an explicit conflict and sees refreshed status.
- Editing preserves the reservation; deleting the item removes it without a reservation-specific owner response.
- Removing one shared event or claim preserves a reservation when another access path remains; removing the final path releases it. Later restored access does not recreate it.
- Archived and cancelled events with retained access allow viewing, reserving, and cancelling without mutating event data.
- Account deletion removes affected reservations, and no notification, history, purchased state, or reservations overview is introduced.
- Relevant API, PostgreSQL concurrency, frontend, and browser tests verify authorization, secrecy, lifecycle, both languages, and existing wishlist behavior.
