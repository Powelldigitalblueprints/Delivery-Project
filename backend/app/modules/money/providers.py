"""Payment providers: fake MoMo stub + Bachs hosted checkout (F5).

Bachs is behind config and fails closed unless explicitly enabled with
an API key. No secret has a default. The Bachs client is deliberately
small: create/retrieve checkout, verify webhooks, create refunds.
Rider payouts are manual at pilot and are never sent through Bachs.
"""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Protocol
from uuid import uuid4

import httpx


class ProviderError(Exception):
    code = "PROVIDER_ERROR"
    status_code = 502

    def __init__(self, message: str, *, provider_status: int | None = None):
        super().__init__(message)
        self.provider_status = provider_status


class ProviderNotConfigured(ProviderError):
    code = "PROVIDER_NOT_CONFIGURED"
    status_code = 503


class ProviderDisabled(ProviderError):
    code = "PAYMENT_PROVIDER_DISABLED"
    status_code = 503


class WebhookVerificationError(ProviderError):
    code = "WEBHOOK_VERIFICATION_FAILED"
    status_code = 401


@dataclass(frozen=True)
class ProviderIntent:
    provider_reference: str
    status: str
    instructions: str | None = None
    checkout_id: str | None = None
    checkout_url: str | None = None
    charge_id: str | None = None
    amount_pesewas: int | None = None
    currency: str = "GHS"
    fee_pesewas: int | None = None
    raw: dict | None = None


@dataclass(frozen=True)
class WebhookEvent:
    provider_event_id: str
    event_type: str
    provider_reference: str
    amount_pesewas: int
    currency: str = "GHS"
    raw: dict | None = None
    checkout_id: str | None = None
    charge_id: str | None = None
    fee_pesewas: int | None = None
    refund_reference: str | None = None
    refund_id: str | None = None


class PaymentProvider(Protocol):
    name: str

    def create_intent(
        self, *, amount_pesewas: int, currency: str, purpose: str,
        order_reference: str, payer_phone_e164: str | None,
        reference: str | None = None, expires_in_minutes: int = 15,
        success_url: str | None = None, cancel_url: str | None = None,
        metadata: dict | None = None,
    ) -> ProviderIntent: ...

    def verify_webhook(self, *, headers: dict, body: bytes) -> WebhookEvent: ...

    def retrieve_intent(self, *, checkout_id: str) -> ProviderIntent: ...

    def refund(
        self, *, provider_reference: str | None, amount_pesewas: int,
        reason: str, charge_id: str | None = None,
        reference: str | None = None,
    ) -> str: ...

    def payout(
        self, *, amount_pesewas: int, destination: str, reference: str
    ) -> str: ...


def pesewas_from_decimal(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int((Decimal(str(value)) * 100).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


def decimal_from_pesewas(value: int) -> str:
    return f"{Decimal(value) / Decimal(100):.2f}"


class FakeMoMoProvider:
    name = "fake"

    def __init__(self, webhook_secret: str | None) -> None:
        self._webhook_secret = webhook_secret

    def create_intent(self, *, amount_pesewas, currency, purpose,
                      order_reference, payer_phone_e164, reference=None,
                      expires_in_minutes=15, success_url=None,
                      cancel_url=None, metadata=None) -> ProviderIntent:
        if amount_pesewas <= 0:
            raise ProviderError("Payment amount must be positive")
        ref = f"fake_momo_{uuid4().hex}"
        return ProviderIntent(
            provider_reference=ref, status="REQUIRES_PAYMENT",
            instructions=f"Approve the MoMo prompt on your phone (order {order_reference}).",
            checkout_id=f"fake_chk_{uuid4().hex}",
            checkout_url=f"https://checkout.invalid/fake/{ref}",
            amount_pesewas=amount_pesewas, currency=currency, fee_pesewas=0,
        )

    def retrieve_intent(self, *, checkout_id: str) -> ProviderIntent:
        raise ProviderError("Fake provider has no remote checkout to retrieve")

    def _signature(self, body: bytes) -> str:
        if not self._webhook_secret:
            raise ProviderNotConfigured(
                "PAYMENT_WEBHOOK_SECRET is not configured; webhooks cannot be verified")
        return hmac.new(self._webhook_secret.encode(), body, hashlib.sha256).hexdigest()

    def verify_webhook(self, *, headers: dict, body: bytes) -> WebhookEvent:
        provided = headers.get("x-fake-signature") or headers.get("X-Fake-Signature")
        if not provided or not hmac.compare_digest(provided, self._signature(body)):
            raise WebhookVerificationError("Webhook signature does not verify")
        try:
            payload = json.loads(body.decode())
            return WebhookEvent(
                provider_event_id=str(payload["event_id"]),
                event_type=str(payload["event_type"]),
                provider_reference=str(payload["provider_reference"]),
                amount_pesewas=int(payload["amount_pesewas"]),
                currency=str(payload.get("currency", "GHS")), raw=payload,
                fee_pesewas=int(payload.get("fee_pesewas", 0)),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookVerificationError("Webhook payload is malformed") from exc

    def signed_capture_webhook(self, *, provider_reference, amount_pesewas,
                               event_id=None, event_type="payment.captured"):
        payload = {"event_id": event_id or f"fake_evt_{uuid4().hex}",
                   "event_type": event_type,
                   "provider_reference": provider_reference,
                   "amount_pesewas": amount_pesewas, "currency": "GHS"}
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        return {"x-fake-signature": self._signature(body)}, body

    def refund(self, *, provider_reference, amount_pesewas, reason,
               charge_id=None, reference=None) -> str:
        if amount_pesewas <= 0:
            raise ProviderError("Refund amount must be positive")
        return reference or f"fake_refund_{uuid4().hex}"

    def payout(self, *, amount_pesewas, destination, reference) -> str:
        if amount_pesewas < 0:
            raise ProviderError("Payout amount cannot be negative")
        return f"fake_payout_{uuid4().hex}"


class BachsProvider:
    """Bachs hosted checkout. Pilot may use Powell's account, but with
    separate API access/webhook and YP- references (service layer)."""

    name = "bachs"

    def __init__(
        self, *, api_key: str | None, webhook_secret: str | None,
        webhook_secret_prev: str | None = None,
        base_url: str = "https://api.bachs.io", enabled: bool = False,
        success_url: str | None = None, cancel_url: str | None = None,
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._webhook_secret = webhook_secret
        self._webhook_secret_prev = webhook_secret_prev
        self._base_url = base_url.rstrip("/")
        self._enabled = enabled
        self._success_url = success_url
        self._cancel_url = cancel_url
        self._timeout = timeout_seconds
        self._client = client

    def _require_enabled(self) -> None:
        if not self._enabled:
            raise ProviderDisabled(
                "Bachs is disabled by kill-switch; COD cash remains available")
        if not self._api_key:
            raise ProviderNotConfigured("BACHS_API_KEY is not configured")

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        self._require_enabled()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "User-Agent": "YenkoPa/1.0 (+https://yenkopa.com)",
        }
        try:
            if self._client is not None:
                response = self._client.request(
                    method, f"{self._base_url}{path}", headers=headers,
                    json=payload)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.request(
                        method, f"{self._base_url}{path}", headers=headers,
                        json=payload)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Bachs request failed: {exc.__class__.__name__}") from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code >= 400:
            code = data.get("error_code") or data.get("code") or "BACHS_ERROR"
            message = data.get("message") or data.get("detail") or "Bachs request rejected"
            raise ProviderError(
                f"Bachs {code}: {message}", provider_status=response.status_code)
        if not isinstance(data, dict):
            raise ProviderError("Bachs returned a malformed response")
        return data

    def create_intent(self, *, amount_pesewas, currency, purpose,
                      order_reference, payer_phone_e164, reference=None,
                      expires_in_minutes=15, success_url=None,
                      cancel_url=None, metadata=None) -> ProviderIntent:
        if amount_pesewas <= 0:
            raise ProviderError("Payment amount must be positive")
        if currency != "GHS":
            raise ProviderError("Bachs YenkoPa checkout is GHS only")
        if not reference or not reference.startswith("YP-"):
            raise ProviderError("Bachs reference must be a YP- YenkoPa reference")
        payload: dict[str, Any] = {
            "pricing": {"price_type": "fixed", "currency": "GHS",
                        "amount": decimal_from_pesewas(amount_pesewas)},
            "billing_currency": "GHS",
            "payment_method_types": ["MOMO_GHS"],
            "reference": reference,
            "expires_in_minutes": max(1, min(1440, expires_in_minutes)),
            "metadata": {
                "business": "YenkoPa", "order_reference": order_reference,
                "purpose": purpose, **(metadata or {}),
            },
        }
        success = success_url or self._success_url
        cancel = cancel_url or self._cancel_url
        if success:
            payload["success_url"] = success
        if cancel:
            payload["cancel_url"] = cancel
        data = self._request("POST", "/v1/checkout-sessions", payload)
        checkout_url = data.get("checkout_url")
        checkout_id = data.get("checkout_id") or data.get("id")
        if not checkout_url or not checkout_id:
            raise ProviderError("Bachs checkout response missing checkout_url/id")
        return ProviderIntent(
            provider_reference=reference, status="REQUIRES_PAYMENT",
            instructions="Pay securely by Ghana MoMo on the Bachs checkout page.",
            checkout_id=str(checkout_id), checkout_url=str(checkout_url),
            amount_pesewas=amount_pesewas, currency="GHS", raw=data,
        )

    def retrieve_intent(self, *, checkout_id: str) -> ProviderIntent:
        data = self._request("GET", f"/v1/checkout-sessions/{checkout_id}")
        charge = data.get("charge") if isinstance(data.get("charge"), dict) else {}
        payment_status = str(
            data.get("payment_status") or charge.get("status") or "").lower()
        status_raw = str(data.get("status") or "").lower()
        if payment_status == "succeeded":  # checkout "completed" alone may be failed/underpaid
            status = "CAPTURED"
        elif payment_status in {"failed", "canceled", "cancelled"} or status_raw == "cancelled":
            status = "FAILED"
        elif status_raw == "expired":
            status = "EXPIRED"
        elif payment_status == "processing":
            status = "PROCESSING"
        else:
            status = "REQUIRES_PAYMENT"
        amount = pesewas_from_decimal(
            charge.get("amount") if charge else data.get("amount"))
        fee = None
        if charge.get("processing_fee_currency") in (None, "GHS"):
            fee = pesewas_from_decimal(charge.get("processing_fee"))
        return ProviderIntent(
            provider_reference=str(data.get("reference") or ""),
            status=status, checkout_id=str(data.get("checkout_id") or checkout_id),
            checkout_url=data.get("checkout_url"),
            charge_id=(str(charge.get("id") or charge.get("charge_id"))
                       if charge.get("id") or charge.get("charge_id") else None),
            amount_pesewas=amount,
            currency=str(data.get("currency") or charge.get("currency") or "GHS"),
            fee_pesewas=fee, raw=data,
        )

    def _verify_signature(self, headers: dict, body: bytes) -> None:
        lower = {str(k).lower(): str(v) for k, v in headers.items()}
        timestamp = lower.get("x-bachs-timestamp")
        signature = lower.get("x-bachs-signature")
        if not timestamp or not signature:
            raise WebhookVerificationError("Missing Bachs webhook signature headers")
        try:
            ts = int(float(timestamp))
        except ValueError as exc:
            raise WebhookVerificationError("Invalid Bachs webhook timestamp") from exc
        if abs(int(time.time()) - ts) > 300:
            raise WebhookVerificationError("Bachs webhook timestamp outside tolerance")
        secrets = [s for s in (self._webhook_secret, self._webhook_secret_prev) if s]
        if not secrets:
            raise ProviderNotConfigured("BACHS_WEBHOOK_SECRET is not configured")
        signed = f"{timestamp}.".encode() + body
        candidates = [signature.strip()]
        v2 = lower.get("x-bachs-signature-v2", "")
        candidates.extend(
            part.split("=", 1)[1].strip() for part in v2.split(",")
            if part.strip().startswith("v1="))
        for secret in secrets:
            expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
            if any(hmac.compare_digest(expected, c) for c in candidates):
                return
        raise WebhookVerificationError("Bachs webhook signature does not verify")

    def verify_webhook(self, *, headers: dict, body: bytes) -> WebhookEvent:
        self._verify_signature(headers, body)  # verify before parsing/trusting
        try:
            payload = json.loads(body.decode())
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            event_type = str(payload["type"])
            reference = str(data.get("reference") or "")
            amount = pesewas_from_decimal(data.get("amount"))
            if amount is None:
                amount = pesewas_from_decimal(data.get("requested_amount")) or 0
            fee = None
            if data.get("processing_fee_currency") in (None, "GHS"):
                fee = pesewas_from_decimal(data.get("processing_fee"))
            mapped = {
                "collection.succeeded": "payment.captured",
                "collection.failed": "payment.failed",
                "collection.underpaid": "payment.underpaid",
                "checkout.expired": "payment.expired",
                "checkout.completed": "checkout.completed",
                "refund.paid": "refund.paid",
                "refund.failed": "refund.failed",
                "refund.created": "refund.created",
            }.get(event_type, event_type)
            if event_type == "collection.succeeded":
                state = str(data.get("status") or "SUCCEEDED").upper()
                if state != "SUCCEEDED":
                    mapped = "payment.underpaid"
            return WebhookEvent(
                provider_event_id=str(payload["id"]), event_type=mapped,
                provider_reference=reference, amount_pesewas=amount,
                currency=str(data.get("currency") or "GHS"), raw=payload,
                checkout_id=(str(data["checkout_id"])
                             if data.get("checkout_id") else None),
                charge_id=(str(data["charge_id"])
                           if data.get("charge_id") else None),
                fee_pesewas=fee,
                refund_reference=(str(data["reference"])
                                  if event_type.startswith("refund.")
                                  and data.get("reference") else None),
                refund_id=(str(data["refund_id"])
                           if data.get("refund_id") else None),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookVerificationError("Bachs webhook payload is malformed") from exc

    def refund(self, *, provider_reference, amount_pesewas, reason,
               charge_id=None, reference=None) -> str:
        if amount_pesewas <= 0:
            raise ProviderError("Refund amount must be positive")
        if not charge_id:
            raise ProviderError(
                "Bachs refund needs the captured charge_id; re-verify the payment first")
        if not reference:
            raise ProviderError("Bachs refund needs a unique YP- reference")
        data = self._request("POST", "/v1/refunds", {
            "charge_id": charge_id, "reference": reference,
            "amount": decimal_from_pesewas(amount_pesewas), "reason": reason,
        })
        return str(data.get("refund_id") or data.get("id") or reference)

    def payout(self, *, amount_pesewas, destination, reference) -> str:
        raise ProviderError(
            "Rider payouts are manual weekly MoMo at pilot, not Bachs payouts")


def get_provider(name: str, webhook_secret: str | None, **kwargs: Any) -> PaymentProvider:
    if name == FakeMoMoProvider.name:
        return FakeMoMoProvider(webhook_secret)
    if name == BachsProvider.name:
        return BachsProvider(webhook_secret=webhook_secret, **kwargs)
    raise ProviderNotConfigured(f"Payment provider '{name}' is not implemented")
