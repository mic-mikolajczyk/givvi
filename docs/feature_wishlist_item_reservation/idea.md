# Wishlist Item Reservation Idea

## Problem

Each user has one wishlist that can be shared through several events. When those events take place close together, different people may independently buy the same gift. The wishlist owner should still be surprised by the gifts they receive.

## Core concept

An eligible viewer can secretly reserve an item on another user's wishlist to indicate an intention to buy it. The reservation applies to the item across all events, not just the event through which it was made.

Other eligible viewers can see that the item is reserved, but not who reserved it. The person who made the reservation can recognize and cancel their own reservation. The wishlist owner cannot see reservation information.

## Standard flow

1. A participant opens another participant's wishlist from a shared event.
2. The participant reserves an available item.
3. Eligible viewers of that wishlist in any shared event see the item as reserved.
4. The reserving participant can return to an accessible event wishlist and cancel the reservation.
5. The owner continues to manage the wishlist without being told whether an item is reserved.

## Boundaries of the first release

- Each item has at most one active reservation.
- An item stays reserved until its reserver cancels it, the item is deleted, or the reserver loses all access to its wishlist.
- Editing an item keeps the reservation, but does not notify the reserver.
- There is no separate purchased or delivered status, reservation history, notification, or overview of all reservations.
- Reservation actions are available through archived and cancelled events when the existing wishlist access rules allow viewing; they change the global wishlist reservation, not the event.

See [spec.md](spec.md) for the approved behavior and [plan.md](plan.md) for implementation steps.
