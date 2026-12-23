"""Arkesel SMS API adapter."""

from typing import Any

import httpx


class ArkeselSmsError(RuntimeError):
    """Raised when Arkesel cannot accept an SMS request."""


class ArkeselSmsSender:
    """Synchronous adapter for Arkesel's SMS API v2."""

    endpoint = "https://sms.arkesel.com/api/v2/sms/send"

    def __init__(
        self,
        *,
        api_key: str,
        sender_id: str,
        sandbox: bool = True,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Arkesel API key is required")
        if not sender_id.strip() or len(sender_id) > 11:
            raise ValueError("Arkesel sender ID must contain between 1 and 11 characters")
        self.api_key = api_key
        self.sender_id = sender_id
        self.sandbox = sandbox
        self.client = client

    def send_sms(self, destination: str, message: str) -> None:
        """Submit one SMS and raise unless Arkesel confirms acceptance."""
        if not destination.strip() or not message.strip():
            raise ValueError("SMS destination and message are required")
        payload: dict[str, Any] = {
            "sender": self.sender_id,
            "message": message,
            "recipients": [destination],
            "sandbox": self.sandbox,
        }
        headers = {"api-key": self.api_key, "Content-Type": "application/json"}
        try:
            if self.client is not None:
                response = self.client.post(self.endpoint, headers=headers, json=payload)
            else:
                with httpx.Client(timeout=10.0) as client:
                    response = client.post(self.endpoint, headers=headers, json=payload)
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ArkeselSmsError("Arkesel SMS request failed") from exc

        if not isinstance(result, dict) or result.get("status") != "success":
            raise ArkeselSmsError("Arkesel did not accept the SMS request")
        data = result.get("data")
        if not data:
            raise ArkeselSmsError("Arkesel returned no message acceptance record")
        if isinstance(data, list) and not any(
            isinstance(item, dict) and item.get("id") for item in data
        ):
            raise ArkeselSmsError("Arkesel returned no accepted recipient")
        if isinstance(data, dict) and not data.get("id"):
            raise ArkeselSmsError("Arkesel returned no message identifier")
