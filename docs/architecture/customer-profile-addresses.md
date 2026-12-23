# Customer profiles and saved addresses

This change adds the first customer-domain API module.

## Authenticated endpoints

- `GET /api/v1/customers/me`: retrieve the signed-in customer's profile. A blank profile row is created when needed.
- `PATCH /api/v1/customers/me`: update first name, last name, or profile photo URL.
- `GET /api/v1/customers/me/addresses`: list active saved addresses, with the default address first.
- `POST /api/v1/customers/me/addresses`: create a saved address.
- `PATCH /api/v1/customers/me/addresses/{address_id}`: update an address owned by the signed-in customer.
- `DELETE /api/v1/customers/me/addresses/{address_id}`: deactivate an address. If it was the default, the most recently created active address becomes the default.

All routes require a valid active user session. Address reads and writes are scoped to the authenticated user. A customer cannot access another customer's address by changing the address identifier.

## Address rules

- Ghana mobile numbers are normalized to E.164.
- Country codes are stored in uppercase and default to `GH`.
- Latitude and longitude must be supplied together and must be within valid geographic ranges.
- Only one active default address is allowed per customer. A partial unique database index enforces this.
- The first active address becomes the default automatically.
- Deletion is a soft deactivation so historical order references can remain meaningful.
- Address coordinates are optional. A future maps integration can populate them after place selection or geocoding.

## Migration

Alembic revision `0004_customer_profiles_addresses` follows `0003_notification_outbox`. It creates `customer_profiles` and `addresses`.

No migration has been run against a production database. No deployment has been performed.
