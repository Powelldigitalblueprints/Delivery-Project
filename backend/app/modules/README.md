# Domain modules

Domain code will be added as cohesive modules under this directory: identity, customers, merchants, riders, courier, marketplace, dispatch, tracking, payments, finance, notifications, support, and administration.

Courier orders and marketplace orders remain separate domain aggregates. Both create a shared delivery task consumed by dispatch and tracking. Each module should own its business rules and expose service interfaces to other modules.
