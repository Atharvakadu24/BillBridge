from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings
from app.db.session import create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[1]


def build_alembic_config(settings: DatabaseSettings) -> Config:
    """Create an Alembic Config pointing strictly at the isolated test database."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["migration_url"] = settings.test_migration_url
    return cfg


def _ensure_test_database_and_app_role(settings: DatabaseSettings) -> None:
    """Ensure the isolated test database and non-privileged runtime role exist."""
    admin_url = settings.migration_url
    test_db = settings.test_postgres_db

    with psycopg.connect(
        host=admin_url.host or "127.0.0.1",
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        dbname=admin_url.database,
        autocommit=True,
    ) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (test_db,),
        ).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(test_db)))

        role_exists = conn.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s",
            (settings.app_user,),
        ).fetchone()
        if not role_exists:
            conn.execute(
                sql.SQL(
                    "CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOBYPASSRLS PASSWORD {}"
                ).format(
                    sql.Identifier(settings.app_user),
                    sql.Literal(settings.app_password),
                )
            )

    with psycopg.connect(
        host=admin_url.host or "127.0.0.1",
        port=admin_url.port or 5432,
        user=admin_url.username,
        password=admin_url.password,
        dbname=test_db,
        autocommit=True,
    ) as conn:
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(test_db),
                sql.Identifier(settings.app_user),
            )
        )
        conn.execute(
            sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
                sql.Identifier(settings.app_user),
            )
        )


@pytest.fixture(scope="session")
def db_settings() -> DatabaseSettings:
    return DatabaseSettings.from_env()


@pytest.fixture(scope="session")
def migrated_test_db(db_settings: DatabaseSettings) -> Iterator[DatabaseSettings]:
    _ensure_test_database_and_app_role(db_settings)
    cfg = build_alembic_config(db_settings)
    command.upgrade(cfg, "head")
    yield db_settings


@pytest.fixture(scope="session")
def migration_engine(migrated_test_db: DatabaseSettings) -> Iterator[Engine]:
    engine = create_engine(
        migrated_test_db.test_migration_url,
        pool_pre_ping=True,
        future=True,
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def runtime_engine(migrated_test_db: DatabaseSettings) -> Iterator[Engine]:
    # Single-connection pool makes pooled connection reuse deterministic in tests.
    engine = create_engine(
        migrated_test_db.test_runtime_url,
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        future=True,
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def migration_session_factory(migration_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(migration_engine)


@pytest.fixture()
def runtime_session_factory(runtime_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(runtime_engine)


@pytest.fixture(autouse=True)
def _clean_test_tables_when_integration(request: pytest.FixtureRequest) -> Iterator[None]:
    """Clean synthetic rows after each integration test without touching dev data."""
    yield
    if "integration" not in {mark.name for mark in request.node.iter_markers()}:
        return
    if "migration_engine" not in request.fixturenames:
        return
    engine: Engine = request.getfixturevalue("migration_engine")
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM invoice_decisions"))
        conn.execute(text("DELETE FROM invoice_corrections"))
        conn.execute(text("DELETE FROM invoice_lines"))
        conn.execute(text("DELETE FROM invoices"))
        conn.execute(text("DELETE FROM document_confidence_results"))
        conn.execute(text("DELETE FROM document_validation_results"))
        conn.execute(text("DELETE FROM document_grounding_results"))
        conn.execute(text("DELETE FROM document_extraction_results"))
        conn.execute(text("DELETE FROM document_preprocessing_results"))
        conn.execute(text("DELETE FROM upload_idempotency_keys"))
        conn.execute(text("DELETE FROM outbox_events"))
        conn.execute(text("DELETE FROM extraction_jobs"))
        conn.execute(text("DELETE FROM documents"))
        conn.execute(text("DELETE FROM clients"))
        conn.execute(text("DELETE FROM sessions"))
        conn.execute(text("DELETE FROM memberships"))
        conn.execute(text("DELETE FROM users"))
        conn.execute(text("DELETE FROM organizations"))
