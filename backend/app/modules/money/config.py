"""Money configuration (slice 7, design §5).

Decisions D4 (liability), D6 (surge) and D9 (COD limits) were settled
2026-12-23: Abdul took the decision brief's recommended package. The
defaults below are those settled values, env-overridable so a future
change needs no code change.
Settled pricing (base GH₵10, GH₵2/km, min GH₵16, cancel GH₵8, wait
GH₵0.40/min cap GH₵8 after 5 free minutes, return fare same formula
capped at the original, rider 85% min GH₵14) lives in courier pricing
and is snapshotted per quote. All money is integer pesewas.
"""

from dataclasses import dataclass

from app.core.config import Settings


@dataclass(frozen=True)
class MoneyConfig:
    # Provider: only the fake MoMo stub is implemented in v1; a live
    # provider plugs in behind app.modules.money.providers.
    payment_provider: str = "fake"
    payment_webhook_secret: str | None = None
    payment_intent_ttl_seconds: int = 900
    bachs_enabled: bool = False
    bachs_api_key: str | None = None
    bachs_webhook_secret: str | None = None
    bachs_webhook_secret_prev: str | None = None
    bachs_base_url: str = "https://api.bachs.io"
    bachs_fee_bps: int = 350
    bachs_success_url: str | None = None
    bachs_cancel_url: str | None = None
    bachs_timeout_seconds: float = 15.0
    payment_reconcile_after_seconds: int = 120
    rider_payout_minimum_pesewas: int = 0

    # Decision D4 settled 2026-12-23 (recommended package): accept declared value <= GH₵500,
    # included cover to GH₵250, optional protection 3% (min GH₵5) to
    # full declared value up to GH₵2,000, 3-business-day claim window,
    # GH₵0.50/order claims reserve levy.
    liability_max_declared_pesewas: int = 50000
    liability_included_cover_pesewas: int = 25000
    liability_protection_rate_bps: int = 300
    liability_protection_min_pesewas: int = 500
    liability_protected_max_declared_pesewas: int = 200000
    claim_window_business_days: int = 3
    claims_reserve_per_order_pesewas: int = 50

    # Decision D6 settled 2026-12-23 (recommended package): no surge at launch, multiplier in
    # config at 1.0, capped 1.25x only on expiry-rate evidence.
    surge_enabled: bool = False
    surge_multiplier: float = 1.0
    surge_max_multiplier: float = 1.25
    surge_review_expiry_rate: float = 0.15

    # Decision D9 settled 2026-12-23 (recommended package): cash COD <= GH₵500/order, rider
    # outstanding cash cap GH₵1,000, remit same day by 22:00 (within
    # 4 hours once the cap is hit), new-rider probation GH₵200/GH₵500
    # for the first 20 deliveries or 7 days (whichever later), GH₵2.00
    # cash-COD fee split GH₵1 rider / GH₵1 platform, COD_MOMO
    # <= GH₵2,000; Bachs 3.5% fee is sender-borne (F-D4).
    cod_cash_max_per_order_pesewas: int = 50000
    cod_rider_cash_cap_pesewas: int = 100000
    cod_remit_deadline_time: str = "22:00"
    cod_remit_after_cap_hours: int = 4
    cod_fee_pesewas: int = 200
    cod_fee_rider_share_pesewas: int = 100
    cod_momo_max_per_order_pesewas: int = 200000
    cod_probation_deliveries: int = 20
    cod_probation_days: int = 7
    cod_probation_max_per_order_pesewas: int = 20000
    cod_probation_cash_cap_pesewas: int = 50000

    @classmethod
    def from_settings(cls, settings: Settings) -> "MoneyConfig":
        return cls(
            payment_provider=settings.payment_provider,
            payment_webhook_secret=settings.payment_webhook_secret,
            payment_intent_ttl_seconds=settings.payment_intent_ttl_seconds,
            bachs_enabled=settings.bachs_enabled,
            bachs_api_key=settings.bachs_api_key,
            bachs_webhook_secret=settings.bachs_webhook_secret,
            bachs_webhook_secret_prev=settings.bachs_webhook_secret_prev,
            bachs_base_url=settings.bachs_base_url,
            bachs_fee_bps=settings.bachs_fee_bps,
            bachs_success_url=settings.bachs_success_url,
            bachs_cancel_url=settings.bachs_cancel_url,
            bachs_timeout_seconds=settings.bachs_timeout_seconds,
            payment_reconcile_after_seconds=settings.payment_reconcile_after_seconds,
            rider_payout_minimum_pesewas=settings.rider_payout_minimum_pesewas,
            liability_max_declared_pesewas=settings.liability_max_declared_pesewas,
            liability_included_cover_pesewas=(
                settings.liability_included_cover_pesewas
            ),
            liability_protection_rate_bps=settings.liability_protection_rate_bps,
            liability_protection_min_pesewas=(
                settings.liability_protection_min_pesewas
            ),
            liability_protected_max_declared_pesewas=(
                settings.liability_protected_max_declared_pesewas
            ),
            claim_window_business_days=settings.claim_window_business_days,
            claims_reserve_per_order_pesewas=(
                settings.claims_reserve_per_order_pesewas
            ),
            surge_enabled=settings.surge_enabled,
            surge_multiplier=settings.surge_multiplier,
            surge_max_multiplier=settings.surge_max_multiplier,
            surge_review_expiry_rate=settings.surge_review_expiry_rate,
            cod_cash_max_per_order_pesewas=settings.cod_cash_max_per_order_pesewas,
            cod_rider_cash_cap_pesewas=settings.cod_rider_cash_cap_pesewas,
            cod_remit_deadline_time=settings.cod_remit_deadline_time,
            cod_remit_after_cap_hours=settings.cod_remit_after_cap_hours,
            cod_fee_pesewas=settings.cod_fee_pesewas,
            cod_fee_rider_share_pesewas=settings.cod_fee_rider_share_pesewas,
            cod_momo_max_per_order_pesewas=settings.cod_momo_max_per_order_pesewas,
            cod_probation_deliveries=settings.cod_probation_deliveries,
            cod_probation_days=settings.cod_probation_days,
            cod_probation_max_per_order_pesewas=(
                settings.cod_probation_max_per_order_pesewas
            ),
            cod_probation_cash_cap_pesewas=settings.cod_probation_cash_cap_pesewas,
        )

    def cod_fee_for(self, payment_method: str) -> int:
        """Cash COD carries the flat fee; COD_MOMO and prepaid do not."""
        return self.cod_fee_pesewas if payment_method == "COD_CASH" else 0

    def cod_limit_for(self, payment_method: str) -> int | None:
        if payment_method == "COD_CASH":
            return self.cod_cash_max_per_order_pesewas
        if payment_method == "COD_MOMO":
            return self.cod_momo_max_per_order_pesewas
        return None

    # --- Slice 8 claims helpers (Decision D4 settled 2026-12-23 (recommended package)) ------

    def declared_value_cap_for(self, *, protection_selected: bool) -> int:
        """Acceptance cap: protected parcels may declare more (D4)."""
        if protection_selected:
            return self.liability_protected_max_declared_pesewas
        return self.liability_max_declared_pesewas

    def protection_fee_for(self, declared_value_pesewas: int) -> int:
        """3% of declared value, minimum GH₵5, rounded up (D4)."""
        raw = declared_value_pesewas * self.liability_protection_rate_bps
        fee = -(-raw // 10000)  # ceil to the pesewa, never undercharge
        return max(self.liability_protection_min_pesewas, fee)

    def cover_cap_for(
        self, *, declared_value_pesewas: int, protection_selected: bool
    ) -> int:
        """Goods cover cap: included cover, or full declared value when
        protection was bought (still bounded by the protected cap).
        Declared value binds both ways (brief worked example)."""
        if protection_selected:
            return min(
                declared_value_pesewas,
                self.liability_protected_max_declared_pesewas,
            )
        return min(declared_value_pesewas, self.liability_included_cover_pesewas)


    def provider_fee_for(self, amount_pesewas: int) -> int:
        """Estimated Bachs Ghana MoMo fee, rounded half-up to pesewa."""
        if self.payment_provider != "bachs":
            return 0
        return (amount_pesewas * self.bachs_fee_bps + 5000) // 10000
