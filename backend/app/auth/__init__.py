from app.auth.dependencies import (
    get_auth_settings,
    get_current_session,
    get_session_factory,
    require_csrf,
)
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.registration import (
    DuplicateEmailError,
    RegistrationResult,
    register_user_with_organization,
)
from app.auth.router import router as auth_router
from app.auth.sessions import (
    AuthenticatedSession,
    AuthenticatedUser,
    InvalidCredentialsError,
    LoginResult,
    authenticate_and_create_session,
    revoke_session,
    validate_session_token,
)
from app.auth.tokens import (
    SESSION_TOKEN_BYTES,
    IssuedSessionToken,
    generate_session_token,
    hash_session_token,
    issue_session_token,
)

__all__ = [
    "SESSION_TOKEN_BYTES",
    "AuthenticatedSession",
    "AuthenticatedUser",
    "DuplicateEmailError",
    "InvalidCredentialsError",
    "IssuedSessionToken",
    "LoginResult",
    "RegistrationResult",
    "auth_router",
    "authenticate_and_create_session",
    "generate_session_token",
    "get_auth_settings",
    "get_current_session",
    "get_session_factory",
    "hash_password",
    "hash_session_token",
    "issue_session_token",
    "needs_rehash",
    "register_user_with_organization",
    "require_csrf",
    "revoke_session",
    "validate_session_token",
    "verify_password",
]
