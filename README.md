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

**Phase 2.1 — Minimal Backend Foundation:**
- Repository setup, documentation, and local PostgreSQL development configuration (`docker-compose.yml` and `.env.example`) are established.
- A minimal FastAPI backend (`backend/`) is initialized with a `GET /health` endpoint and health-check test.
- Database connections, authentication, frontend, worker, and invoice processing features are not yet implemented.

## Backend Local Setup

From the `backend/` directory (requires Python 3.12+ and [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run uvicorn app.main:app --reload
```

Run tests and linter:

```bash
uv run python -m pytest
uv run ruff check .
uv run ruff format --check .
```

See [docs/architecture.md](docs/architecture.md) for architectural boundaries, component responsibilities, and design invariants.
