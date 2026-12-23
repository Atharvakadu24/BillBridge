"""Add SECURITY DEFINER job claim and expired-lease recovery functions.

Revision ID: 0009_job_queue_functions
Revises: 0008_documents_jobs_outbox
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from app.config import DatabaseSettings, validate_pg_identifier

revision: str = "0009_job_queue_functions"
down_revision: str | None = "0008_documents_jobs_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_QUEUE_ROLE = "billbridge_job_queue"


def _get_app_role_identifier() -> str:
    role_name = validate_pg_identifier(DatabaseSettings.from_env().app_user, "app_user")
    return f'"{role_name}"'


def upgrade() -> None:
    app_role = _get_app_role_identifier()

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{JOB_QUEUE_ROLE}') THEN
                CREATE ROLE {JOB_QUEUE_ROLE}
                    WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS;
            ELSE
                ALTER ROLE {JOB_QUEUE_ROLE}
                    WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS;
            END IF;
        END
        $$;
        """
    )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {JOB_QUEUE_ROLE}")
    op.execute(f"GRANT SELECT, UPDATE ON TABLE public.extraction_jobs TO {JOB_QUEUE_ROLE}")

    op.execute(
        """
        CREATE FUNCTION public.claim_next_extraction_job(p_worker_id text)
        RETURNS TABLE (
            id uuid,
            org_id uuid,
            document_id uuid,
            status text,
            stage text,
            attempts integer,
            max_attempts integer,
            run_after timestamptz,
            locked_at timestamptz,
            locked_by text,
            started_at timestamptz
        )
        LANGUAGE sql
        VOLATILE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            WITH next_job AS (
                SELECT ej.id
                FROM public.extraction_jobs ej
                WHERE ej.status = 'queued'
                  AND ej.run_after <= now()
                ORDER BY ej.created_at ASC, ej.id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE public.extraction_jobs j
            SET
                status = 'running',
                locked_at = now(),
                locked_by = p_worker_id,
                attempts = j.attempts + 1,
                started_at = COALESCE(j.started_at, now())
            FROM next_job
            WHERE j.id = next_job.id
            RETURNING
                j.id,
                j.org_id,
                j.document_id,
                j.status::text,
                j.stage::text,
                j.attempts,
                j.max_attempts,
                j.run_after,
                j.locked_at,
                j.locked_by::text,
                j.started_at;
        $$
        """
    )
    op.execute(f"ALTER FUNCTION public.claim_next_extraction_job(text) OWNER TO {JOB_QUEUE_ROLE}")
    op.execute("REVOKE ALL ON FUNCTION public.claim_next_extraction_job(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.claim_next_extraction_job(text) TO {app_role}")

    op.execute(
        """
        CREATE FUNCTION public.recover_expired_extraction_jobs(p_lease_timeout_seconds integer)
        RETURNS TABLE (
            id uuid,
            org_id uuid,
            new_status text
        )
        LANGUAGE sql
        VOLATILE
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            WITH expired AS (
                SELECT ej.id, ej.attempts, ej.max_attempts
                FROM public.extraction_jobs ej
                WHERE ej.status = 'running'
                  AND ej.locked_at IS NOT NULL
                  AND ej.locked_at <= now() - make_interval(secs => p_lease_timeout_seconds)
                ORDER BY ej.locked_at ASC, ej.id ASC
                FOR UPDATE SKIP LOCKED
            )
            UPDATE public.extraction_jobs j
            SET
                status = CASE
                    WHEN expired.attempts < expired.max_attempts THEN 'queued'
                    ELSE 'dead'
                END,
                stage = CASE
                    WHEN expired.attempts < expired.max_attempts THEN 'queued'
                    ELSE 'dead'
                END,
                run_after = CASE
                    WHEN expired.attempts < expired.max_attempts THEN now()
                    ELSE j.run_after
                END,
                locked_at = NULL,
                locked_by = NULL,
                finished_at = CASE
                    WHEN expired.attempts >= expired.max_attempts THEN now()
                    ELSE j.finished_at
                END,
                last_error = COALESCE(j.last_error, 'Worker lease expired before completion.')
            FROM expired
            WHERE j.id = expired.id
            RETURNING j.id, j.org_id, j.status::text AS new_status;
        $$
        """
    )
    op.execute(
        f"ALTER FUNCTION public.recover_expired_extraction_jobs(integer) OWNER TO {JOB_QUEUE_ROLE}"
    )
    op.execute("REVOKE ALL ON FUNCTION public.recover_expired_extraction_jobs(integer) FROM PUBLIC")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION public.recover_expired_extraction_jobs(integer) TO {app_role}"
    )


def downgrade() -> None:
    app_role = _get_app_role_identifier()

    op.execute(
        f"REVOKE ALL ON FUNCTION public.recover_expired_extraction_jobs(integer) FROM {app_role}"
    )
    op.execute("DROP FUNCTION IF EXISTS public.recover_expired_extraction_jobs(integer)")

    op.execute(f"REVOKE ALL ON FUNCTION public.claim_next_extraction_job(text) FROM {app_role}")
    op.execute("DROP FUNCTION IF EXISTS public.claim_next_extraction_job(text)")

    # Revoke only database-local grants; cluster-wide NOLOGIN role is retained safely.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{JOB_QUEUE_ROLE}') THEN
                REVOKE ALL PRIVILEGES ON TABLE public.extraction_jobs FROM {JOB_QUEUE_ROLE};
                REVOKE ALL ON SCHEMA public FROM {JOB_QUEUE_ROLE};
            END IF;
        END
        $$;
        """
    )
