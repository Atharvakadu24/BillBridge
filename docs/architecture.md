# BillBridge Architecture

This document defines the agreed high-level architecture, component responsibilities, and core engineering invariants for BillBridge.

## Implementation Status

| Component | Status | Notes |
| --- | --- | --- |
| Local PostgreSQL container (`docker-compose.yml`) | **Configured** | Development database service with named volume, health check, and runtime role init |
| Frontend (Next.js + TypeScript) | **Planned** | Not yet initialized |
| Backend API (FastAPI modular monolith) | **Auth, Tenancy, Clients, Upload, Review & Approval Implemented** | Auth/CSRF, org listing, client CRUD, document upload intake, and invoice review/correction/approval/rejection APIs |
| Background Worker (Python) | **Phase 4.2–4.6.1 Implemented** | `SKIP LOCKED` queue, lease recovery, multi-stage preprocessing/OCR, extraction, grounding, validation, confidence/routing, and canonical invoice persistence |
| Database schema & migrations (Alembic) | **Migrations 0001–0018 Implemented** | Identity, tenancy, clients, documents, jobs, outbox, pipeline results, canonical `invoices` / `invoice_lines`, `invoice_corrections`, and `invoice_decisions` + forced RLS |
| Storage & AI extraction abstractions | **Foundation Implemented** | `LocalStorageBackend` (`StorageBackend`), `ExtractionProvider` + `OllamaExtractionProvider`; cloud object storage and GST/invoice validation planned |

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

### 2. Backend API (FastAPI Modular Monolith) — *Auth & Tenancy Foundation*
- **Implemented:**
  - `GET /health` liveness check (`backend/app/main.py`).
  - Cookie-based database-backed authentication (`POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`) with Argon2id password hashing and double-submit CSRF protection.
  - Organization listing (`GET /api/v1/organizations`) via least-privilege `SECURITY DEFINER` function `public.list_user_organizations(uuid)` (owned by `billbridge_membership_lookup`, without establishing `app.org_id`).
  - Organization selection and switching: clients pass `X-Org-Id: <uuid>` on tenant-scoped requests (no active organization is stored in the session). `get_tenant_session` verifies persisted membership via `public.resolve_user_org_role(uuid, uuid)` before calling `set_tenant_context(session, org_id)`.
  - Core client management (`/api/v1/clients`): `GET /clients` (paginated, excludes archived by default unless `include_archived=true`), `GET /clients/{client_id}` (`viewer`+), and CSRF-protected `POST /clients`, `PATCH /clients/{client_id}`, `POST /clients/{client_id}/archive` (`accountant`+). Backed by `clients` with forced RLS and `SELECT, INSERT, UPDATE` only for `billbridge_app`.
  - Document upload & intake (`POST /api/v1/clients/{client_id}/documents`): `accountant`+ with CSRF; streams PDF/JPG/PNG (validated by magic-byte signature, default max `MAX_UPLOAD_SIZE_BYTES=10485760`) to `LocalStorageBackend` (`STORAGE_LOCAL_ROOT`, defaulting outside the repo) via temp file + atomic `os.replace`, computes SHA-256 while streaming, enforces `Idempotency-Key` retries/conflicts and active-document (`deleted_at IS NULL`) duplicate detection, and atomically creates `documents`, `extraction_jobs` (`queued`), and `outbox_events` (`job.queued`) with `after_rollback` storage cleanup.
  - Invoice review, correction & decisions (`/api/v1/invoices`): `GET /invoices` (paginated, filterable by `client_id` and `status`), `GET /invoices/{invoice_id}` (`viewer`+) returning canonical header/totals, ordered `invoice_lines`, pipeline-result IDs, `correction_history`, and `decision_history`; CSRF-protected `PATCH /invoices/{invoice_id}` (`accountant`+) enforcing `expected_version` optimistic locking, append-only `invoice_corrections`, and manual-aware revalidation; and CSRF-protected `POST /invoices/{invoice_id}/approve` and `POST /invoices/{invoice_id}/reject` (`accountant`+) enforcing optimistic locking, deterministic approval eligibility (including current-version revalidation after manual edits and zero blocking validation errors), and append-only `invoice_decisions` (`SELECT, INSERT` only for `billbridge_app`).
- **Planned:**
  - Domain logic organized into internal modules (documents, invoices, GST validation, accounting workflows).
  - Invoice upload intake, persisting original files via the storage abstraction, recording metadata, and enqueueing background processing jobs transactionally in PostgreSQL.
  - Read/review/approval endpoints and deterministic validation before state transitions.

### 3. Background Worker (Python) — *Phase 4.2 Foundation*
- **Implemented (`backend/app/jobs/`, `backend/app/worker/`):**
  - Run locally via `uv run python -m app.worker` (configured by `WORKER_ID`, `WORKER_POLL_INTERVAL_SECONDS`, `WORKER_LEASE_TIMEOUT_SECONDS`, `WORKER_RECOVERY_INTERVAL_SECONDS`, `WORKER_BASE_BACKOFF_SECONDS`, `WORKER_MAX_BACKOFF_SECONDS`).
  - Claims eligible `queued` jobs (`run_after <= now()`) atomically via `SECURITY DEFINER` function `public.claim_next_extraction_job(text)` using `SELECT ... FOR UPDATE SKIP LOCKED` (owned by least-privilege `billbridge_job_queue` role).
  - Executes `JobHandler` strictly **outside** any open database transaction or checked-out connection, then opens a short `session_scope()` transaction with `set_tenant_context(session, job.org_id)` for `complete_job` / `fail_job`.
  - Enforces bounded exponential backoff retries (`attempts < max_attempts` → `queued`, exhausted/permanent → `dead`) and stale-lease protection (`WHERE status = 'running' AND locked_by = :worker_id`).
  - Recovers expired `running` leases via `public.recover_expired_extraction_jobs(integer)` using `FOR UPDATE SKIP LOCKED`.
  - Handles `SIGINT`/`SIGTERM` cleanly and disposes the SQLAlchemy engine on shutdown.
  - **Preprocessing & OCR (`backend/app/preprocessing/`):** `PreprocessingHandler` reads uploaded PDFs/JPGs/PNGs via `StorageBackend`, extracts digital PDF text layers with `pdfplumber` (MIT) and falls back per-page to `pypdfium2` (Apache-2.0/BSD) + `Pillow` (HPND) + local `tesseract` CLI (Apache-2.0, `TESSERACT_CMD`, `TESSERACT_LANG=eng`) when text layers are unusable or for images. Outputs versioned `PreprocessedDocument` JSON (`normalized_top_left_0_1` origin top-left `[0,1]`) as storage artifacts referenced by `document_preprocessing_results` (forced RLS, `SELECT, INSERT, UPDATE` only for `billbridge_app`). Resource limits are enforced via `PREPROCESS_MAX_PDF_PAGES` (`25`), `PREPROCESS_MAX_IMAGE_PIXELS` (`25000000`), `PREPROCESS_MAX_IMAGE_DIMENSION` (`10000`), `PREPROCESS_PDF_RENDER_DPI` (`200`), and OCR timeouts (`15s`/page, `90s`/document).
  - **Structured Invoice Extraction (`backend/app/extraction/`):** `DocumentWorker` advances completed preprocessing jobs to `stage = 'extraction'` via `advance_job_stage()`. `ExtractionHandler` consumes `DocumentPreprocessingResult`, invokes a replaceable `ExtractionProvider` (`OllamaExtractionProvider` configured by `EXTRACTION_PROVIDER`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT_SECONDS`), validates strict `ExtractedInvoiceProposal` (`Decimal` amounts, ISO dates, `extra="forbid"`), and persists raw and structured artifacts separately via `StorageBackend` + `document_extraction_results` (forced RLS, `SELECT, INSERT, UPDATE` only for `billbridge_app`).
  - **Extraction Grounding & Evidence (`backend/app/grounding/`):** `DocumentWorker` advances extraction jobs to `stage = 'grounding'` when `GroundingHandler` is registered. `GroundingHandler` deterministically matches `ExtractedInvoiceProposal` fields against `PreprocessedDocument` OCR words (`grounded`, `ambiguous`, `ungrounded`, `missing`) without mutating proposed values or fabricating boxes, and persists field-level bounding boxes and confidence evidence via `StorageBackend` + `document_grounding_results` (forced RLS, `SELECT, INSERT, UPDATE` only for `billbridge_app`).
  - **Deterministic Validation (`backend/app/validation/`):** `DocumentWorker` advances grounding jobs to `stage = 'validation'` when `ValidationHandler` is registered. `ValidationHandler` evaluates required fields, GSTIN structure/Mod-36 checksums, invoice date bounds, `Decimal` line-item/invoice arithmetic (`±0.01` `ROUND_HALF_UP`), and IGST vs CGST/SGST consistency while linking `EvidenceReference`s from grounding without mutating proposals or approving invoices; persists results via `StorageBackend` + `document_validation_results` (forced RLS, `SELECT, INSERT, UPDATE` only for `billbridge_app`).
  - **Confidence Scoring & Review Routing (`backend/app/confidence/`):** `DocumentWorker` advances validation jobs to `stage = 'confidence'` when `ConfidenceHandler` is registered. `score_invoice_fields` computes deterministic heuristic field scores (`0.0000`–`1.0000` `Decimal`) from grounding status, match method, available OCR confidence, validation findings, and optional multi-attempt agreement (never LLM self-reported confidence; unavailable signals are never treated as positive). `route_invoice` applies conservative hard safety gates (`auto_approval_eligible`, `manual_review_required`, `incomplete_or_high_risk`) where any validation error, warning, or missing/ungrounded/ambiguous required field blocks `auto_approval_eligible`, and `approved` is always `False`; persists results via `StorageBackend` + `document_confidence_results` (forced RLS, `SELECT, INSERT, UPDATE` only for `billbridge_app`).
  - **Canonical Invoice Persistence (`backend/app/invoices/`):** `DocumentWorker` advances confidence jobs to `stage = 'invoice'` when `InvoiceMaterializationHandler` is registered. `InvoiceMaterializationHandler` persists canonical `invoices` (integer-paise totals, `version` for optimistic locking, composite org/client/document FKs, and links to extraction/grounding/validation/confidence results) and ordered `invoice_lines` without mutating the original extraction proposal or approving invoices; protected by forced RLS (`SELECT, INSERT, UPDATE` on `invoices`; `SELECT, INSERT, UPDATE, DELETE` on `invoice_lines` for `billbridge_app`).
- **Limitation / Planned:** Local `tesseract` (for OCR) and an `ollama` model (for live LLM extraction) must be available on the host; GST validation, invoice approval, and `invoices` creation are not implemented yet.

### 4. Database, Migrations, Role Separation, and RLS — *Phase 2.2 Implemented (Identity/Tenancy)*
- **SQLAlchemy 2.x & psycopg 3 (`backend/app/db/`):**
  - Synchronous `Engine` and `sessionmaker` factories (`session.py`) with `pool_pre_ping=True`, `expire_on_commit=False`, and `session_scope` for guaranteed rollback/close on exceptions. No connections are opened at import time.
  - Typed ORM base (`base.py`) with deterministic `MetaData` naming conventions, UUID primary keys, and timezone-aware `created_at` timestamps.
  - Centralized `DatabaseSettings` (`backend/app/config.py`) builds URLs via `URL.create` without unsafe string concatenation, masks secrets in `repr`, and separates `runtime_url` from `migration_url`.
- **Alembic (`backend/alembic/`):**
  - Reads `migration_url` from `DatabaseSettings.from_env()` and imports `Base.metadata` for autogeneration.
  - Initial migration `0001_initial_identity_tenancy` enables `citext`, creates `organizations`, `users`, `memberships`, and `sessions`, enables/forces RLS, and grants least-privilege DML (`SELECT, INSERT, UPDATE, DELETE`) to the runtime role.
- **Schema Decisions (`backend/app/models/identity.py`):**
  - **Case-insensitive email uniqueness:** Enforced at the database level via PostgreSQL `CITEXT` (`users.email` unique constraint) plus a non-blank `CHECK` constraint.
  - **Membership roles (`CHECK` constraint vs. native `ENUM`):** `memberships.role` uses `VARCHAR(32)` with `CHECK (role IN ('owner', 'accountant', 'viewer'))` rather than a native PostgreSQL `ENUM`. `CHECK` constraints can be altered cleanly inside transactional Alembic migrations without `ALTER TYPE` restrictions.
  - **Sessions:** Stores only `token_hash` (unique, required) and `expires_at` (timezone-aware), never raw tokens.
- **Database Role Separation:**
  - **Migration/admin role (`POSTGRES_USER`, default `billbridge`):** Owns tables and runs Alembic migrations.
  - **Runtime application role (`APP_DB_USER`, default `billbridge_app`):** Provisioned as `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`, does not own tables, and receives only DML grants.
- **Tenant Context & RLS Coverage:**
  - `set_tenant_context(session, org_id)` (`backend/app/db/tenant.py`) requires a `uuid.UUID` and an active transaction, executing parameterized `SELECT set_config('app.org_id', :org_id, true)` (transaction-local, automatically reset on commit or rollback).
  - `organizations` and `memberships` have `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` with `USING` and `WITH CHECK` policies matching `NULLIF(current_setting('app.org_id', true), '')::uuid`. Missing/empty `app.org_id` fails closed (0 rows visible, inserts/updates/deletes rejected).
  - **Limitations:** `users` (global identity) and `sessions` (user-scoped) are not `org_id`-scoped and do not use `app.org_id` RLS. Authentication endpoints, request-level tenant middleware, and a controlled registration bootstrap (either pre-generating `org_id` and setting `app.org_id` in the registration transaction, or a tightly scoped `SECURITY DEFINER` function) are not yet implemented.
- **Queueing (Planned):** PostgreSQL-backed job queue (`SELECT ... FOR UPDATE SKIP LOCKED`) will be added in a subsequent milestone.

### 5. File Storage Abstraction — *Foundation Implemented*
- **Implemented (`backend/app/storage/`):** `StorageBackend` protocol and `LocalStorageBackend` with server-generated keys, streaming temp-file + atomic `os.replace`, SHA-256 verification, and `after_rollback` cleanup.
- **Planned:** Additional object-storage backends behind the existing `StorageBackend` interface.

### 6. AI Extraction Pipeline — *Foundation Implemented (Validation Planned)*
- **Implemented (`backend/app/extraction/`):** `ExtractionProvider` protocol, `OllamaExtractionProvider`, strict `Decimal`/`date` `ExtractedInvoiceProposal` schemas, and separate raw/structured artifact persistence in `document_extraction_results`.
- **Proposal vs. Validation boundary (Planned):** Deterministic GST validation, invoice approval, and `invoices` / `invoice_lines` domain persistence are not yet implemented; extracted proposals never approve an invoice or mutate ledger state.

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
