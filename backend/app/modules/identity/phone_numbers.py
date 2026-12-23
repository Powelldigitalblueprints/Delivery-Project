"""Phone-number parsing and normalization for Ghanaian accounts."""

import phonenumbers
from phonenumbers import PhoneNumberFormat, PhoneNumberType


class InvalidPhoneNumber(ValueError):
    """Raised when a supplied phone number is not a valid Ghanaian mobile number."""


def normalize_ghana_mobile_number(value: str) -> str:
    """Return a valid Ghanaian mobile number in E.164 format.

    Local numbers such as 0241234567 and international numbers such as
    +233241234567 are accepted. Non-Ghanaian numbers and fixed lines are rejected.
    """
    candidate = value.strip()
    if not candidate:
        raise InvalidPhoneNumber("Phone number is required")

    try:
        parsed = phonenumbers.parse(candidate, "GH")
    except phonenumbers.NumberParseException as exc:
        raise InvalidPhoneNumber("Enter a valid Ghanaian mobile number") from exc

    if parsed.extension or phonenumbers.region_code_for_number(parsed) != "GH":
        raise InvalidPhoneNumber("Enter a valid Ghanaian mobile number")

    if not phonenumbers.is_valid_number(parsed):
        raise InvalidPhoneNumber("Enter a valid Ghanaian mobile number")

    if phonenumbers.number_type(parsed) != PhoneNumberType.MOBILE:
        raise InvalidPhoneNumber("A Ghanaian mobile number is required")

    return phonenumbers.format_number(parsed, PhoneNumberFormat.E164)
