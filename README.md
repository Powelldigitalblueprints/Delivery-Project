# Project Delivery

A delivery and marketplace platform for Accra, Ghana.

## Product decisions

- Launch city: Accra, Ghana.
- Two order types: independent courier requests and merchant marketplace orders.
- Courier orders and marketplace orders remain distinct domain records.
- Both create a shared delivery task for dispatch and tracking.
- One merchant per cart and checkout.
- One active delivery per rider.
- Cash on delivery is supported for eligible courier and marketplace orders.
- Initial backend architecture: modular monolith using FastAPI, PostgreSQL with PostGIS, Redis workers, and WebSockets.

## Repository status

This repository is being established. The initial backend commit provides a runnable service skeleton, configuration, health endpoint, database foundation, migration setup, and tests. It is not yet the complete production domain implementation.

## Backend quick start

Use Python 3.12 or a compatible newer 3.x release.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload
```

The API is available at `http://127.0.0.1:8000`. OpenAPI documentation is available at `/docs`.

## Database

PostgreSQL with PostGIS is the intended primary datastore. Set `DATABASE_URL` in `.env`, then run:

```bash
alembic upgrade head
```

The initial migration creates the application baseline only. Domain tables will be introduced in reviewed, incremental migrations.

## Tests

```bash
pytest
```

## Safety and financial invariants

- Payment callbacks must be signature-verified and idempotent.
- Financial postings are append-only and use balanced double-entry ledger transactions.
- Wallet balances are derived from ledger postings, not overwritten.
- Dispatch must enforce one accepted rider per delivery and one active delivery per rider transactionally.
- Cart items must belong to the cart's merchant branch.
- COD collection and rider remittance are separately reconciled.
- Secrets and production credentials must never be committed.

## Architecture notes

See [docs/architecture/backend-foundation.md](docs/architecture/backend-foundation.md) for module boundaries and the next implementation milestones.
