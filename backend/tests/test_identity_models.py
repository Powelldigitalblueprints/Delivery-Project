from app.modules.identity.models import (
    OtpVerification,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)


def test_identity_models_are_registered() -> None:
    expected = {"users", "roles", "permissions", "user_roles", "role_permissions", "otp_verifications", "user_sessions"}
    actual = {model.__tablename__ for model in (User, Role, Permission, UserRole, RolePermission, OtpVerification, UserSession)}
    assert actual == expected


def test_user_requires_phone_and_has_pending_default() -> None:
    assert User.__table__.c.phone_e164.nullable is False
    assert User.__table__.c.status.server_default.arg == "PENDING"


def test_otp_attempts_are_bounded() -> None:
    constraints = {constraint.name for constraint in OtpVerification.__table__.constraints}
    assert "ck_otp_attempt_count" in constraints
