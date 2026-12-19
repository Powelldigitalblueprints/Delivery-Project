"""Tests for the Arkesel SMS provider adapter."""

import httpx
import pytest

from app.modules.identity.arkesel import ArkeselSmsError, ArkeselSmsSender


def test_sender_posts_expected_payload_and_api_key() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"status": "success", "data": {"id": "msg_123"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    sender = ArkeselSmsSender(
        api_key="test-secret", sender_id="ProjDelivery", sandbox=True, client=client
    )
    sender.send_sms("+233241234567", "Your code is 123456")

    assert len(requests) == 1
    request = requests[0]
    assert request.url == "https://sms.arkesel.com/api/v2/sms/send"
    assert request.headers["api-key"] == "test-secret"
    assert request.read() == (
        b'{"sender":"ProjDelivery","message":"Your code is 123456",'
        b'"recipients":["+233241234567"],"sandbox":true}'
    )
    client.close()


def test_sender_rejects_provider_error_response() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"status": "error", "message": "Rejected"})
        )
    )
    sender = ArkeselSmsSender(api_key="test-secret", sender_id="Project", client=client)
    with pytest.raises(ArkeselSmsError):
        sender.send_sms("+233241234567", "Test")
    client.close()


def test_sender_rejects_missing_message_id() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"status": "success", "data": []})
        )
    )
    sender = ArkeselSmsSender(api_key="test-secret", sender_id="Project", client=client)
    with pytest.raises(ArkeselSmsError):
        sender.send_sms("+233241234567", "Test")
    client.close()


def test_sender_id_is_limited_to_eleven_characters() -> None:
    with pytest.raises(ValueError):
        ArkeselSmsSender(api_key="test-secret", sender_id="ProjectDelivery")
