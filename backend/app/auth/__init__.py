from app.auth.authorization import (
    ROLE_RANK,
    MembershipRole,
    TenantContext,
    has_minimum_role,
    verify_org_membership,
)
from app.auth.dependencies import (
    ORG_ID_HEADER_NAME,
    get_auth_settings,
    get_current_session,
    get_current_user,
    get_requested_org_id,
    get_session_factory,
    get_tenant_session,
    require_csrf,
    require_min_role,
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
    "ORG_ID_HEADER_NAME",
    "ROLE_RANK",
    "SESSION_TOKEN_BYTES",
    "AuthenticatedSession",
    "AuthenticatedUser",
    "DuplicateEmailError",
    "InvalidCredentialsError",
    "IssuedSessionToken",
    "LoginResult",
    "MembershipRole",
    "RegistrationResult",
    "TenantContext",
    "auth_router",
    "authenticate_and_create_session",
    "generate_session_token",
    "get_auth_settings",
    "get_current_session",
    "get_current_user",
    "get_requested_org_id",
    "get_session_factory",
    "get_tenant_session",
    "has_minimum_role",
    "hash_password",
    "hash_session_token",
    "issue_session_token",
    "needs_rehash",
    "register_user_with_organization",
    "require_csrf",
    "require_min_role",
    "revoke_session",
    "validate_session_token",
    "verify_org_membership",
    "verify_password",
]
