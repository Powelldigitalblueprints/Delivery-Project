# Merchant registration and branch management

## Authenticated endpoints

- `POST /api/v1/merchants`: create a merchant application and its first branch in one transaction.
- `GET /api/v1/merchants/me`: retrieve the authenticated owner's merchant profile.
- `PATCH /api/v1/merchants/me`: update permitted public and contact details.
- `GET /api/v1/merchants/me/branches`: list active branches belonging to the owner.
- `POST /api/v1/merchants/me/branches`: add a branch to the owner's merchant account.

## Application and access rules

- A merchant application is created in `PENDING` status.
- Merchant self-service endpoints do not approve, reject or suspend an application.
- Only the authenticated owner can retrieve or update the merchant record through these endpoints.
- A database transaction creates the merchant and first branch together.
- A user may create one merchant application through this initial API.
- Branch coordinates must be supplied together and must be within geographic bounds.
- Ghanaian contact numbers are normalized to E.164.
- Verification approval and document review will be implemented in the protected administration module.

## Migration

Alembic revision `0005_merchants_and_branches` follows `0004_customer_profiles_addresses`.

No production migration or deployment has been performed.
