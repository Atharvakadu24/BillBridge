from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.config import DatabaseSettings
from app.db.session import session_scope
from app.db.tenant import get_tenant_context, set_tenant_context
from app.models import Membership, Organization, SessionRecord, User
from tests.conftest import build_alembic_config

pytestmark = pytest.mark.integration


def _create_user(session: Session, *, email: str, password_hash: str = "hash") -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        password_hash=password_hash,
        full_name="Test User",
    )
    session.add(user)
    session.flush()
    return user


def _create_org_with_context(session: Session, *, name: str) -> Organization:
    org_id = uuid.uuid4()
    set_tenant_context(session, org_id)
    org = Organization(id=org_id, name=name)
    session.add(org)
    session.flush()
    return org


def test_runtime_role_is_non_superuser_nobypassrls_and_non_owner(
    migration_engine: Engine,
    db_settings: DatabaseSettings,
) -> None:
    with migration_engine.connect() as conn:
        role_row = conn.execute(
            text(
                "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                "FROM pg_roles WHERE rolname = :role_name"
            ),
            {"role_name": db_settings.app_user},
        ).one()
        assert role_row.rolsuper is False
        assert role_row.rolbypassrls is False
        assert role_row.rolcreatedb is False
        assert role_row.rolcreaterole is False

        owners = conn.execute(
            text(
                "SELECT tablename, tableowner FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename IN ('organizations', 'users', 'memberships', 'sessions')"
            )
        ).all()
        assert len(owners) == 4
        for row in owners:
            assert row.tableowner != db_settings.app_user


def test_migration_downgrade_and_reupgrade_is_reversible(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
) -> None:
    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "base")

    with migration_engine.connect() as conn:
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename IN ('organizations', 'users', 'memberships', 'sessions')"
            )
        ).all()
        assert tables == []

    command.upgrade(cfg, "head")

    with migration_engine.connect() as conn:
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' "
                "AND tablename IN ('organizations', 'users', 'memberships', 'sessions')"
            )
        ).all()
        assert len(tables) == 4


def test_migration_0003_invalidates_pre_csrf_sessions_and_enforces_constraints(
    migrated_test_db: DatabaseSettings,
    migration_engine: Engine,
) -> None:
    cfg = build_alembic_config(migrated_test_db)
    command.downgrade(cfg, "0002_non_blank_credential_hashes")

    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    expires_at = datetime.now(UTC) + timedelta(hours=1)

    with migration_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, password_hash) VALUES (:id, :email, :password_hash)"
            ),
            {"id": user_id, "email": "pre0003@example.com", "password_hash": "hash"},
        )
        conn.execute(
            text(
                "INSERT INTO sessions (id, user_id, token_hash, expires_at) "
                "VALUES (:id, :user_id, :token_hash, :expires_at)"
            ),
            {
                "id": session_id,
                "user_id": user_id,
                "token_hash": "legacy-pre-csrf-token-hash",
                "expires_at": expires_at,
            },
        )

    command.upgrade(cfg, "0003_session_csrf_token_hash")

    with migration_engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM sessions")).scalar_one() == 0

    for bad_csrf in (None, "", "   "):
        with pytest.raises(IntegrityError):
            with migration_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sessions "
                        "(id, user_id, token_hash, csrf_token_hash, expires_at) "
                        "VALUES (:id, :user_id, :token_hash, :csrf_token_hash, :expires_at)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "user_id": user_id,
                        "token_hash": f"token-hash-{uuid.uuid4()}",
                        "csrf_token_hash": bad_csrf,
                        "expires_at": expires_at,
                    },
                )

    command.downgrade(cfg, "0002_non_blank_credential_hashes")
    with migration_engine.connect() as conn:
        col = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'sessions' "
                "AND column_name = 'csrf_token_hash'"
            )
        ).fetchone()
        assert col is None

    command.upgrade(cfg, "head")


def test_case_insensitive_email_uniqueness_and_constraints(
    runtime_session_factory: sessionmaker[Session],
) -> None:
    with session_scope(runtime_session_factory) as session:
        user = _create_user(session, email="Finance.Lead@Example.com")
        assert user.is_active is True

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            _create_user(session, email="finance.lead@example.com")

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            _create_user(session, email="   ")

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            _create_user(session, email="blankpw@example.com", password_hash="")

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            _create_user(session, email="spacepw@example.com", password_hash="   ")


def test_membership_role_check_and_foreign_keys(
    runtime_session_factory: sessionmaker[Session],
) -> None:
    with session_scope(runtime_session_factory) as session:
        user = _create_user(session, email="member@example.com")
        org = _create_org_with_context(session, name="Acme Logistics")
        session.add(Membership(org_id=org.id, user_id=user.id, role="accountant"))
        session.flush()
        user_id = user.id
        org_id = org.id

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, org_id)
            session.add(Membership(org_id=org_id, user_id=user_id, role="superadmin"))

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, org_id)
            session.add(Membership(org_id=org_id, user_id=uuid.uuid4(), role="viewer"))


def test_session_token_hash_uniqueness(
    runtime_session_factory: sessionmaker[Session],
) -> None:
    expires_at = datetime.now(UTC) + timedelta(hours=1)
    with session_scope(runtime_session_factory) as session:
        user = _create_user(session, email="sess@example.com")
        session.add(
            SessionRecord(
                user_id=user.id,
                token_hash="sha256-unique-hash-1",
                csrf_token_hash="sha256-csrf-hash-1",
                expires_at=expires_at,
            )
        )
        user_id = user.id

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            session.add(
                SessionRecord(
                    user_id=user_id,
                    token_hash="sha256-unique-hash-1",
                    csrf_token_hash="sha256-csrf-hash-2",
                    expires_at=expires_at,
                )
            )

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            session.add(
                SessionRecord(
                    user_id=user_id,
                    token_hash="",
                    csrf_token_hash="sha256-csrf-hash-3",
                    expires_at=expires_at,
                )
            )

    with pytest.raises(IntegrityError):
        with session_scope(runtime_session_factory) as session:
            session.add(
                SessionRecord(
                    user_id=user_id,
                    token_hash="   ",
                    csrf_token_hash="sha256-csrf-hash-4",
                    expires_at=expires_at,
                )
            )


def test_rls_fails_closed_without_tenant_context(
    migration_engine: Engine,
    runtime_session_factory: sessionmaker[Session],
) -> None:
    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    with migration_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:id, :name)"),
            {"id": org_id, "name": "Hidden Org"},
        )
        conn.execute(
            text(
                "INSERT INTO users (id, email, password_hash) VALUES (:id, :email, :password_hash)"
            ),
            {"id": user_id, "email": "hidden@example.com", "password_hash": "hash"},
        )
        conn.execute(
            text(
                "INSERT INTO memberships (org_id, user_id, role) "
                "VALUES (:org_id, :user_id, 'owner')"
            ),
            {"org_id": org_id, "user_id": user_id},
        )

    with session_scope(runtime_session_factory) as session:
        assert get_tenant_context(session) is None
        assert session.query(Organization).all() == []
        assert session.query(Membership).all() == []

    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            session.add(Organization(id=uuid.uuid4(), name="Blocked Without Context"))


def test_rls_cross_tenant_read_write_and_insert_isolation(
    runtime_session_factory: sessionmaker[Session],
) -> None:
    with session_scope(runtime_session_factory) as session:
        user_a = _create_user(session, email="owner-a@example.com")
        org_a = _create_org_with_context(session, name="Org Alpha")
        session.add(Membership(org_id=org_a.id, user_id=user_a.id, role="owner"))
        org_a_id = org_a.id
        user_a_id = user_a.id

    with session_scope(runtime_session_factory) as session:
        user_b = _create_user(session, email="owner-b@example.com")
        org_b = _create_org_with_context(session, name="Org Beta")
        session.add(Membership(org_id=org_b.id, user_id=user_b.id, role="owner"))
        org_b_id = org_b.id
        user_b_id = user_b.id

    # Org A sees only its own rows
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a_id)
        orgs = session.query(Organization).all()
        memberships = session.query(Membership).all()
        assert [o.id for o in orgs] == [org_a_id]
        assert [(m.org_id, m.user_id) for m in memberships] == [(org_a_id, user_a_id)]

    # Org B cannot read, update, delete, or forge rows for Org A
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_b_id)
        assert session.get(Organization, org_a_id) is None
        assert session.query(Membership).filter_by(org_id=org_a_id).all() == []

        updated_orgs = (
            session.query(Organization).filter_by(id=org_a_id).update({"name": "Tampered"})
        )
        updated_memberships = (
            session.query(Membership).filter_by(org_id=org_a_id).update({"role": "viewer"})
        )
        deleted_orgs = session.query(Organization).filter_by(id=org_a_id).delete()
        deleted_memberships = session.query(Membership).filter_by(org_id=org_a_id).delete()
        assert updated_orgs == 0
        assert updated_memberships == 0
        assert deleted_orgs == 0
        assert deleted_memberships == 0

    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, org_b_id)
            session.add(Organization(id=org_a_id, name="Forged Org"))

    with pytest.raises(ProgrammingError):
        with session_scope(runtime_session_factory) as session:
            set_tenant_context(session, org_b_id)
            session.add(Membership(org_id=org_a_id, user_id=user_b_id, role="owner"))

    # Confirm Org A's rows remain intact after Org B's blocked attempts
    with session_scope(runtime_session_factory) as session:
        set_tenant_context(session, org_a_id)
        assert session.get(Organization, org_a_id) is not None
        assert len(session.query(Membership).filter_by(org_id=org_a_id).all()) == 1


def test_pooled_connection_does_not_leak_tenant_context_after_commit_or_rollback(
    runtime_session_factory: sessionmaker[Session],
) -> None:
    with session_scope(runtime_session_factory) as session:
        org = _create_org_with_context(session, name="Pool Test Org")
        org_id = org.id
        pid_1 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()

    # Next transaction on the same pooled backend connection has no tenant context
    with session_scope(runtime_session_factory) as session:
        pid_2 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assert pid_2 == pid_1
        assert get_tenant_context(session) is None
        assert session.query(Organization).all() == []

    # Rollback must also clear tenant context on the pooled connection
    with runtime_session_factory() as session:
        session.begin()
        try:
            set_tenant_context(session, org_id)
            assert get_tenant_context(session) == org_id
        finally:
            session.rollback()

    with session_scope(runtime_session_factory) as session:
        pid_3 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assert pid_3 == pid_1
        assert get_tenant_context(session) is None
        assert session.query(Organization).all() == []
