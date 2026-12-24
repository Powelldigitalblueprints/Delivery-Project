"""FastAPI dependency for validating authenticated user sessions."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.identity.models import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.modules.identity.tokens import InvalidTokenError, TokenService

_bearer = HTTPBearer(auto_error=False)


def get_token_service() -> TokenService:
    settings = get_settings()
    if not settings.jwt_secret_key:
        raise RuntimeError("JWT_SECRET_KEY is not configured")
    return TokenService(
        settings.jwt_secret_key,
        access_token_minutes=settings.access_token_minutes,
        refresh_token_days=settings.refresh_token_days,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
    token_service: TokenService = Depends(get_token_service),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        claims = token_service.decode_access_token(credentials.credentials)
        user_id = UUID(str(claims["sub"]))
        session_id = UUID(str(claims["sid"]))
    except (InvalidTokenError, ValueError, KeyError):
        raise unauthorized from None

    now = datetime.now(UTC)
    user = db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            User.id == user_id,
            User.status == "ACTIVE",
            UserSession.id == session_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
    )
    if user is None:
        raise unauthorized
    return user


# Permission keys enforced by protected (administrator) endpoints. The
# ``admin`` role holding these permissions is seeded by migration 0007.
PERMISSION_RIDERS_REVIEW = "riders.review"
PERMISSION_MERCHANTS_REVIEW = "merchants.review"
# Slice 7 money admin permissions (seeded to the admin role by
# migration 0013); no implicit administrator shortcut anywhere.
PERMISSION_MONEY_RECONCILE = "money.reconcile"
PERMISSION_MONEY_PAYOUT = "money.payout"
PERMISSION_MONEY_REFUND = "money.refund"
# Slice 8 claims/admin-ops permissions (seeded to the admin role by
# migration 0014); each admin endpoint names exactly one.
PERMISSION_CLAIMS_REVIEW = "claims.review"
PERMISSION_CLAIMS_PAY = "claims.pay"
PERMISSION_DELIVERIES_OPS = "deliveries.ops"
PERMISSION_DELIVERIES_AUDIT = "deliveries.audit"


def user_has_permission(db: Session, user_id: UUID, permission_key: str) -> bool:
    granted = db.scalar(
        select(UserRole.id)
        .join(RolePermission, RolePermission.role_id == UserRole.role_id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .where(UserRole.user_id == user_id, Permission.key == permission_key)
        .limit(1)
    )
    return granted is not None


def require_permission(permission_key: str):
    """Dependency factory: authenticated user must hold ``permission_key``.

    Enforcement is permission-based (user -> role -> permission); there is no
    implicit administrator shortcut, so access can be narrowed per role later
    without changing endpoints.
    """

    def dependency(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if not user_has_permission(db, current_user.id, permission_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action",
            )
        return current_user

    return dependency


def user_roles_and_permissions(
    db: Session, user_id: UUID
) -> tuple[list[str], list[str]]:
    """Sorted role keys + permission keys held via roles (for /auth/me)."""
    roles = sorted(
        db.scalars(
            select(Role.key)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
        ).all()
    )
    permissions = sorted(
        set(
            db.scalars(
                select(Permission.key)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .join(UserRole, UserRole.role_id == RolePermission.role_id)
                .where(UserRole.user_id == user_id)
            ).all()
        )
    )
    return roles, permissions
