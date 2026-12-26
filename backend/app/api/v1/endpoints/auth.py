"""Registration, phone verification, login, and session endpoints."""

from datetime import UTC, datetime
from uuid import UUID

import redis
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.redis import get_redis_client
from app.modules.customers.models import CustomerProfile
from app.modules.identity.dependencies import (
    _bearer,
    get_current_user,
    get_token_service,
    user_roles_and_permissions,
)
from app.modules.identity.models import User, UserSession
from app.modules.identity.otp import (
    OtpRateLimitError,
    OtpRateLimitUnavailable,
    issue_sms_otp,
    verify_sms_otp,
)
from app.modules.identity.phone_numbers import InvalidPhoneNumber, normalize_ghana_mobile_number
from app.modules.identity.schemas import (
    LoginRequest,
    MessageResponse,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    ResendVerificationRequest,
    TokenResponse,
    UserResponse,
    VerifyPhoneRequest,
)
from app.modules.identity.security import hash_password, verify_password
from app.modules.identity.sessions import create_session, revoke_session, rotate_refresh_session
from app.modules.identity.tokens import InvalidTokenError, TokenService

router = APIRouter(prefix="/auth", tags=["authentication"])

_REGISTERED_MESSAGE = "If the details can be used, verification instructions will be sent."
_RESET_MESSAGE = "If the account exists, password reset instructions will be sent."


def _phone_or_422(value: str) -> str:
    try:
        return normalize_ghana_mobile_number(value)
    except InvalidPhoneNumber as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _issue_code(db: Session, phone: str, purpose: str, redis_client: redis.Redis) -> None:
    settings = get_settings()
    if not settings.otp_pepper or not settings.notification_encryption_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SMS verification is temporarily unavailable",
        )
    try:
        issue_sms_otp(
            db,
            destination=phone,
            purpose=purpose,
            pepper=settings.otp_pepper,
            redis_client=redis_client,
            encryption_key=settings.notification_encryption_key,
            ttl_seconds=settings.otp_ttl_seconds,
            cooldown_seconds=settings.otp_cooldown_seconds,
            hourly_limit=settings.otp_hourly_limit,
        )
    except OtpRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except OtpRateLimitUnavailable as exc:
        raise HTTPException(status_code=503, detail="OTP protection is temporarily unavailable") from exc


@router.post("/register", response_model=MessageResponse, status_code=202)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
    redis_client: redis.Redis = Depends(get_redis_client),
) -> MessageResponse:
    phone = _phone_or_422(payload.phone)
    email = payload.email
    existing = db.scalar(
        select(User).where((User.phone_e164 == phone) | (func.lower(User.email) == email if email else False))
    )
    if existing is not None:
        if existing.phone_e164 == phone and existing.status == "PENDING":
            # PENDING dead-end: the first OTP expired or never arrived
            # and login/reset both refuse PENDING accounts, so
            # re-registering must re-issue the verification code (the
            # shipped UI's "request a new one" path). Credentials are
            # NOT touched — the code goes to the phone owner and the
            # original password stands until verified + reset.
            try:
                _issue_code(db, phone, "PHONE_VERIFICATION", redis_client)
                db.commit()
            except Exception:
                db.rollback()
                raise
        return MessageResponse(message=_REGISTERED_MESSAGE)

    user = User(
        phone_e164=phone,
        email=email,
        password_hash=hash_password(payload.password),
        status="PENDING",
    )
    db.add(user)
    try:
        db.flush()
        if payload.full_name and payload.full_name.strip():
            parts = payload.full_name.strip().split(None, 1)
            db.add(CustomerProfile(user_id=user.id, first_name=parts[0][:80],
                                   last_name=(parts[1][:80] if len(parts) > 1 else None)))
        _issue_code(db, phone, "PHONE_VERIFICATION", redis_client)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return MessageResponse(message=_REGISTERED_MESSAGE)


@router.post("/resend-verification", response_model=MessageResponse, status_code=202)
def resend_verification(
    payload: ResendVerificationRequest,
    db: Session = Depends(get_db),
    redis_client: redis.Redis = Depends(get_redis_client),
) -> MessageResponse:
    """Re-issue the phone-verification OTP for a PENDING account.

    Generic response either way (no account enumeration, same pattern
    as password reset); issuance itself is cooldown/hourly limited.
    """
    phone = _phone_or_422(payload.phone)
    user = db.scalar(
        select(User).where(User.phone_e164 == phone, User.status == "PENDING")
    )
    if user is not None:
        try:
            _issue_code(db, phone, "PHONE_VERIFICATION", redis_client)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return MessageResponse(message=_REGISTERED_MESSAGE)


@router.post("/verify-phone", response_model=MessageResponse)
def verify_phone(payload: VerifyPhoneRequest, db: Session = Depends(get_db)) -> MessageResponse:
    phone = _phone_or_422(payload.phone)
    settings = get_settings()
    if not settings.otp_pepper:
        raise HTTPException(status_code=503, detail="SMS verification is temporarily unavailable")
    user = db.scalar(select(User).where(User.phone_e164 == phone).with_for_update())
    valid = verify_sms_otp(
        db,
        destination=phone,
        purpose="PHONE_VERIFICATION",
        code=payload.code,
        pepper=settings.otp_pepper,
    )
    if user is None or user.status != "PENDING" or not valid:
        db.commit()
        raise HTTPException(status_code=400, detail="The verification code is invalid or expired")
    user.phone_verified_at = datetime.now(UTC)
    user.status = "ACTIVE"
    db.commit()
    return MessageResponse(message="Phone number verified successfully")


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
    token_service: TokenService = Depends(get_token_service),
) -> TokenResponse:
    phone = _phone_or_422(payload.phone)
    user = db.scalar(select(User).where(User.phone_e164 == phone))
    if (
        user is None
        or user.status != "ACTIVE"
        or not verify_password(payload.password, user.password_hash or "")
    ):
        raise HTTPException(status_code=401, detail="Invalid phone number or password")
    pair = create_session(db, user_id=user.id, token_service=token_service)
    db.commit()
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        access_expires_at=pair.access_expires_at,
        refresh_expires_at=pair.refresh_expires_at,
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    payload: RefreshRequest,
    db: Session = Depends(get_db),
    token_service: TokenService = Depends(get_token_service),
) -> TokenResponse:
    try:
        user_id, pair = rotate_refresh_session(
            db,
            refresh_token=payload.refresh_token,
            token_service=token_service,
        )
    except InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token") from None
    user = db.get(User, user_id)
    if user is None or user.status != "ACTIVE":
        db.rollback()
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    db.commit()
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        token_type=pair.token_type,
        access_expires_at=pair.access_expires_at,
        refresh_expires_at=pair.refresh_expires_at,
    )


@router.post("/logout", response_model=MessageResponse)
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    token_service: TokenService = Depends(get_token_service),
) -> MessageResponse:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        claims = token_service.decode_access_token(credentials.credentials)
        session_id = UUID(str(claims["sid"]))
    except (InvalidTokenError, ValueError, KeyError):
        raise HTTPException(status_code=401, detail="Authentication required") from None
    revoke_session(db, session_id=session_id, user_id=current_user.id)
    db.commit()
    return MessageResponse(message="Session revoked")


@router.post("/password-reset/request", response_model=MessageResponse, status_code=202)
def request_password_reset(
    payload: PasswordResetRequest,
    db: Session = Depends(get_db),
    redis_client: redis.Redis = Depends(get_redis_client),
) -> MessageResponse:
    phone = _phone_or_422(payload.phone)
    user = db.scalar(select(User).where(User.phone_e164 == phone, User.status == "ACTIVE"))
    if user is not None:
        try:
            _issue_code(db, phone, "PASSWORD_RESET", redis_client)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return MessageResponse(message=_RESET_MESSAGE)


@router.post("/password-reset/confirm", response_model=MessageResponse)
def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    phone = _phone_or_422(payload.phone)
    settings = get_settings()
    if not settings.otp_pepper:
        raise HTTPException(status_code=503, detail="Password reset is temporarily unavailable")
    user = db.scalar(select(User).where(User.phone_e164 == phone).with_for_update())
    valid = verify_sms_otp(
        db,
        destination=phone,
        purpose="PASSWORD_RESET",
        code=payload.code,
        pepper=settings.otp_pepper,
    )
    if user is None or user.status != "ACTIVE" or not valid:
        db.commit()
        raise HTTPException(status_code=400, detail="The reset code is invalid or expired")
    user.password_hash = hash_password(payload.new_password)
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    db.commit()
    return MessageResponse(message="Password reset successfully. Please sign in again")


@router.get("/me", response_model=UserResponse)
def get_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserResponse:
    roles, permissions = user_roles_and_permissions(db, current_user.id)
    profile = db.get(CustomerProfile, current_user.id)
    display_name = " ".join(p for p in [profile.first_name, profile.last_name] if p) if profile else None
    return UserResponse(
        display_name=display_name or None,
        id=current_user.id,
        phone_e164=current_user.phone_e164,
        email=current_user.email,
        status=current_user.status,
        roles=roles,
        permissions=permissions,
    )
