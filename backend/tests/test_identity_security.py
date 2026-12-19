import pytest

from app.modules.identity.phone_numbers import (
    InvalidPhoneNumber,
    normalize_ghana_mobile_number,
)
from app.modules.identity.security import (
    generate_otp,
    hash_otp,
    hash_password,
    verify_otp,
    verify_password,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0241234567", "+233241234567"),
        ("+233241234567", "+233241234567"),
        ("233241234567", "+233241234567"),
    ],
)
def test_ghana_mobile_number_is_normalized(value: str, expected: str) -> None:
    assert normalize_ghana_mobile_number(value) == expected


@pytest.mark.parametrize("value", ["", "12345", "+2348012345678", "0302123456"])
def test_invalid_or_non_mobile_numbers_are_rejected(value: str) -> None:
    with pytest.raises(InvalidPhoneNumber):
        normalize_ghana_mobile_number(value)


def test_password_hash_and_verification() -> None:
    password_hash = hash_password("Correct-Horse-Battery-9")
    assert password_hash != "Correct-Horse-Battery-9"
    assert verify_password("Correct-Horse-Battery-9", password_hash)
    assert not verify_password("incorrect", password_hash)


def test_empty_password_is_rejected() -> None:
    with pytest.raises(ValueError):
        hash_password("")


def test_otp_is_six_digits_and_verifies() -> None:
    code = generate_otp()
    assert len(code) == 6
    assert code.isdigit()

    pepper = "test-only-pepper-value-with-more-than-32-bytes"
    stored_hash = hash_otp(
        code,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=pepper,
    )
    assert verify_otp(
        code,
        stored_hash,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=pepper,
    )
    assert not verify_otp(
        "000000" if code != "000000" else "000001",
        stored_hash,
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=pepper,
    )


def test_otp_digest_is_bound_to_destination_and_purpose() -> None:
    pepper = "test-only-pepper-value-with-more-than-32-bytes"
    stored_hash = hash_otp(
        "123456",
        destination="+233241234567",
        purpose="PHONE_VERIFICATION",
        pepper=pepper,
    )
    assert not verify_otp(
        "123456",
        stored_hash,
        destination="+233201234567",
        purpose="PHONE_VERIFICATION",
        pepper=pepper,
    )
    assert not verify_otp(
        "123456",
        stored_hash,
        destination="+233241234567",
        purpose="PASSWORD_RESET",
        pepper=pepper,
    )


def test_otp_rejects_weak_pepper_and_invalid_code() -> None:
    with pytest.raises(ValueError):
        hash_otp(
            "123456",
            destination="+233241234567",
            purpose="PHONE_VERIFICATION",
            pepper="too-short",
        )
    with pytest.raises(ValueError):
        hash_otp(
            "12A456",
            destination="+233241234567",
            purpose="PHONE_VERIFICATION",
            pepper="test-only-pepper-value-with-more-than-32-bytes",
        )
