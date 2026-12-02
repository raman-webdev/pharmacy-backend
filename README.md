# Mini Pharmacy Management Backend

A multi-branch pharmacy backend built with Django, Django REST Framework and
PostgreSQL. It covers authentication with three roles, branch-level data
isolation, a medicine/batch catalogue, audited per-branch inventory, and
billing with atomic FEFO stock deduction and idempotent sales.

## Contents

- [Overview](#overview)
- [Technologies](#technologies)
- [Data model](#data-model)
- [Design decisions](#design-decisions)
- [Roles and permissions](#roles-and-permissions)
- [Concurrency and database integrity](#concurrency-and-database-integrity)
- [Local setup](#local-setup)
- [Environment variables](#environment-variables)
- [Migrations](#migrations)
- [Running the app](#running-the-app)
- [Running the tests](#running-the-tests)
- [API documentation](#api-documentation)
- [API overview](#api-overview)
- [Example requests](#example-requests)
- [Error format](#error-format)
- [Project structure](#project-structure)
- [Known limitations and assumptions](#known-limitations-and-assumptions)

## Overview

The service models a small pharmacy chain:

- **Authentication and roles** — email/password login with JWT access and
  refresh tokens, and three roles: Super Admin, Branch Admin, Staff.
- **Branches** — multiple branches with users assigned to exactly one branch.
  Non-Super-Admin users only ever see their own branch's data.
- **Medicines and batches** — a global medicine catalogue, plus batches that
  carry a batch number and an expiry date.
- **Inventory** — stock is tracked per branch and per batch. Every change is
  written to an append-only movement ledger. Stock can never go negative.
- **Billing** — invoices contain one or more medicines, totals are computed on
  the server, stock is deducted automatically using FEFO (first-expiry,
  first-out), and retries are safe via an idempotency key.
- **Integrity** — sales run in a single database transaction with row locks, so
  concurrent sales cannot oversell and a failure rolls back the invoice, its
  items, stock and ledger rows together.

## Technologies

| Area | Choice |
| --- | --- |
| Language | Python 3.12 |
| Framework | Django 6.1 |
| API | Django REST Framework |
| Database | PostgreSQL |
| Auth | djangorestframework-simplejwt (30-minute access, 1-day refresh) |
| Docs | drf-spectacular (OpenAPI 3 / Swagger UI / ReDoc) |
| Filtering | django-filter |
| Config | django-environ |
| Driver | psycopg 3 |

## Data model

| Model | Purpose |
| --- | --- |
| `accounts.User` | Custom user, email login, `role`, optional `branch`. |
| `branches.Branch` | A pharmacy branch (`code` is unique and upper-cased). |
| `medicines.Category` | Medicine category (case-insensitive unique name). |
| `medicines.Medicine` | Global catalogue entry: name, category, price, active flag. |
| `medicines.Batch` | Batch number and expiry date for a medicine. |
| `inventory.BranchStock` | Quantity of a batch in a branch. Unique per (branch, batch). |
| `inventory.StockMovement` | Append-only ledger of every stock change. |
| `sales.Invoice` | Invoice header (branch, creator, subtotal, discount, total). |
| `sales.InvoiceItem` | Line item with price snapshot and allocated batch. |

A `Medicine` is the catalogue item; stock does not live on it. A `Batch` adds
batch number/expiry, and `BranchStock` holds the quantity per branch per batch.
The medicine API exposes aggregated `total_quantity`, `expired_quantity` and
`earliest_expiry` scoped to the caller's branch (or an explicit branch for a
Super Admin).

## Design decisions

- **Medicine vs batch vs stock.** Price and identity live on `Medicine`,
  expiry and batch number live on `Batch`, and quantities live on
  `BranchStock`. This allows one medicine to have several batches with
  different expiry dates in several branches.
- **One branch per user.** Super Admins have no branch; Branch Admins and Staff
  must have one. This is enforced by a database check constraint
  (`user_branch_matches_role`) as well as serializer validation.
- **Soft deletes.** Users, branches and medicines are deactivated with
  `is_active = false` rather than deleted, so historical invoices remain valid.
  `PROTECT` foreign keys stop hard deletes; the API returns `409 Conflict`.
- **Branch isolation returns 404, not 403.** Other branches' rows are removed
  from the queryset, so their existence is not revealed.
- **One code path for stock changes.** Stock-in, adjustments and sales all go
  through `apps/inventory/services.py:change_stock`, which locks the stock row
  and writes the ledger entry in the same transaction.
- **Immutable records.** Invoices and the stock-movement ledger cannot be
  edited or deleted through the API or the Django admin.
- **Price snapshots.** `InvoiceItem` stores the unit price at the time of sale,
  so later catalogue price changes do not rewrite history.
- **Server-side money.** Clients only send medicine ids and quantities. Prices,
  subtotal, discount and total are computed by the server.
- **Idempotent sales.** Every sale requires an `Idempotency-Key` header. A
  retry with the same key returns the original invoice (`200`) and never
  deducts stock twice.
- **FEFO.** Sales allocate from the earliest-expiring non-expired batch first.

## Roles and permissions

| Resource | Super Admin | Branch Admin | Staff |
| --- | --- | --- | --- |
| Users | Full | List own branch; create/edit/deactivate Staff in own branch | None |
| Branches | Full | Read own branch and its users | Read own branch |
| Categories, medicines | Full | Read | Read |
| Batches | Full | Read, create | Read |
| Stock and movements | Read all; stock-in/adjust any branch | Read own branch; stock-in/adjust own branch | Read own branch |
| Invoices | Create/read all (branch required) | Create/read own branch | Create/read own branch |

Super Admins can narrow branch-scoped list endpoints with `?branch=<id>`.
For non-Super-Admins that query parameter is ignored, so it cannot be used to
escape the branch scope.

## Concurrency and database integrity

A sale is created in one `transaction.atomic()` block:

1. The invoice row is inserted first, claiming the unique
   `(created_by, idempotency_key)` pair. A duplicate request hits this key and
   returns the original invoice instead of selling again.
2. All stock rows the sale might touch are locked in one
   `SELECT ... FOR UPDATE` query, ordered by `(expiry_date, id)`. Every sale
   takes locks in the same global order, which prevents deadlocks.
3. Stock is allocated FEFO across non-expired batches.
4. The server computes `subtotal`, `discount` and `total`.
5. Stock is deducted via `change_stock`, which writes `SALE` ledger rows that
   reference the invoice number.
6. Any error rolls back the invoice, items, stock updates and ledger rows.

Database constraints are the final safety net:

- `BranchStock.quantity >= 0`.
- Movement `quantity_after = quantity_before + quantity_change`.
- Movement change is non-zero and its sign matches the movement type.
- Movement balances are never negative.
- Invoice `total = subtotal - discount`, `discount <= subtotal`.
- Invoice item `line_total = quantity * unit_price`, `quantity > 0`,
  `unit_price > 0`.
- Unique `(branch, batch)` stock row and unique
  `(created_by, idempotency_key)` invoice key.

The threaded tests in `apps/sales/tests.py` prove that parallel sales cannot
oversell and that two parallel requests with the same idempotency key deduct
stock only once. The Django development server may not overlap requests, so the
threaded tests are the real concurrency proof.

## Local setup

Prerequisites: Python 3.12+, PostgreSQL 15+ (developed against PostgreSQL 16).

### 1. Clone and create a virtual environment

```bash
git clone <repository-url>
cd pharmacy-backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Create the PostgreSQL database and user

On Ubuntu, `psql -U postgres` may fail with a peer-authentication error; use
`sudo -u postgres psql` instead.

```sql
CREATE DATABASE pharmacy_db;
CREATE USER pharmacy_user WITH PASSWORD 'pharmacy_pass';
ALTER DATABASE pharmacy_db OWNER TO pharmacy_user;
GRANT ALL PRIVILEGES ON DATABASE pharmacy_db TO pharmacy_user;
ALTER USER pharmacy_user CREATEDB;
\c pharmacy_db
GRANT ALL ON SCHEMA public TO pharmacy_user;
```

`ALTER USER ... CREATEDB` is required so Django can create the test database.
The `GRANT ALL ON SCHEMA public` line is required on PostgreSQL 15+.

### 3. Configure environment variables

```bash
cp .env.example .env
# edit .env if your database credentials differ
```

### 4. Migrate and create an admin user

```bash
python manage.py migrate
python manage.py createsuperuser
```

`createsuperuser` creates a Super Admin because the custom user model forces
`role = SUPER_ADMIN` and `branch = NULL` for superusers.

## Environment variables

Settings are read from `.env` via django-environ.

| Variable | Description | Example |
| --- | --- | --- |
| `DEBUG` | Django debug flag | `True` |
| `SECRET_KEY` | Django secret key | long random string |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts | `localhost,127.0.0.1` |
| `DB_NAME` | PostgreSQL database name | `pharmacy_db` |
| `DB_USER` | PostgreSQL user | `pharmacy_user` |
| `DB_PASSWORD` | PostgreSQL password | `pharmacy_pass` |
| `DB_HOST` | PostgreSQL host | `localhost` |
| `DB_PORT` | PostgreSQL port | `5432` |

`.env` is git-ignored. Only `.env.example` is committed; replace all example
values before deploying anywhere public.

## Migrations

```bash
python manage.py migrate            # apply migrations
python manage.py makemigrations     # create migrations after model changes
python manage.py makemigrations --check --dry-run   # verify none are missing
```

The custom user model must exist before the first `migrate`. If a database was
migrated with a different/earlier user model, drop and recreate it.

## Running the app

```bash
python manage.py runserver
```

- API base: `http://127.0.0.1:8000/api/`
- Django admin: `http://127.0.0.1:8000/admin/`

## Running the tests

```bash
python manage.py test
```

The test suite uses Django's test runner and a PostgreSQL test database, so the
database user needs `CREATEDB` (see the setup step above). It covers auth,
RBAC, branch isolation, medicine/batch validation, inventory and ledger
immutability, billing/FEFO/idempotency/rollback, database constraints, and
threaded concurrency.

Useful subsets:

```bash
python manage.py test apps.accounts
python manage.py test apps.sales.tests.ConcurrentSaleTests
python manage.py test -v 2
```

## API documentation

| URL | Description |
| --- | --- |
| `/api/docs/` | Swagger UI (has an **Authorize** button) |
| `/api/redoc/` | ReDoc |
| `/api/schema/` | Raw OpenAPI 3 schema |

To authenticate in Swagger UI: call `POST /api/auth/login/`, copy the `access`
token, click **Authorize**, and paste the token without the `Bearer` prefix.

Regenerate and validate the committed schema:

```bash
python manage.py spectacular --validate --file openapi-schema.yml
```

## API overview

All endpoints are prefixed with `/api/`. Unless stated otherwise, a JWT bearer
token is required.

| Method | Endpoint | Description |
| --- | --- | --- |
| POST | `/auth/login/` | Obtain access/refresh tokens |
| POST | `/auth/refresh/` | Refresh an access token |
| GET | `/auth/me/` | Current user |
| GET, POST | `/users/` | List/create users |
| GET, PUT, PATCH, DELETE | `/users/{id}/` | Retrieve/update/deactivate user |
| GET, POST | `/branches/` | List/create branches |
| GET, PUT, PATCH, DELETE | `/branches/{id}/` | Retrieve/update/deactivate branch |
| GET | `/branches/{id}/users/` | Users assigned to a branch |
| GET, POST | `/categories/` | List/create categories |
| GET, PUT, PATCH, DELETE | `/categories/{id}/` | Category detail |
| GET, POST | `/medicines/` | List/create medicines (with branch stock aggregates) |
| GET, PUT, PATCH, DELETE | `/medicines/{id}/` | Medicine detail; DELETE deactivates |
| GET, POST | `/batches/` | List/create batches |
| GET, PUT, PATCH, DELETE | `/batches/{id}/` | Batch detail |
| GET | `/inventory/stock/` | Current branch stock (read-only) |
| POST | `/inventory/stock/stock-in/` | Receive stock |
| POST | `/inventory/stock/adjust/` | Adjust stock (reason required) |
| GET | `/inventory/movements/` | Stock movement ledger (read-only) |
| GET, POST | `/invoices/` | List/create invoices |
| GET | `/invoices/{id}/` | Invoice detail |

Common list query parameters:

| Endpoint | Filters |
| --- | --- |
| `/users/` | `role`, `is_active`, `search`, `branch` (Super Admin) |
| `/branches/` | `is_active`, `search` |
| `/medicines/` | `category`, `is_active`, `min_price`, `max_price`, `search`, `ordering`, `branch` (Super Admin) |
| `/batches/` | `medicine`, `expired`, `expiring_within` (days), `search`, `ordering` |
| `/inventory/stock/` | `medicine`, `batch`, `max_quantity`, `in_stock`, `expired`, `expiring_within`, `search`, `branch` (Super Admin) |
| `/inventory/movements/` | `movement_type`, `medicine`, `batch`, `date_from`, `date_to`, `search`, `branch` (Super Admin) |
| `/invoices/` | `date_from`, `date_to`, `min_total`, `max_total`, `created_by`, `search`, `branch` (Super Admin) |

List responses are paginated with `page` and `page_size` (default 20, maximum
100).

## Example requests

### Log in

```bash
curl -X POST http://127.0.0.1:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@example.com","password":"<your-password>"}'
```

### Receive stock (Branch Admin or Super Admin)

```bash
curl -X POST http://127.0.0.1:8000/api/inventory/stock/stock-in/ \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -d '{"batch": 1, "quantity": 50, "reason": "Delivery"}'
```

A Super Admin must add `"branch": <branch-id>` to the payload.

### Create a sale

```bash
curl -X POST http://127.0.0.1:8000/api/invoices/ \
  -H "Authorization: Bearer <access-token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: sale-2024-0001" \
  -d '{
    "items": [
      {"medicine": 1, "quantity": 2},
      {"medicine": 2, "quantity": 1}
    ],
    "discount": "1.50",
    "customer_name": "Jane Doe"
  }'
```

Retrying with the same `Idempotency-Key` returns the original invoice with
`200 OK`; the first request returns `201 Created`.

## Error format

All API errors use the same JSON shape:

```json
{
  "status_code": 400,
  "code": "validation_error",
  "detail": "Invalid input.",
  "errors": {
    "price": ["Ensure this value is greater than or equal to 0.01."]
  }
}
```

`errors` is present only for field-level validation errors. Common codes
include `validation_error`, `not_authenticated`, `permission_denied`,
`not_found`, `conflict`, `branch_inactive` and `method_not_allowed`.

Notable status codes:

- `400` — invalid input or business rule violation.
- `401` — missing/invalid token, or a user whose branch was deactivated.
- `403` — authenticated but not allowed for this role/branch.
- `404` — not found, or outside the caller's branch.
- `409` — stock conflicts, insufficient stock, or deleting a protected record.

## Project structure

```text
config/                 Django settings and root URLs
apps/common/            Shared pagination, error handler, schema helpers, test fixtures
apps/accounts/          Custom user, JWT auth, RBAC, user endpoints
apps/branches/          Branch model and endpoints
apps/medicines/         Categories, medicines, batches and stock aggregates
apps/inventory/         Branch stock, append-only ledger, stock services
apps/sales/             Invoices, FEFO allocation, idempotency, atomic sales
openapi-schema.yml      Generated OpenAPI schema
```

## Known limitations and assumptions

- Voids, refunds and invoice corrections are out of scope; invoices are
  immutable.
- A user belongs to exactly one branch. Super Admins have no branch and must
  pass `branch` explicitly when receiving stock or creating a sale.
- All branches share one price per medicine (no per-branch price lists).
- Any authenticated role, including Staff, can create a sale.
- Discount is a fixed amount, not a percentage.
- No tax handling.
- The Django development server may not overlap requests; concurrency is proven
  in the threaded test suite.
- No rate limiting and no CORS configuration, because there is no bundled
  frontend. A React frontend was optional and is not included.
- Local development only: never reuse the example credentials or secrets in a
  public deployment.
