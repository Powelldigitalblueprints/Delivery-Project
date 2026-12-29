from functools import lru_cache

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # hide_input_in_errors: settings hold secrets (FCM JSON, VAPID
    # keys); a validation error must never echo them into logs.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True)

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

    # Public API docs (Swagger UI / ReDoc / OpenAPI schema). Unset =
    # on only in development/test, OFF in staging/production so the
    # deployed API does not publish its full surface. Set
    # ENABLE_API_DOCS=true/false to force either way.
    enable_api_docs: bool | None = None

    # Per-IP rate limiting on the sensitive surfaces (login/OTP,
    # recipient tracking, uploads); see app.core.middleware. In-process
    # counters suit the single-instance pilot. Defaults are generous
    # (shared/carrier NATs) and every value is env-tunable;
    # RATE_LIMIT_ENABLED=false is the emergency off switch.
    # RATE_LIMIT_TRUST_PROXY_HEADERS=true only behind a proxy that
    # appends X-Forwarded-For (Render); never when directly exposed,
    # or clients could spoof their bucket key.
    rate_limit_enabled: bool = True
    rate_limit_window_seconds: int = 60
    rate_limit_auth_max_requests: int = 60
    rate_limit_tracking_max_requests: int = 300
    rate_limit_uploads_max_requests: int = 120
    rate_limit_trust_proxy_headers: bool = False

    @property
    def api_docs_enabled(self) -> bool:
        if self.enable_api_docs is not None:
            return self.enable_api_docs
        return self.app_env in {"development", "test"}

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
    # Straight-line distance is multiplied by this road factor on the
    # labelled fallback (decision D8; routing below).
    courier_road_factor: float = 1.3
    courier_quote_ttl_seconds: int = 600
    # Pepper for hashing pickup codes / delivery PINs. Falls back to
    # otp_pepper when unset; confirm refuses to run without either.
    delivery_code_pepper: str | None = None
    # Sender code reissue (lost pickup code / delivery PIN): capped per
    # order with a cooldown so codes cannot be brute-force cycled.
    courier_code_reissue_max: int = 3
    courier_code_reissue_cooldown_seconds: int = 60

    # Dispatch (slice 4, decision D5 settled 2026-12-23): sequential
    # offers, 25-second offer expiry, search rings widening 2/4/7 km,
    # 10-minute no-rider expiry. No surge at launch (D6 settled
    # 2026-12-23); COD-amount gating (D9, settled 2026-12-23) lives in
    # the money config below. All values are config.
    dispatch_offer_expiry_seconds: int = 25
    dispatch_ring_radii_m: list[int] = [2000, 4000, 7000]
    dispatch_search_timeout_seconds: int = 600
    dispatch_location_freshness_seconds: int = 60
    dispatch_location_history_throttle_seconds: int = 30
    dispatch_sweep_batch_size: int = 100
    # Expired (unseen) offers may be re-offered to the same rider after
    # this cooldown when nobody else is eligible; declines never re-offer.
    dispatch_reoffer_cooldown_seconds: int = 60

    # Rider job flow (slice 5): pickup-code / delivery-PIN attempts are
    # capped, then the code locks until support unlocks it (design §2).
    job_code_max_attempts: int = 5

    # Tracking (slice 6, design §4): recipient share links expire and
    # can be revoked/rotated by the sender; live position is labelled
    # stale past the threshold and no ETA is served from stale fixes.
    # ETA speed is the Accra-average assumption for the labelled
    # straight-line fallback ETA; routed ETA uses OSRM duration (D8).
    tracking_share_link_ttl_hours: int = 72
    tracking_location_stale_seconds: int = 120
    tracking_eta_speed_kmh: float = 25.0
    tracking_ws_poll_seconds: float = 5.0
    # Public base for share links in SMS, e.g. https://yenkopa.com
    # (link becomes {base}/t/{token}, the FRONTEND tracking route;
    # the API polling route stays /api/v1/track/{token}).
    # Unset = token only, no URL.
    tracking_share_base_url: str | None = None

    # Private object storage (rider documents / proof photos).
    # Default "none": presign endpoints fail closed 501
    # (app.modules.storage) instead of inventing public URLs.
    # "s3" = any S3-compatible private bucket (Cloudflare R2 /
    # Backblaze B2 / AWS S3 by env only); incomplete config also
    # fails closed. Abdul enters keys in the deployment environment
    # himself — never in git. Bucket-scoped, least-privilege keys.
    storage_provider: str = "none"
    storage_bucket: str | None = None
    # R2: https://<account_id>.r2.cloudflarestorage.com
    # B2: https://s3.<region>.backblazeb2.com
    # AWS: leave unset, set storage_region. Must be https://
    # (http://localhost allowed for local dev/test only).
    storage_endpoint_url: str | None = None
    storage_region: str = "auto"  # R2: auto; B2/AWS: bucket region
    storage_access_key_id: str | None = None
    storage_secret_access_key: str | None = None
    # Clamped to 60-3600s in app.modules.storage whatever is set.
    storage_presign_ttl_seconds: int = 900
    storage_force_path_style: bool = False

    # Money / COD. F5 Bachs is config-gated and disabled by default;
    # Abdul enters keys/secrets in the deployment environment himself.
    payment_provider: str = "fake"
    payment_webhook_secret: str | None = None
    payment_intent_ttl_seconds: int = 900
    bachs_enabled: bool = False
    bachs_api_key: str | None = None
    bachs_webhook_secret: str | None = None
    bachs_webhook_secret_prev: str | None = None
    bachs_base_url: str = "https://api.bachs.io"
    bachs_fee_bps: int = 350  # Ghana MoMo 3.5%, no cap (docs 2026-12-15)
    bachs_success_url: str | None = None
    bachs_cancel_url: str | None = None
    bachs_timeout_seconds: float = 15.0
    payment_reconcile_after_seconds: int = 120
    rider_payout_minimum_pesewas: int = 0

    # Decision D4 settled 2026-12-23 (Abdul took the brief's recommended
    # liability package): values below are env-overridable config
    # defaults. Money is pesewas.
    liability_max_declared_pesewas: int = 50000  # GH₵500 acceptance cap
    liability_included_cover_pesewas: int = 25000  # GH₵250 included cover
    liability_protection_rate_bps: int = 300  # 3% optional protection
    liability_protection_min_pesewas: int = 500  # GH₵5 minimum
    liability_protected_max_declared_pesewas: int = 200000  # GH₵2,000
    claim_window_business_days: int = 3
    claims_reserve_per_order_pesewas: int = 50  # GH₵0.50/order reserve

    # Decision D6 settled 2026-12-23 (recommended package): no surge at
    # launch. The multiplier exists in config at 1.0 and surge is
    # disabled; cap 1.25x and the 15% review trigger gate any future use.
    surge_enabled: bool = False
    surge_multiplier: float = 1.0
    surge_max_multiplier: float = 1.25
    surge_review_expiry_rate: float = 0.15

    # Decision D9 settled 2026-12-23 (recommended package): COD values
    # below are env-overridable config defaults. Cash COD is capped and priced;
    # COD_MOMO recipient pays exact total; sender bears Bachs 3.5% fee
    # deducted from sender payable (F-D4). Remittance deadline is Africa/Accra local time
    # (UTC+0, no DST). Money is pesewas.
    cod_cash_max_per_order_pesewas: int = 50000  # GH₵500/order
    cod_rider_cash_cap_pesewas: int = 100000  # GH₵1,000 outstanding
    cod_remit_deadline_time: str = "22:00"
    cod_remit_after_cap_hours: int = 4
    cod_fee_pesewas: int = 200  # GH₵2.00 flat, cash COD only
    cod_fee_rider_share_pesewas: int = 100  # GH₵1.00 rider handling bonus
    cod_momo_max_per_order_pesewas: int = 200000  # GH₵2,000/order
    cod_probation_deliveries: int = 20
    cod_probation_days: int = 7
    cod_probation_max_per_order_pesewas: int = 20000  # GH₵200/order
    cod_probation_cash_cap_pesewas: int = 50000  # GH₵500 outstanding

    # Free-pilot deployment (Abdul, 2026-12-24: Netlify free + Render
    # free). Render free has no worker/cron/shell, so the pilot runs
    # the dispatch sweep, SMS outbox and Bachs reconciler as threads
    # inside the API process and applies migrations at startup. Both
    # default OFF: paid staging/production keep the separate worker
    # service and explicit migration step. In-process workers assume
    # exactly ONE API instance (Render free enforces that); never
    # enable with multiple instances or alongside the worker service.
    run_workers_in_process: bool = False
    run_migrations_on_startup: bool = False

    # One-shot first-admin bootstrap (no shell on Render free): when
    # set to a Ghana mobile number, startup idempotently grants that
    # already-registered user the seeded 'admin' role. Unset = off.
    # Remove the env var after the grant is logged; leaving it set is
    # a no-op but keeps a standing privilege path in config.
    admin_bootstrap_phone: str | None = None

    # Web Push (VAPID). All three unset/empty = push disabled
    # (fail-closed: config endpoint reports enabled=false, subscribe
    # answers 503, no outbox rows, no worker loop). Abdul generates
    # ONE pair himself and enters it in the deployment environment;
    # never in git/chat. See docs/web-push.md. Public key is the
    # base64url applicationServerKey; private key accepts base64url
    # raw scalar, base64 DER, or PEM (app.modules.push.keys). Subject
    # is the contact URI push services require: mailto: or https:.
    # Routing / ETA (decision D8, pilot-minimal OSRM). FAIL-CLOSED:
    # default "none" = no routing calls at all, quotes price on the
    # labelled straight-line x road-factor estimate and tracking ETA
    # is the labelled straight-line estimate. "osrm" enables the OSRM
    # API at routing_base_url (public demo by default: reasonable
    # non-commercial use, <=1 req/s, no guarantees, attribution
    # required — see app.modules.routing / docs/routing-eta.md).
    # Abdul flips this in the deployment environment himself; a
    # self-hosted/commercial OSRM endpoint is the production path.
    routing_provider: str = "none"  # none | osrm
    routing_base_url: str = "https://router.project-osrm.org"
    routing_timeout_seconds: float = 2.5
    routing_cache_ttl_seconds: float = 300.0
    # Pacing between outbound routing calls (public-demo ceiling is
    # 1 req/s; lower only for a self-hosted endpoint).
    routing_min_interval_seconds: float = 1.05

    vapid_public_key: str | None = None
    vapid_private_key: str | None = None
    vapid_subject: str | None = None

    # FCM (Android native push), env-only, fail-closed: both unset =
    # no device-token registration and no FCM sends; web push and SMS
    # are unaffected. FCM_SERVICE_ACCOUNT_JSON is the full Firebase
    # service-account JSON pasted into Render by Abdul himself —
    # never in git/chat/logs. See docs/android.md.
    fcm_project_id: str | None = None
    fcm_service_account_json: str | None = None

    @property
    def fcm_enabled(self) -> bool:
        return bool(self.fcm_project_id and self.fcm_service_account_json)

    @field_validator("fcm_project_id", "fcm_service_account_json")
    @classmethod
    def _blank_fcm_is_unset(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip()

    @model_validator(mode="after")
    def _validate_fcm(self) -> "Settings":
        # Incomplete set stays disabled (fail-closed); a present but
        # malformed service-account JSON fails loudly at startup
        # rather than silently never sending. The JSON itself is
        # never echoed in the error.
        if self.fcm_service_account_json is not None:
            import json

            try:
                parsed = json.loads(self.fcm_service_account_json)
            except ValueError:
                raise ValueError(
                    "FCM_SERVICE_ACCOUNT_JSON is not valid JSON"
                ) from None
            if not isinstance(parsed, dict) or not all(
                isinstance(parsed.get(k), str) and parsed[k]
                for k in ("client_email", "private_key")
            ):
                raise ValueError(
                    "FCM_SERVICE_ACCOUNT_JSON must be a Firebase "
                    "service-account JSON with client_email and private_key"
                )
        return self

    @property
    def web_push_enabled(self) -> bool:
        return bool(
            self.vapid_public_key and self.vapid_private_key and self.vapid_subject
        )

    @field_validator("vapid_public_key", "vapid_private_key", "vapid_subject")
    @classmethod
    def _blank_vapid_is_unset(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip()

    @model_validator(mode="after")
    def _validate_vapid(self) -> "Settings":
        # Malformed/mismatched values fail loudly at startup; a merely
        # INCOMPLETE set stays disabled (fail-closed) so placeholders
        # can be added to the environment before keys exist.
        if self.vapid_subject is not None and not (
            self.vapid_subject.startswith("mailto:")
            or self.vapid_subject.startswith("https://")
        ):
            raise ValueError("VAPID_SUBJECT must start with mailto: or https://")
        if self.vapid_public_key is not None or self.vapid_private_key is not None:
            from app.modules.push.keys import (
                parse_private_key,
                parse_public_key,
                validate_key_pair,
            )

            if self.vapid_public_key is not None:
                parse_public_key(self.vapid_public_key)
            if self.vapid_private_key is not None:
                parse_private_key(self.vapid_private_key)
            if self.vapid_public_key is not None and self.vapid_private_key is not None:
                validate_key_pair(self.vapid_public_key, self.vapid_private_key)
        return self

    @field_validator("admin_bootstrap_phone")
    @classmethod
    def validate_admin_bootstrap_phone(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        from app.modules.identity.phone_numbers import normalize_ghana_mobile_number

        # Invalid config fails loudly at startup rather than silently
        # never granting (normalize raises ValueError subclass).
        return normalize_ghana_mobile_number(value)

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

    @field_validator("routing_provider")
    @classmethod
    def validate_routing_provider(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"none", "osrm"}:
            raise ValueError("ROUTING_PROVIDER must be 'none' or 'osrm'")
        return value

    @field_validator("routing_base_url")
    @classmethod
    def validate_routing_base_url(cls, value: str) -> str:
        from urllib.parse import urlparse

        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        # Coordinates leave the process: https only, except a local
        # self-hosted OSRM in development/test.
        local = parsed.hostname in {"localhost", "127.0.0.1"}
        if parsed.scheme != "https" and not (local and parsed.scheme == "http"):
            raise ValueError("ROUTING_BASE_URL must be https:// (http://localhost only)")
        if not parsed.hostname:
            raise ValueError("ROUTING_BASE_URL must include a host")
        return value

    @field_validator(
        "routing_timeout_seconds",
        "routing_cache_ttl_seconds",
        "routing_min_interval_seconds",
    )
    @classmethod
    def validate_routing_numbers(cls, value: float, info) -> float:
        bounds = {
            "routing_timeout_seconds": (0.1, 10.0),
            "routing_cache_ttl_seconds": (0.0, 3600.0),
            "routing_min_interval_seconds": (0.0, 60.0),
        }
        low, high = bounds[info.field_name]
        if not low <= value <= high:
            raise ValueError(
                f"{info.field_name.upper()} must be between {low} and {high}"
            )
        return value

    @field_validator(
        "rate_limit_window_seconds",
        "rate_limit_auth_max_requests",
        "rate_limit_tracking_max_requests",
        "rate_limit_uploads_max_requests",
    )
    @classmethod
    def validate_rate_limit_settings(cls, value: int, info) -> int:
        if value < 1:
            raise ValueError(f"{info.field_name.upper()} must be positive")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
