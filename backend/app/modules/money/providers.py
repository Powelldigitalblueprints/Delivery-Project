"""Payment provider interface + fake MoMo stub (slice 7).

No live provider, keys or network calls exist in v1. A real MoMo
provider (e.g. an aggregator) implements ``PaymentProvider`` and is
selected by ``PAYMENT_PROVIDER`` config; until then only the in-process
fake is available and any other configured name fails closed.

Webhook verification is part of the interface: the fake signs the raw
body with HMAC-SHA256 (header ``x-fake-signature``, hex digest) using
the configured webhook secret, mirroring how real providers sign.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Protocol
from uuid import uuid4


class ProviderError(Exception):
    code = "PROVIDER_ERROR"
    status_code = 502


class ProviderNotConfigured(ProviderError):
    code = "PROVIDER_NOT_CONFIGURED"
    status_code = 503


class WebhookVerificationError(ProviderError):
    code = "WEBHOOK_VERIFICATION_FAILED"
    status_code = 401


@dataclass(frozen=True)
class ProviderIntent:
    provider_reference: str
    status: str  # REQUIRES_PAYMENT | PROCESSING | CAPTURED | FAILED
    instructions: str | None = None


@dataclass(frozen=True)
class WebhookEvent:
    provider_event_id: str
    event_type: str  # payment.captured | payment.failed
    provider_reference: str
    amount_pesewas: int
    currency: str = "GHS"
    raw: dict | None = None


class PaymentProvider(Protocol):
    name: str

    def create_intent(
        self,
        *,
        amount_pesewas: int,
        currency: str,
        purpose: str,
        order_reference: str,
        payer_phone_e164: str | None,
    ) -> ProviderIntent:
        """Ask the provider to collect ``amount_pesewas`` from the payer."""

    def verify_webhook(self, *, headers: dict, body: bytes) -> WebhookEvent:
        """Verify signature and parse a webhook; raise on any mismatch."""

    def refund(
        self, *, provider_reference: str | None, amount_pesewas: int, reason: str
    ) -> str:
        """Execute a refund; return the provider refund reference."""

    def payout(
        self, *, amount_pesewas: int, destination: str, reference: str
    ) -> str:
        """Execute a payout; return the provider payout reference."""


class FakeMoMoProvider:
    """Deterministic in-process stub. Moves no money, calls no network.

    Capture is simulated by delivering a signed webhook (see
    ``signed_capture_webhook``), exactly the path a live provider's
    callback would take, so replay/idempotency behaviour is real.
    """

    name = "fake"

    def __init__(self, webhook_secret: str | None) -> None:
        self._webhook_secret = webhook_secret

    def create_intent(
        self,
        *,
        amount_pesewas: int,
        currency: str,
        purpose: str,
        order_reference: str,
        payer_phone_e164: str | None,
    ) -> ProviderIntent:
        if amount_pesewas <= 0:
            raise ProviderError("Payment amount must be positive")
        return ProviderIntent(
            provider_reference=f"fake_momo_{uuid4().hex}",
            status="REQUIRES_PAYMENT",
            instructions=(
                "Approve the MoMo prompt on your phone "
                f"(order {order_reference})."
            ),
        )

    def _signature(self, body: bytes) -> str:
        if not self._webhook_secret:
            raise ProviderNotConfigured(
                "PAYMENT_WEBHOOK_SECRET is not configured; "
                "webhooks cannot be verified"
            )
        return hmac.new(
            self._webhook_secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()

    def verify_webhook(self, *, headers: dict, body: bytes) -> WebhookEvent:
        provided = headers.get("x-fake-signature") or headers.get(
            "X-Fake-Signature"
        )
        if not provided or not hmac.compare_digest(
            provided, self._signature(body)
        ):
            raise WebhookVerificationError("Webhook signature does not verify")
        try:
            payload = json.loads(body.decode("utf-8"))
            return WebhookEvent(
                provider_event_id=str(payload["event_id"]),
                event_type=str(payload["event_type"]),
                provider_reference=str(payload["provider_reference"]),
                amount_pesewas=int(payload["amount_pesewas"]),
                currency=str(payload.get("currency", "GHS")),
                raw=payload,
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookVerificationError(
                "Webhook payload is malformed"
            ) from exc

    def signed_capture_webhook(
        self,
        *,
        provider_reference: str,
        amount_pesewas: int,
        event_id: str | None = None,
        event_type: str = "payment.captured",
    ) -> tuple[dict, bytes]:
        """Build a correctly signed webhook (tests / local simulation)."""
        payload = {
            "event_id": event_id or f"fake_evt_{uuid4().hex}",
            "event_type": event_type,
            "provider_reference": provider_reference,
            "amount_pesewas": amount_pesewas,
            "currency": "GHS",
        }
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        return {"x-fake-signature": self._signature(body)}, body

    def refund(
        self, *, provider_reference: str | None, amount_pesewas: int, reason: str
    ) -> str:
        if amount_pesewas <= 0:
            raise ProviderError("Refund amount must be positive")
        return f"fake_refund_{uuid4().hex}"

    def payout(
        self, *, amount_pesewas: int, destination: str, reference: str
    ) -> str:
        if amount_pesewas < 0:
            raise ProviderError("Payout amount cannot be negative")
        return f"fake_payout_{uuid4().hex}"


def get_provider(name: str, webhook_secret: str | None) -> PaymentProvider:
    if name == FakeMoMoProvider.name:
        return FakeMoMoProvider(webhook_secret)
    raise ProviderNotConfigured(
        f"Payment provider '{name}' is not implemented; "
        "only the fake MoMo stub exists in v1"
    )
