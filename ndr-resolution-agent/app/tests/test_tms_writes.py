import httpx
import pytest

from app.service.tms_client import (
    TMSClient,
    UncertainWriteError,
    OperationAlreadyProcessedError,
)
from app.service.idempotency_store import IdempotencyStore


def create_test_client(tmp_path):
    client = TMSClient(
        "https://example.com",
        "test-key"
    )

    client.idempotency_store = IdempotencyStore(
        tmp_path / "test_idempotency.db"
    )

    return client


def test_write_request_adds_idempotency_key(monkeypatch, tmp_path):
    client = create_test_client(tmp_path)

    captured = {}

    def mock_request(method, url, **kwargs):
        captured.update(kwargs)

        return httpx.Response(
            200,
            json={"status": "success"},
            request=httpx.Request(method, url)
        )

    monkeypatch.setattr(
        client.client,
        "request",
        mock_request
    )

    monkeypatch.setattr(
        client.rate_limiter,
        "wait",
        lambda: None
    )

    result = client._write_request(
        "POST",
        "/test",
        operation_id="operation-123",
        action="test_write",
        json={"test": True}
    )

    operation = client.idempotency_store.get("operation-123")

    assert "Idempotency-Key" in captured["headers"]

    assert (
        captured["headers"]["Idempotency-Key"]
        == operation["idempotency_key"]
    )

    assert operation["status"] == "CONFIRMED"

    assert result == {"status": "success"}

    client.client.close()


def test_write_request_does_not_retry_timeout(monkeypatch, tmp_path):
    client = create_test_client(tmp_path)

    calls = 0

    def mock_request(method, url, **kwargs):
        nonlocal calls
        calls += 1

        raise httpx.TimeoutException("Request timed out")

    monkeypatch.setattr(
        client.client,
        "request",
        mock_request
    )

    monkeypatch.setattr(
        client.rate_limiter,
        "wait",
        lambda: None
    )

    with pytest.raises(UncertainWriteError):
        client._write_request(
            "POST",
            "/test",
            operation_id="operation-456",
            action="test_write"
        )

    operation = client.idempotency_store.get("operation-456")

    assert calls == 1
    assert operation["status"] == "UNCERTAIN"

    client.client.close()

def test_duplicate_operation_is_blocked_after_restart(tmp_path, monkeypatch):
    db_path = tmp_path / "idempotency.db"

    # First application instance
    client1 = TMSClient("https://example.com", "test-key")
    client1.idempotency_store = IdempotencyStore(db_path)

    calls = 0

    def mock_request(method, url, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"status": "success"},
            request=httpx.Request(method, url)
        )

    monkeypatch.setattr(client1.client, "request", mock_request)
    monkeypatch.setattr(client1.rate_limiter, "wait", lambda: None)

    client1._write_request(
        "POST",
        "/test",
        operation_id="operation-789",
        action="test_write"
    )

    client1.client.close()

    # Simulate application restart with the same database
    client2 = TMSClient("https://example.com", "test-key")
    client2.idempotency_store = IdempotencyStore(db_path)

    monkeypatch.setattr(client2.client, "request", mock_request)
    monkeypatch.setattr(client2.rate_limiter, "wait", lambda: None)

    with pytest.raises(OperationAlreadyProcessedError):
        client2._write_request(
            "POST",
            "/test",
            operation_id="operation-789",
            action="test_write"
        )

    assert calls == 1

    client2.client.close()


    
def test_tms_client_recovers_stale_operations(tmp_path):
    client = TMSClient("https://example.test", "test-key")
    client.idempotency_store = IdempotencyStore(
        tmp_path / "recovery.db"
    )

    client.idempotency_store.prepare(
        "operation-stale",
        "schedule_reattempt"
    )

    import sqlite3

    with sqlite3.connect(client.idempotency_store.db_path) as conn:
        conn.execute(
            """
            UPDATE operations
            SET updated_at = datetime('now', '-5 minutes')
            WHERE operation_id = ?
            """,
            ("operation-stale",)
        )

    recovered = client.recover_stale_operations(120)

    assert recovered == 1
    assert client.idempotency_store.get(
        "operation-stale"
    )["status"] == "UNCERTAIN"

    client.client.close()
