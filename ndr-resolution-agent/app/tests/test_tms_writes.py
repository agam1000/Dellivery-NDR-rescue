import httpx
import pytest
from app.service.tms_client import TMSClient, UncertainWriteError


def test_write_request_adds_idempotency_key(monkeypatch):
    client = TMSClient("https://example.com", "test-key")

    captured = {}

    def mock_request(method, url, **kwargs):
        captured.update(kwargs)
        return httpx.Response(
            200,
            json={"status": "success"},
            request=httpx.Request(method, url)
        )

    monkeypatch.setattr(client.client, "request", mock_request)
    monkeypatch.setattr(client.rate_limiter, "wait", lambda: None)

    result = client._write_request(
        "POST",
        "/test",
        idempotency_key="test-operation-123",
        json={"test": True}
    )

    assert captured["headers"]["Idempotency-Key"] == "test-operation-123"
    assert result == {"status": "success"}

    client.client.close()


def test_write_request_does_not_retry_timeout(monkeypatch):
    client = TMSClient("https://example.com", "test-key")

    calls = 0

    def mock_request(method, url, **kwargs):
        nonlocal calls
        calls += 1
        raise httpx.TimeoutException("Request timed out")

    monkeypatch.setattr(client.client, "request", mock_request)
    monkeypatch.setattr(client.rate_limiter, "wait", lambda: None)

    with pytest.raises(UncertainWriteError):
        client._write_request(
            "POST",
            "/test",
            idempotency_key="test-operation-123"
        )

    assert calls == 1

    client.client.close()