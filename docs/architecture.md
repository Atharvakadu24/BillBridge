# BillBridge Architecture

This document defines the agreed high-level architecture, component responsibilities, and core engineering invariants for BillBridge.

## Implementation Status

| Component | Status | Notes |
| --- | --- | --- |
| Local PostgreSQL container (`docker-compose.yml`) | **Configured** | Development database service with named volume and health check |
| Frontend (Next.js + TypeScript) | **Planned** | Not yet initialized |
| Backend API (FastAPI modular monolith) | **Minimal Foundation** | FastAPI app with `GET /health` and test suite in `backend/`; domain modules, DB, and auth planned |
| Background Worker (Python) | **Planned** | Not yet initialized |
| Database schema & migrations | **Planned** | Not yet created |
| Storage & AI extraction abstractions | **Planned** | Not yet implemented |

---

## High-Level Topology

BillBridge is designed as a **modular monolith** backed by a single **PostgreSQL** instance and a **separate Python worker** process:

```text
[Next.js Frontend] ──HTTP/JSON──▶ [FastAPI Modular Monolith] ──▶ [PostgreSQL (Data + Job Queue)]
                                           │                              ▲
                                           ▼                              │
                                   [File Storage] ◀─────── [Python Worker (SKIP LOCKED)]
                                                                   │
                                                                   ▼
                                                          [AI Provider Abstraction]
```

No microservices, Redis, message brokers, or Kubernetes are part of the architecture.

---

## Component Responsibilities

### 1. Frontend (Next.js + TypeScript) — *Planned*
- Provides the user interface for invoice upload, extraction review, GST validation feedback, and accounting workflow actions.
- Communicates exclusively with the FastAPI backend over typed HTTP/JSON APIs.
- Never performs authoritative financial or GST validation on its own; displays validation states and discrepancies returned by the backend.

### 2. Backend API (FastAPI Modular Monolith) — *Minimal Foundation*
- **Implemented:** Minimal FastAPI application (`backend/app/main.py`) exposing `GET /health` for liveness checks.
- **Planned:**
  - Authentication, authorization, and tenant context enforcement.
  - Domain logic organized into internal modules (e.g., documents, invoices, GST validation, accounting workflows) within a single deployable service.
  - Invoice upload intake, persisting original files via the storage abstraction, recording metadata, and enqueueing background processing jobs transactionally in PostgreSQL.
  - Read/review/approval endpoints and deterministic validation before state transitions.

### 3. Background Worker (Python) — *Planned*
- Runs as a separate Python process alongside the API, sharing domain/validation/storage packages without exposing HTTP endpoints.
- Polls the PostgreSQL job queue using `SELECT ... FOR UPDATE SKIP LOCKED` to claim jobs safely across concurrent worker instances.
- Executes asynchronous tasks: invoking the AI extraction pipeline, running deterministic post-extraction validation, and updating invoice/job state atomically.

### 4. Database & Queue (PostgreSQL) — *Configured for local dev; schema planned*
- Serves as the single source of truth for relational business data, audit trails, and background jobs.
- **PostgreSQL-backed queue principles:**
  - Jobs are inserted in the same database transaction as the domain record (avoiding dual-write inconsistencies).
  - Workers claim jobs with `SELECT ... FOR UPDATE SKIP LOCKED` so multiple workers never process the same job simultaneously.
  - Job records track status, attempt count, `run_at` scheduling for backoff/retries, and error context.

### 5. File Storage Abstraction — *Planned*
- Decouples document persistence from the underlying storage backend.
- Starts with a local filesystem implementation for development and single-node deployments, with a clean interface allowing future object-storage backends without changing domain logic.

### 6. AI Extraction Pipeline — *Planned*
- Encapsulates external LLM/OCR/document-AI calls behind a provider abstraction so models/vendors can be swapped or compared.
- **Proposal vs. Validation boundary:** The AI provider only *proposes* structured invoice fields (vendor details, GSTIN, invoice number, dates, line items, tax rates, totals) along with confidence/provenance metadata. It never directly approves an invoice or mutates ledger state.

---

## Core Architectural Invariants

1. **Tenant Isolation**
   - Every tenant-owned table and query must be scoped by `tenant_id` (or equivalent workspace identifier).
   - Storage paths/keys and background job payloads must preserve tenant context so cross-tenant data access is prevented at both the API and worker layers.

2. **Integer-Paise Money Representation**
   - All monetary values (taxable value, CGST, SGST, IGST, cess, line totals, grand total) must be stored and computed as **64-bit integers in paise** (`1 INR = 100 paise`).
   - Floating-point types (`float`, `REAL`, `DOUBLE PRECISION`) are prohibited for monetary calculations.

3. **Deterministic Validation**
   - After AI extraction proposes values, deterministic Python rules validate:
     - GSTIN format and check-digit integrity.
     - Tax-type consistency (intra-state CGST + SGST vs. inter-state IGST).
     - Line-item arithmetic (`quantity * unit_price` vs. taxable amount, tax rate calculations, and grand total reconciliation within defined rounding rules).
     - Required accounting and compliance fields.
   - Discrepancies are surfaced explicitly for human review rather than silently coerced.
