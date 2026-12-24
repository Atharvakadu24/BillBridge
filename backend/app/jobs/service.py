from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import session_scope
from app.db.tenant import set_tenant_context
from app.models.document import ExtractionJob


class StaleJobLeaseError(Exception):
    """Raised when a job transition fails because status or worker ownership changed."""


@dataclass(frozen=True)
class ClaimedJob:
    """Snapshot of a claimed extraction job returned outside the claim transaction."""

    id: uuid.UUID
    org_id: uuid.UUID
    document_id: uuid.UUID
    status: str
    stage: str
    attempts: int
    max_attempts: int
    run_after: datetime
    locked_at: datetime
    locked_by: str
    started_at: datetime


@dataclass(frozen=True)
class RecoveredJob:
    """Summary of an expired running job recovered by a lease sweep."""

    id: uuid.UUID
    org_id: uuid.UUID
    new_status: str


def calculate_backoff_seconds(
    attempts: int,
    *,
    base_seconds: float = 5.0,
    max_seconds: float = 300.0,
) -> float:
    """Compute bounded exponential backoff in seconds for a failed attempt."""
    if base_seconds <= 0:
        raise ValueError("base_seconds must be positive.")
    if max_seconds < base_seconds:
        raise ValueError("max_seconds must be >= base_seconds.")
    if attempts <= 1:
        return min(max_seconds, base_seconds)
    delay = base_seconds * (2 ** (attempts - 1))
    return min(max_seconds, delay)


def sanitize_job_error(exc: Exception) -> str:
    """Return a short, sanitized error label without raw traces or sensitive data."""
    label = type(exc).__name__
    msg = " ".join(str(exc).splitlines()).strip()
    if not msg:
        return label
    combined = f"{label}: {msg}"
    return combined[:256]


def claim_next_job(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
) -> ClaimedJob | None:
    """Atomically claim the next eligible queued job using SKIP LOCKED."""
    if not worker_id.strip():
        raise ValueError("worker_id must not be empty.")

    with session_scope(session_factory) as session:
        row = session.execute(
            text("SELECT * FROM public.claim_next_extraction_job(:worker_id)"),
            {"worker_id": worker_id},
        ).one_or_none()
        if row is None:
            return None
        return ClaimedJob(
            id=row.id,
            org_id=row.org_id,
            document_id=row.document_id,
            status=row.status,
            stage=row.stage,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            run_after=row.run_after,
            locked_at=row.locked_at,
            locked_by=row.locked_by,
            started_at=row.started_at,
        )


def complete_job(
    session_factory: sessionmaker[Session],
    *,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    worker_id: str,
    model_used: str | None = None,
    stage: str = "completed",
) -> None:
    """Mark a claimed running job as succeeded if still owned by `worker_id`."""
    now = datetime.now(UTC)
    with session_scope(session_factory) as session:
        set_tenant_context(session, org_id)
        result = session.execute(
            update(ExtractionJob)
            .where(
                ExtractionJob.id == job_id,
                ExtractionJob.org_id == org_id,
                ExtractionJob.status == "running",
                ExtractionJob.locked_by == worker_id,
            )
            .values(
                status="succeeded",
                stage=stage,
                locked_at=None,
                locked_by=None,
                finished_at=now,
                model_used=model_used,
                last_error=None,
            )
        )
        if result.rowcount != 1:
            raise StaleJobLeaseError("Job is no longer running under this worker's lease.")


def advance_job_stage(
    session_factory: sessionmaker[Session],
    *,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    worker_id: str,
    next_stage: str,
) -> None:
    """Advance a claimed running job to the next queued stage if still owned."""
    now = datetime.now(UTC)
    with session_scope(session_factory) as session:
        set_tenant_context(session, org_id)
        result = session.execute(
            update(ExtractionJob)
            .where(
                ExtractionJob.id == job_id,
                ExtractionJob.org_id == org_id,
                ExtractionJob.status == "running",
                ExtractionJob.locked_by == worker_id,
            )
            .values(
                status="queued",
                stage=next_stage,
                attempts=0,
                run_after=now,
                locked_at=None,
                locked_by=None,
                last_error=None,
            )
        )
        if result.rowcount != 1:
            raise StaleJobLeaseError("Job is no longer running under this worker's lease.")


def fail_job(
    session_factory: sessionmaker[Session],
    *,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    worker_id: str,
    error_message: str,
    transient: bool = True,
    base_backoff_seconds: float = 5.0,
    max_backoff_seconds: float = 300.0,
) -> str:
    """Transition a claimed job to queued (with backoff) or dead when exhausted."""
    now = datetime.now(UTC)
    safe_error = " ".join(error_message.splitlines()).strip()[:256] or "JobError"

    with session_scope(session_factory) as session:
        set_tenant_context(session, org_id)
        job = session.execute(
            select(ExtractionJob).where(
                ExtractionJob.id == job_id,
                ExtractionJob.org_id == org_id,
            )
        ).scalar_one_or_none()
        if job is None or job.status != "running" or job.locked_by != worker_id:
            raise StaleJobLeaseError("Job is no longer running under this worker's lease.")

        if transient and job.attempts < job.max_attempts:
            delay = calculate_backoff_seconds(
                job.attempts,
                base_seconds=base_backoff_seconds,
                max_seconds=max_backoff_seconds,
            )
            new_status = "queued"
            new_stage = job.stage
            new_run_after = now + timedelta(seconds=delay)
            new_finished_at = None
        else:
            new_status = "dead"
            new_stage = "dead"
            new_run_after = job.run_after
            new_finished_at = now

        result = session.execute(
            update(ExtractionJob)
            .where(
                ExtractionJob.id == job_id,
                ExtractionJob.org_id == org_id,
                ExtractionJob.status == "running",
                ExtractionJob.locked_by == worker_id,
            )
            .values(
                status=new_status,
                stage=new_stage,
                run_after=new_run_after,
                locked_at=None,
                locked_by=None,
                finished_at=new_finished_at,
                last_error=safe_error,
            )
        )
        if result.rowcount != 1:
            raise StaleJobLeaseError("Job lease changed concurrently.")
        return new_status


def recover_expired_jobs(
    session_factory: sessionmaker[Session],
    *,
    lease_timeout_seconds: int,
) -> list[RecoveredJob]:
    """Recover running jobs whose lease expired, requeueing or marking dead."""
    if lease_timeout_seconds <= 0:
        raise ValueError("lease_timeout_seconds must be positive.")

    with session_scope(session_factory) as session:
        rows = session.execute(
            text(
                "SELECT id, org_id, new_status "
                "FROM public.recover_expired_extraction_jobs(:timeout_secs)"
            ),
            {"timeout_secs": lease_timeout_seconds},
        ).all()
        return [
            RecoveredJob(id=row.id, org_id=row.org_id, new_status=row.new_status) for row in rows
        ]
