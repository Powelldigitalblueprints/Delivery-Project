"""Security primitives for passwords and one-time verification codes."""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password with Argon2id using the library's current safe defaults."""
    if not password:
        raise ValueError("Password cannot be empty")
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a password without exposing hash-format or mismatch details."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        return False


def generate_otp() -> str:
    """Generate a cryptographically secure six-digit verification code."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(
    code: str,
    *,
    destination: str,
    purpose: str,
    pepper: str,
) -> str:
    """Create a keyed OTP digest suitable for storage instead of the raw code."""
    if len(pepper.encode("utf-8")) < 32:
        raise ValueError("OTP pepper must contain at least 32 bytes")
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        raise ValueError("OTP must be a six-digit code")
    message = f"{purpose}:{destination}:{code}".encode("utf-8")
    return hmac.new(pepper.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_otp(
    code: str,
    stored_hash: str,
    *,
    destination: str,
    purpose: str,
    pepper: str,
) -> bool:
    """Compare a submitted code with its stored digest in constant time."""
    try:
        candidate = hash_otp(
            code,
            destination=destination,
            purpose=purpose,
            pepper=pepper,
        )
    except ValueError:
        return False
    return hmac.compare_digest(candidate, stored_hash)
