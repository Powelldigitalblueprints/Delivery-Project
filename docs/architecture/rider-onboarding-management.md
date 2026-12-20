# Rider onboarding and account management

## Authenticated endpoints

- `POST /api/v1/riders/me/apply`: submit a rider application.
- `GET /api/v1/riders/me`: retrieve the authenticated rider profile and application status.
- `POST /api/v1/riders/me/vehicles`: add a vehicle.
- `GET /api/v1/riders/me/vehicles`: list active vehicles.
- `POST /api/v1/riders/me/documents`: register a document already uploaded to controlled object storage.
- `GET /api/v1/riders/me/documents`: list submitted documents and their review status.

## Security and verification rules

- All routes require an active authenticated user session.
- Rider records, vehicles and documents are scoped to the authenticated owner.
- One rider application is permitted per user, enforced by a unique database index.
- New applications and documents begin in PENDING status.
- Rider self-service cannot approve, reject or suspend a rider or document.
- Document records store a private object-storage key, not a public file URL. A trusted upload-signing flow and file inspection are required before production use.
- Vehicle and document changes are blocked for rejected or suspended rider accounts.
- Approval and document review belong to the protected administration workflow.
- No production migration or deployment has been performed.

## Migration

Alembic revision `0006_rider_onboarding` follows `0005_merchants_and_branches`.
