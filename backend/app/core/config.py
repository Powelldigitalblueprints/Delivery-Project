from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Project Delivery API"
    app_env: str = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    host: str = "0.0.0.0"
    port: int = 8000
    database_url: str = "postgresql+psycopg://delivery:delivery@localhost:5432/delivery"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str | None = None
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    otp_pepper: str | None = None
    notification_encryption_key: str | None = None
    otp_ttl_seconds: int = 300
    otp_cooldown_seconds: int = 60
    otp_hourly_limit: int = 5
    arkesel_api_key: str | None = None
    arkesel_sender_id: str | None = None
    arkesel_sandbox: bool = True
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]
    log_level: str = "INFO"

    # Courier pricing (slice 3). Defaults are Abdul's aggressive set of
    # 2026-12-23; every quote snapshots the values it used, so changing
    # these never reprices an existing quote or order. Money is pesewas.
    courier_pricing_version: str = "aggressive-v1"
    courier_base_fare_pesewas: int = 1000
    courier_per_km_pesewas: int = 200
    courier_minimum_fare_pesewas: int = 1600
    courier_cancel_fee_en_route_pesewas: int = 800
    courier_wait_free_minutes: int = 5
    courier_wait_per_minute_pesewas: int = 40
    courier_wait_cap_pesewas: int = 800
    courier_rider_share_percent: int = 85
    courier_rider_minimum_pesewas: int = 1400
    # Straight-line distance is multiplied by this road factor until a
    # routing provider is chosen (decision D8).
    courier_road_factor: float = 1.3
    courier_quote_ttl_seconds: int = 600
    # Pepper for hashing pickup codes / delivery PINs. Falls back to
    # otp_pepper when unset; confirm refuses to run without either.
    delivery_code_pepper: str | None = None

    # Dispatch (slice 4, decision D5 settled 2026-12-23): sequential
    # offers, 25-second offer expiry, search rings widening 2/4/7 km,
    # 10-minute no-rider expiry. No surge (D6) and no COD-amount gating
    # (D9) in v1. All values are config, changeable without code.
    dispatch_offer_expiry_seconds: int = 25
    dispatch_ring_radii_m: list[int] = [2000, 4000, 7000]
    dispatch_search_timeout_seconds: int = 600
    dispatch_location_freshness_seconds: int = 60
    dispatch_location_history_throttle_seconds: int = 30
    dispatch_sweep_batch_size: int = 100

    # Rider job flow (slice 5): pickup-code / delivery-PIN attempts are
    # capped, then the code locks until support unlocks it (design §2).
    job_code_max_attempts: int = 5

    # Tracking (slice 6, design §4): recipient share links expire and
    # can be revoked/rotated by the sender; live position is labelled
    # stale past the threshold and no ETA is served from stale fixes.
    # ETA speed is an Accra-average assumption until D8 picks a router.
    tracking_share_link_ttl_hours: int = 72
    tracking_location_stale_seconds: int = 120
    tracking_eta_speed_kmh: float = 25.0
    tracking_ws_poll_seconds: float = 5.0
    # Public base for share links in SMS, e.g. https://track.example.com
    # (link becomes {base}/track/{token}); unset = token only, no URL.
    tracking_share_base_url: str | None = None

    @field_validator("api_v1_prefix")
    @classmethod
    def normalise_api_prefix(cls, value: str) -> str:
        value = "/" + value.strip("/")
        if value == "/":
            raise ValueError("API prefix cannot be empty")
        return value

    @field_validator("app_env")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        allowed = {"development", "test", "staging", "production"}
        if value not in allowed:
            raise ValueError(f"APP_ENV must be one of {sorted(allowed)}")
        return value

    @field_validator("otp_pepper", "delivery_code_pepper")
    @classmethod
    def validate_peppers(cls, value: str | None, info) -> str | None:
        if value == "":
            return None
        if value is not None and len(value.encode("utf-8")) < 32:
            raise ValueError(f"{info.field_name.upper()} must contain at least 32 bytes")
        return value

    @field_validator("notification_encryption_key")
    @classmethod
    def validate_notification_encryption_key(cls, value: str | None) -> str | None:
        if value == "":
            return None
        if value is not None:
            from cryptography.fernet import Fernet
            try:
                Fernet(value.encode("ascii"))
            except (ValueError, TypeError, UnicodeEncodeError) as exc:
                raise ValueError("NOTIFICATION_ENCRYPTION_KEY must be a valid Fernet key") from exc
        return value

    @field_validator("otp_ttl_seconds", "otp_hourly_limit")
    @classmethod
    def validate_positive_otp_setting(cls, value: int) -> int:
        if value < 1:
            raise ValueError("OTP settings must be positive")
        return value

    @field_validator("otp_cooldown_seconds")
    @classmethod
    def validate_otp_cooldown(cls, value: int) -> int:
        if value < 0:
            raise ValueError("OTP cooldown cannot be negative")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
