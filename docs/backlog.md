# Backlog

This document contains a list of features and improvements that are planned for future releases of the project. The items in this backlog are not yet prioritized and may be subject to change based on user feedback and development progress.

## Ticket Schema

- Title: Title with ID and status indicator as a prefix (e.g., [ ] FR-001: Some item, [x] FR-002: Another item)
    - FR: Feature Request
    - IM: Improvement
    - DS: Design Specification
    - BUG: Bug Report / bugfix request
    - TASK: General task or action item
    - RF: Refactoring

- Priority: [Low/Medium/High]

- Description: [A brief description of the feature or improvement]
    - Who: Description of the person or role affected by the current status, flow, behavior, or problem.
    - What: Description of current status, flow, behavior or problem. Explanation of the context and any relevant details.
    - How: Description of an expected solution, approach, or implementation details. Usually answers the question "what should be done" or "what i want to achieve".
    - Why: Explanation of the rationale behind the proposed solution or improvement, including the expected benefits and impact. This may help to address questions or concerns that arise during the review or implementation process.

- Status: [To do/In Progress/Completed] 
    - `[ ]` to do
    - `[...]` in progress
    - `[x]` done (according to definition of done). 

- Comments: [List of additional inputs or notes. Helps clarify or provide context additional context which raised during the work process. If a description has ambiguity or simply lack of information - highlight it and raise a question. It may also be used as a simple short report of last status]

## Ticket example

 - [...] Title: FR-001: Wishlist item reservation

    **Description:** 
    - Who: User of the app
    - What: Currently, each user has one wishlist that can be shared through several events. When those events take place close together, different people may independently buy the same gift. The wishlist owner should still be surprised by the gifts they receive.
    - How: Allow eligible viewers to reserve wishlist items globally and anonymously without automatic expiry.
    - Why: To reduce duplicate gifts while preserving the owner's surprise.

    **Status:** In Progress

    **Comments:**
    - Each item has at most one active reservation but each user can have multiple reservations across different items on single or multiple wishlists.
    - Implementation is complete; feature review and release approval remain pending. See the [feature plan](feature_wishlist_item_reservation/plan.md).


## Backlog Items

...
