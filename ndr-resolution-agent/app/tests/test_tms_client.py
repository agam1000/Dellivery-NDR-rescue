from app.service.tms_client import TMSClient
import pytest
from unittest.mock import Mock
import httpx

@pytest.fixture
def client():
    with open("app/API_KEY.txt", "r") as file:
        api_key = file.read().strip()

    return TMSClient(
        "https://d2fx6o52qv8n2b.cloudfront.net",
        api_key
    )


def test_get_ndrs(client):
    ndrs = client.get_ndrs()

    assert isinstance(ndrs, dict)
    assert isinstance(ndrs["data"], list)
    assert "next_page" in ndrs


def test_get_shipment(client):
    shipment = client.get_shipment("DLV97FF100000")

    assert isinstance(shipment, dict)


def test_get_all_ndrs(client):
    all_ndrs = client.get_all_ndrs()

    assert isinstance(all_ndrs,list)
    assert len(all_ndrs)>0
    assert all(isinstance(ndr,dict) for ndr in all_ndrs)


def test_get_all_ndrs_follows_pages(monkeypatch):
    client = TMSClient("https://example.test", "test-api-key")

    responses = iter([
        {"data": [{"id": "ndr-1"}], "next_page": 2},
        {"data": [{"id": "ndr-2"}], "next_page": None},
    ])
    get_ndrs = Mock(side_effect=lambda *args, **kwargs: next(responses))
    monkeypatch.setattr(client, "get_ndrs", get_ndrs)
    assert client.get_all_ndrs() == [
        {"id": "ndr-1"},
        {"id": "ndr-2"}
    ]
    assert get_ndrs.call_count == 2


def test_get_ndrs_retries_after_timeout(monkeypatch):
    client = TMSClient("https://example.test", "test-api-key")
    response = Mock()
    response.json.return_value = {
        "data": [],
        "next_page": None
    }
    response.status_code = 200
    response.raise_for_status.return_value = None
    get = Mock(side_effect=[
        httpx.TimeoutException("Request timed out"),
        response
    ])
    monkeypatch.setattr(client.client, "request", get)
    monkeypatch.setattr("time.sleep", lambda *_: None)
    assert client.get_ndrs() == {
        "data": [],
        "next_page": None
    }

    assert get.call_count == 2


def test_get_ndrs_retries_after_500(monkeypatch):
    client = TMSClient("https://example.test", "test-api-key")

    error_response = Mock()
    error_response.status_code = 500

    success_response = Mock()
    success_response.status_code = 200
    success_response.raise_for_status.return_value = None
    success_response.json.return_value = {
        "data": [],
        "next_page": None
    }

    get = Mock(side_effect=[error_response, success_response])

    monkeypatch.setattr(client.client, "request", get)
    monkeypatch.setattr("time.sleep", lambda *_: None)

    assert client.get_ndrs() == {
        "data": [],
        "next_page": None
    }

    assert get.call_count == 2


def test_retry_delay_seconds():
    client = TMSClient("https://example.com", "test-key")

    response = httpx.Response(
        429,
        headers={"Retry-After": "30"}
    )

    assert client._get_retry_delay(response) == 30

    client.client.close()


def test_retry_delay_missing_header():
    client = TMSClient("https://example.com", "test-key")

    response = httpx.Response(429)

    assert client._get_retry_delay(response) == 1

    client.client.close()