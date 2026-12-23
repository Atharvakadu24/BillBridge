from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.tokens import hash_session_token, issue_session_token
from app.db.session import session_scope
from app.models.identity import SessionRecord, User

_DUMMY_PASSWORD_HASH: str | None = None


def _get_dummy_password_hash() -> str:
    global _DUMMY_PASSWORD_HASH
    if _DUMMY_PASSWORD_HASH is None:
        _DUMMY_PASSWORD_HASH = hash_password("billbridge-dummy-timing-guard")
    return _DUMMY_PASSWORD_HASH


class InvalidCredentialsError(Exception):
    """Raised when login credentials are invalid or the account is inactive."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Public identity of an authenticated active user."""

    user_id: uuid.UUID
    email: str
    full_name: str | None


@dataclass(frozen=True)
class AuthenticatedSession:
    """Validated database-backed session and associated active user."""

    session_id: uuid.UUID
    user: AuthenticatedUser
    csrf_token_hash: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class LoginResult:
    """Result of successful authentication containing raw tokens for cookie delivery."""

    user: AuthenticatedUser
    raw_session_token: str = field(repr=False)
    raw_csrf_token: str = field(repr=False)
    expires_at: datetime


def authenticate_and_create_session(
    session_factory: sessionmaker[Session],
    *,
    email: str,
    password: str,
    session_ttl_seconds: int,
) -> LoginResult:
    """Verify credentials, opportunistically rehash if needed, and create a DB session."""
    with session_scope(session_factory) as session:
        user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if user is None:
            verify_password(password, _get_dummy_password_hash())
            raise InvalidCredentialsError("Invalid email or password.")

        if not user.is_active:
            verify_password(password, _get_dummy_password_hash())
            raise InvalidCredentialsError("Invalid email or password.")

        original_hash = user.password_hash
        if not verify_password(password, original_hash):
            raise InvalidCredentialsError("Invalid email or password.")

        if needs_rehash(original_hash):
            upgraded_hash = hash_password(password)
            # Conditional update avoids overwriting a concurrent password change.
            rehash_result = session.execute(
                update(User)
                .where(User.id == user.id, User.password_hash == original_hash)
                .values(password_hash=upgraded_hash)
            )
            if rehash_result.rowcount != 1:
                raise InvalidCredentialsError("Invalid email or password.")

        session_tokens = issue_session_token()
        csrf_tokens = issue_session_token()
        expires_at = datetime.now(UTC) + timedelta(seconds=session_ttl_seconds)

        session_record = SessionRecord(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash=session_tokens.token_hash,
            csrf_token_hash=csrf_tokens.token_hash,
            expires_at=expires_at,
        )
        session.add(session_record)
        session.flush()

        authenticated_user = AuthenticatedUser(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
        )

    return LoginResult(
        user=authenticated_user,
        raw_session_token=session_tokens.raw_token,
        raw_csrf_token=csrf_tokens.raw_token,
        expires_at=expires_at,
    )


def validate_session_token(
    session_factory: sessionmaker[Session],
    raw_token: str | None,
) -> AuthenticatedSession | None:
    """Validate a raw session token against PostgreSQL without setting tenant context."""
    if not raw_token or not raw_token.strip():
        return None

    token_hash = hash_session_token(raw_token)
    now = datetime.now(UTC)

    with session_scope(session_factory) as session:
        row = session.execute(
            select(SessionRecord, User)
            .join(User, SessionRecord.user_id == User.id)
            .where(SessionRecord.token_hash == token_hash)
        ).one_or_none()

        if row is None:
            return None

        session_record, user = row
        if session_record.expires_at <= now or not user.is_active:
            return None

        return AuthenticatedSession(
            session_id=session_record.id,
            user=AuthenticatedUser(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
            ),
            csrf_token_hash=session_record.csrf_token_hash,
            expires_at=session_record.expires_at,
        )


def revoke_session(
    session_factory: sessionmaker[Session],
    *,
    session_id: uuid.UUID,
) -> bool:
    """Revoke only the specified session record."""
    with session_scope(session_factory) as session:
        result = session.execute(delete(SessionRecord).where(SessionRecord.id == session_id))
        return bool(result.rowcount)
