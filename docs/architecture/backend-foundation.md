# Backend foundation

The first release uses a modular monolith. FastAPI owns HTTP and domain service boundaries. Redis-backed workers and WebSocket tracking will be added as use cases are implemented.

## Domain boundaries
Identity and access, customer, merchant, rider, courier, marketplace, dispatch, tracking, payments, finance, notifications, support, and administration. Courier orders and marketplace orders remain distinct records. Both link to a shared delivery task consumed by dispatch and tracking.

## Confirmed product constraints
- One merchant branch per cart and checkout.
- One active delivery per rider.
- Cash on delivery enabled for courier and marketplace, with collection and remittance reconciled separately.
- Launch geography: Accra, Ghana.

## Required consistency controls
- Partial unique index and transactional dispatch for one active assignment per rider.
- One accepted rider per delivery task.
- Atomic stock reservation and immutable checkout item snapshots.
- Signed, idempotent payment webhooks.
- Balanced, append-only double-entry ledger with reversals for corrections.
- Merchant tenant isolation and proof required before delivery completion.
- Separate reconciliation of COD expected, collected, and remitted amounts.

## Implementation sequence
Foundation; identity and permissions; merchant catalogue and inventory; addresses and zones; courier quotes; marketplace checkout; payments and refunds; dispatch; rider location and proof; COD; ledger and settlements; notifications and administration.

This commit is only the backend foundation. It does not claim domain modules or production payment integrations are complete.
