import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_api_prefix_is_normalised() -> None:
    assert Settings(api_v1_prefix="api/v1").api_v1_prefix == "/api/v1"


def test_invalid_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production-ish")
