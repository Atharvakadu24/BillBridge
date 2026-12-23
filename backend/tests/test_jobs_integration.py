from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings, WorkerSettings
from app.db.session import create_session_factory
from app.jobs.service import (
    ClaimedJob,
    StaleJobLeaseError,
    claim_next_job,
    complete_job,
    fail_job,
    recover_expired_jobs,
)
from app.worker.runner import DocumentWorker
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration


def _seed_job(
    migration_engine: Engine,
    *,
    status: str = "queued",
    attempts: int = 0,
    max_attempts: int = 3,
    run_after: datetime | None = None,
    locked_at: datetime | None = None,
    locked_by: str | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    effective_run_after = run_after or datetime.now(UTC) - timedelta(seconds=1)

    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            {"id": org_id, "name": f"Job Org {org_id.hex[:6]}"},
        )
        conn.execute(
            text("INSERT INTO users (id, email, password_hash) VALUES (:id, :email, :pw)"),
            {"id": user_id, "email": f"job.{user_id.hex[:6]}@example.com", "pw": "hash"},
        )
        conn.execute(
            text("INSERT INTO clients (id, org_id, name) VALUES (:id, :org_id, :name)"),
            {"id": client_id, "org_id": org_id, "name": "Job Client"},
        )
        conn.execute(
            text(
                "INSERT INTO documents "
                "(id, org_id, client_id, uploaded_by, storage_key, original_name, "
                "mime_type, size_bytes, sha256) "
                "VALUES (:id, :org_id, :client_id, :uploaded_by, :storage_key, :orig, "
                ":mime, :size, :sha)"
            ),
            {
                "id": doc_id,
                "org_id": org_id,
                "client_id": client_id,
                "uploaded_by": user_id,
                "storage_key": f"orgs/{org_id}/clients/{client_id}/{doc_id.hex}.pdf",
                "orig": "synthetic.pdf",
                "mime": "application/pdf",
                "size": 128,
                "sha": doc_id.hex * 2,
            },
        )
        conn.execute(
            text(
                "INSERT INTO extraction_jobs "
                "(id, org_id, document_id, status, stage, attempts, max_attempts, "
                "run_after, locked_at, locked_by) "
                "VALUES (:id, :org_id, :doc_id, :status, :stage, :attempts, :max_attempts, "
                ":run_after, :locked_at, :locked_by)"
            ),
            {
                "id": job_id,
                "org_id": org_id,
                "doc_id": doc_id,
                "status": status,
                "stage": status,
                "attempts": attempts,
                "max_attempts": max_attempts,
                "run_after": effective_run_after,
                "locked_at": locked_at,
                "locked_by": locked_by,
            },
        )
    return org_id, job_id


def test_claim_next_job_empty_future_run_after_and_concurrent_skip_locked(
    db_settings: DatabaseSettings,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    # 1. No eligible jobs
    assert claim_next_job(runtime_session_factory, worker_id="w-empty") is None

    # 2. Future run_after is respected
    _seed_job(migration_engine, run_after=datetime.now(UTC) + timedelta(hours=1))
    assert claim_next_job(runtime_session_factory, worker_id="w-future") is None

    # 3. Concurrent claimers on two eligible jobs never claim the same job
    _, job_1 = _seed_job(migration_engine)
    _, job_2 = _seed_job(migration_engine)

    # Use independent pool_size=2 engine so both threads execute concurrently against PostgreSQL
    concurrent_engine = create_engine(
        db_settings.test_runtime_url,
        pool_size=2,
        max_overflow=0,
        future=True,
    )
    concurrent_factory = create_session_factory(concurrent_engine)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(claim_next_job, concurrent_factory, worker_id="worker-1")
            f2 = pool.submit(claim_next_job, concurrent_factory, worker_id="worker-2")
            c1 = f1.result()
            c2 = f2.result()
    finally:
        concurrent_engine.dispose()

    assert c1 is not None and c2 is not None
    assert {c1.id, c2.id} == {job_1, job_2}
    assert c1.attempts == 1 and c2.attempts == 1
    assert c1.started_at is not None and c2.started_at is not None
    assert claim_next_job(runtime_session_factory, worker_id="worker-3") is None


def test_job_lifecycle_completion_retries_exhaustion_and_stale_worker_guard(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    org_id, job_id = _seed_job(migration_engine, max_attempts=2)

    # Attempt 1: claim and fail transiently -> queued with future run_after
    claimed_1 = claim_next_job(runtime_session_factory, worker_id="worker-a")
    assert claimed_1 is not None and claimed_1.id == job_id
    assert claimed_1.attempts == 1

    # Wrong worker cannot complete or fail worker-a's job
    with pytest.raises(StaleJobLeaseError):
        complete_job(runtime_session_factory, org_id=org_id, job_id=job_id, worker_id="worker-b")
    with pytest.raises(StaleJobLeaseError):
        fail_job(
            runtime_session_factory,
            org_id=org_id,
            job_id=job_id,
            worker_id="worker-b",
            error_message="wrong worker",
        )

    status_1 = fail_job(
        runtime_session_factory,
        org_id=org_id,
        job_id=job_id,
        worker_id="worker-a",
        error_message="TransientError: timeout",
        transient=True,
        base_backoff_seconds=30.0,
        max_backoff_seconds=300.0,
    )
    assert status_1 == "queued"

    # Make eligible again and claim attempt 2 -> fail transiently -> dead (max_attempts=2)
    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE extraction_jobs SET run_after = now() - interval '1 second' WHERE id = :id"
            ),
            {"id": job_id},
        )
    claimed_2 = claim_next_job(runtime_session_factory, worker_id="worker-a")
    assert claimed_2 is not None and claimed_2.attempts == 2
    assert claimed_2.started_at == claimed_1.started_at

    status_2 = fail_job(
        runtime_session_factory,
        org_id=org_id,
        job_id=job_id,
        worker_id="worker-a",
        error_message="TransientError: exhausted",
        transient=True,
    )
    assert status_2 == "dead"

    # Cannot complete a dead job
    with pytest.raises(StaleJobLeaseError):
        complete_job(runtime_session_factory, org_id=org_id, job_id=job_id, worker_id="worker-a")

    # Successful completion path
    org_2, job_ok = _seed_job(migration_engine)
    claimed_ok = claim_next_job(runtime_session_factory, worker_id="worker-ok")
    assert claimed_ok is not None and claimed_ok.id == job_ok
    complete_job(
        runtime_session_factory,
        org_id=org_2,
        job_id=job_ok,
        worker_id="worker-ok",
        model_used="test-model",
    )
    with migration_engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT status, locked_by, finished_at, model_used "
                "FROM extraction_jobs WHERE id = :id"
            ),
            {"id": job_ok},
        ).one()
        assert row.status == "succeeded"
        assert row.locked_by is None
        assert row.finished_at is not None
        assert row.model_used == "test-model"


def test_stale_job_recovery_requeues_marks_dead_and_blocks_stale_worker(
    db_settings: DatabaseSettings,
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    past = datetime.now(UTC) - timedelta(minutes=10)
    recent = datetime.now(UTC) - timedelta(seconds=10)

    org_requeue, job_requeue = _seed_job(
        migration_engine,
        status="running",
        attempts=1,
        max_attempts=3,
        locked_at=past,
        locked_by="crashed-worker-1",
    )
    _, job_dead = _seed_job(
        migration_engine,
        status="running",
        attempts=3,
        max_attempts=3,
        locked_at=past,
        locked_by="crashed-worker-2",
    )
    _, job_active = _seed_job(
        migration_engine,
        status="running",
        attempts=1,
        max_attempts=3,
        locked_at=recent,
        locked_by="healthy-worker",
    )

    # Concurrent recovery calls are safe and recover each expired job once
    concurrent_engine = create_engine(
        db_settings.test_runtime_url,
        pool_size=2,
        max_overflow=0,
        future=True,
    )
    concurrent_factory = create_session_factory(concurrent_engine)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(recover_expired_jobs, concurrent_factory, lease_timeout_seconds=60)
            r2 = pool.submit(recover_expired_jobs, concurrent_factory, lease_timeout_seconds=60)
            recovered = r1.result() + r2.result()
    finally:
        concurrent_engine.dispose()

    recovered_map = {item.id: item.new_status for item in recovered}
    assert recovered_map == {job_requeue: "queued", job_dead: "dead"}

    # Stale worker whose lease was recovered cannot overwrite the new state
    with pytest.raises(StaleJobLeaseError):
        complete_job(
            runtime_session_factory,
            org_id=org_requeue,
            job_id=job_requeue,
            worker_id="crashed-worker-1",
        )

    with migration_engine.connect() as conn:
        active_status = conn.execute(
            text("SELECT status FROM extraction_jobs WHERE id = :id"),
            {"id": job_active},
        ).scalar_one()
        assert active_status == "running"


def test_worker_holds_no_db_connection_during_handler_and_no_handler_is_safe(
    migration_engine: Engine,
    runtime_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    _, job_id = _seed_job(migration_engine)

    # 1. Worker with handler=None leaves job queued
    idle_worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="no-handler-worker"),
        handler=None,
    )
    assert idle_worker.run_once() is False

    # 2. Worker with handler releases DB connection before calling handle()
    checkedout_inside_handler: list[int] = []

    class _CheckingHandler:
        def handle(self, job: ClaimedJob) -> str | None:
            checkedout_inside_handler.append(runtime_engine.pool.checkedout())
            return "mock-extractor-v1"

    worker = DocumentWorker(
        runtime_session_factory,
        settings=WorkerSettings(worker_id="real-worker"),
        handler=_CheckingHandler(),
    )
    assert worker.run_once() is True
    assert checkedout_inside_handler == [0]

    with migration_engine.connect() as conn:
        status = conn.execute(
            text("SELECT status FROM extraction_jobs WHERE id = :id"),
            {"id": job_id},
        ).scalar_one()
        assert status == "succeeded"


def test_job_queue_role_privileges_and_migration_0009_reversibility(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
) -> None:
    with migration_engine.connect() as conn:
        role_row = conn.execute(
            text(
                "SELECT rolsuper, rolcanlogin, rolinherit, rolbypassrls "
                "FROM pg_roles WHERE rolname = 'billbridge_job_queue'"
            )
        ).one()
        assert role_row.rolsuper is False
        assert role_row.rolcanlogin is False
        assert role_row.rolinherit is False
        assert role_row.rolbypassrls is True

        grants = set(
            conn.execute(
                text(
                    "SELECT table_name, privilege_type "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'billbridge_job_queue' AND table_schema = 'public'"
                )
            ).all()
        )
        assert {(g.table_name, g.privilege_type) for g in grants} == {
            ("extraction_jobs", "SELECT"),
            ("extraction_jobs", "UPDATE"),
        }

        for fn_sig in (
            "public.claim_next_extraction_job(text)",
            "public.recover_expired_extraction_jobs(integer)",
        ):
            assert (
                conn.execute(
                    text("SELECT has_function_privilege(:u, :fn, 'EXECUTE')"),
                    {"u": migrated_test_db.app_user, "fn": fn_sig},
                ).scalar_one()
                is True
            )
            assert (
                conn.execute(
                    text("SELECT has_function_privilege('public', :fn, 'EXECUTE')"),
                    {"fn": fn_sig},
                ).scalar_one()
                is False
            )

    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0008_documents_jobs_outbox")
    with migration_engine.connect() as conn:
        remaining = conn.execute(
            text(
                "SELECT proname FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' "
                "AND proname IN ('claim_next_extraction_job', 'recover_expired_extraction_jobs')"
            )
        ).all()
        assert remaining == []

    command.upgrade(cfg, "head")
