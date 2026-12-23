# BillBridge

BillBridge is a production-oriented, AI-powered invoice processing, GST validation, and accounting workflow platform.

## Problem Statement

Accounts payable and bookkeeping teams spend significant manual effort extracting line items from supplier invoices, verifying Indian GST compliance (GSTIN validity, tax rates, CGST/SGST vs. IGST splits, and arithmetic totals), and preparing structured entries for accounting workflows. BillBridge automates document intake and data extraction while enforcing strict, deterministic validation before any invoice is accepted into downstream accounting workflows.

## Core Product Principles

- **AI proposes, deterministic logic validates:** LLM/OCR extraction produces candidate structured fields, while application code deterministically validates GSTIN structure, tax math, totals, and business rules.
- **Financial precision:** All monetary amounts are represented as integer paise (`1 INR = 100 paise`) to prevent floating-point rounding errors.
- **Strict tenant isolation:** Every workspace/tenant boundary is enforced at the data and application layers.
- **Operational simplicity:** Built as a modular monolith with PostgreSQL serving as both the primary relational store and the durable job queue—avoiding premature microservices, Redis, or Kubernetes.

## Planned Technology Stack

| Layer | Planned Technology |
| --- | --- |
| Frontend | Next.js with TypeScript |
| Backend API | FastAPI (Python modular monolith) |
| Background Worker | Separate Python worker process |
| Database & Job Queue | PostgreSQL (`SELECT ... FOR UPDATE SKIP LOCKED`) |
| File Storage | Local filesystem initially, behind a storage abstraction |
| AI Extraction | Provider-agnostic extraction abstraction |

## Current Development Status

**Phase 2.2 — Database and Tenancy Foundation:**
- Local PostgreSQL development configuration (`docker-compose.yml`, `.env.example`, and `docker/postgres/init-app-role.sh`) provisions separated migration (`billbridge`) and non-privileged runtime (`billbridge_app`) roles.
- FastAPI backend (`backend/`) includes `GET /health`, SQLAlchemy 2.x + psycopg 3 database infrastructure, Alembic migrations, initial identity/organization schema (`organizations`, `users`, `memberships`, `sessions`), and PostgreSQL Row-Level Security (RLS) tenant-context helpers.
- Authentication endpoints, frontend, background worker, and invoice processing features are not yet implemented.

## Backend Local Setup

### 1. Configure and Start PostgreSQL

Copy `.env.example` to `.env` in the repository root and start PostgreSQL:

```bash
cp .env.example .env
docker-compose up -d
```

### 2. Install Dependencies and Apply Migrations

From the `backend/` directory (requires Python 3.12+ and [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run python -m alembic upgrade head
```

### 3. Run the Application

```bash
uv run python -m uvicorn app.main:app --reload
```

### 4. Run Tests and Linter

Unit tests (no database required):

```bash
uv run python -m pytest -m unit
```

PostgreSQL integration tests (targets `TEST_POSTGRES_DB`, separate from `POSTGRES_DB`; requires PostgreSQL running):

```bash
uv run python -m pytest -m integration
```

Lint and format checks:

```bash
uv run ruff check .
uv run ruff format --check .
```

See [docs/architecture.md](docs/architecture.md) for architectural boundaries, component responsibilities, and design invariants.
