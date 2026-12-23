"""Pickup code and delivery PIN generation/hashing (design §1).

Codes are 4 digits, generated with ``secrets`` and stored only as a keyed
HMAC digest (pepper, like OTP hashing). The plain code is returned once,
at confirm, to the sender; the delivery PIN is also SMS'd to the
recipient. Verification (attempt caps, exception path) is slice 5.
"""

import hashlib
import hmac
import secrets

PURPOSE_PICKUP_CODE = "courier_pickup_code"
PURPOSE_DELIVERY_PIN = "courier_delivery_pin"


def generate_code() -> str:
    """Generate a cryptographically secure 4-digit code."""
    return f"{secrets.randbelow(10_000):04d}"


def hash_code(code: str, *, purpose: str, order_reference: str, pepper: str) -> str:
    """Create a keyed digest suitable for storage instead of the raw code."""
    if len(pepper.encode("utf-8")) < 32:
        raise ValueError("Delivery code pepper must contain at least 32 bytes")
    if len(code) != 4 or not code.isascii() or not code.isdigit():
        raise ValueError("Code must be four digits")
    message = f"{purpose}:{order_reference}:{code}".encode()
    return hmac.new(pepper.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_code(
    code: str,
    stored_hash: str,
    *,
    purpose: str,
    order_reference: str,
    pepper: str,
) -> bool:
    """Compare a submitted code with its stored digest in constant time."""
    try:
        candidate = hash_code(
            code, purpose=purpose, order_reference=order_reference, pepper=pepper
        )
    except ValueError:
        return False
    return hmac.compare_digest(candidate, stored_hash)
