import os
from unittest.mock import Mock
from fastapi.testclient import TestClient
import httpx
import pytest

from app.core.container import AppContainer, set_container
from app.main import app
from app.service.idempotency_store import IdempotencyStore
from app.service.messaging_adapter import MockMessagingAdapter
from app.service.tms_client import TMSClient


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_ADMIN_KEY", "admin-secret")
    monkeypatch.setenv("OPS_OPERATOR_KEY", "op-secret")
    monkeypatch.setenv("OPS_VIEWER_KEY", "view-secret")

    secret_file = tmp_path / "opt_out_secret.txt"
    secret_file.write_text(os.urandom(32).hex())

    tms = TMSClient("https://tms.example.test", "test-key")
    tms.idempotency_store = IdempotencyStore(db_path=tmp_path / "idem.db")
    container = AppContainer(
        database_url=f"sqlite:///{tmp_path / 'app.db'}",
        conv_db_path=str(tmp_path / "conv.db"),
        opt_out_db_path=str(tmp_path / "opt.db"),
        opt_out_secret_path=str(secret_file),
        idempotency_db_path=str(tmp_path / "idem.db"),
        tms_client=tms,
        adapter=MockMessagingAdapter(),
    )
    set_container(container)
    client = TestClient(app)
    yield client, container, tms
    set_container(None)


def _ingest_payload(ndr_id="NDR-API-1", awb="AWB-API-1", brand="Bewakoof", reason="CUSTOMER_NOT_REACHABLE"):
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": brand,
        "reason_code": reason,
        "payment_mode": "COD",
        "cod_amount": 499,
        "customer": {"name": "Asha", "phone": "+919876543210", "preferred_language": "en"},
        "address": {"line1": "10 MG Road", "city": "Bengaluru", "pincode": "560001"},
    }


def test_rbac_enforces_roles_and_rejects_unauthenticated(api_env):
    client, _, _ = api_env

    assert client.get("/api/ndrs").status_code == 401
    assert client.get("/api/metrics").status_code == 401

    viewer_h = {"X-API-Key": "view-secret"}
    op_h = {"X-API-Key": "op-secret"}
    admin_h = {"X-API-Key": "admin-secret"}

    assert client.get("/api/ndrs", headers=viewer_h).status_code == 200
    assert client.post("/api/ndrs/ingest", json=_ingest_payload(), headers=viewer_h).status_code == 403

    assert client.post("/api/ndrs/ingest", json=_ingest_payload(), headers=op_h).status_code == 200
    assert client.put(
        "/api/brands/StrictBrand",
        json={"brand_name": "StrictBrand", "permitted_actions": ["reattempt"]},
        headers=op_h,
    ).status_code == 403

    assert client.put(
        "/api/brands/StrictBrand",
        json={"brand_name": "StrictBrand", "permitted_actions": ["reattempt"]},
        headers=admin_h,
    ).status_code == 200


def test_brand_isolation_and_policy_enforcement(api_env, monkeypatch):
    client, _, tms = api_env
    admin_h = {"X-API-Key": "admin-secret"}
    op_h = {"X-API-Key": "op-secret"}

    # StrictBrand disallows COD->prepaid
    client.put(
        "/api/brands/StrictBrand",
        json={
            "brand_name": "StrictBrand",
            "allow_cod_to_prepaid": False,
            "permitted_actions": ["reattempt", "rto"],
        },
        headers=admin_h,
    )

    client.post(
        "/api/ndrs/ingest",
        json=_ingest_payload(ndr_id="NDR-STRICT", awb="AWB-S1", brand="StrictBrand", reason="COD_NOT_READY"),
        headers=op_h,
    )
    client.post(
        "/api/conversations/NDR-STRICT/messages",
        json={"phone": "+919876543210", "message": "I want to pay online via UPI"},
        headers=op_h,
    )
    strict_res = client.post("/api/ndrs/NDR-STRICT/resolve", headers=op_h)
    assert strict_res.status_code == 200
    assert strict_res.json()["status"] == "ESCALATED"

    # OtherBrand uses default policy and allows prepaid
    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.content = b'{"ok": true}'
    mock_resp.json.return_value = {"ok": True}
    mock_resp.raise_for_status.return_value = None
    monkeypatch.setattr(tms.client, "request", Mock(return_value=mock_resp))

    client.post(
        "/api/ndrs/ingest",
        json=_ingest_payload(ndr_id="NDR-OPEN", awb="AWB-O1", brand="OtherBrand", reason="COD_NOT_READY"),
        headers=op_h,
    )
    client.post(
        "/api/conversations/NDR-OPEN/messages",
        json={"phone": "+919876543210", "message": "I want to pay online via UPI"},
        headers=op_h,
    )
    open_res = client.post("/api/ndrs/NDR-OPEN/resolve", headers=op_h)
    assert open_res.status_code == 200
    assert open_res.json()["status"] == "RESOLVED"


def test_dashboard_and_full_api_lifecycle_and_safe_retry_guard(api_env, monkeypatch):
    client, _, tms = api_env
    op_h = {"X-API-Key": "op-secret"}
    viewer_h = {"X-API-Key": "view-secret"}

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "NDR Resolution Operations Dashboard" in dash.text

    # Ingest, process message, trigger UNCERTAIN write -> safe retry guard returns 409
    client.post("/api/ndrs/ingest", json=_ingest_payload(), headers=op_h)
    client.post(
        "/api/conversations/NDR-API-1/messages",
        json={"phone": "+919876543210", "message": "Tomorrow morning"},
        headers=op_h,
    )
    monkeypatch.setattr(tms.client, "request", Mock(side_effect=httpx.TimeoutException("timeout")))
    res = client.post("/api/ndrs/NDR-API-1/resolve", headers=op_h)
    assert res.json()["status"] == "UNCERTAIN"

    retry_resp = client.post(
        "/api/ndrs/NDR-API-1/intervene",
        json={"action": "retry_resolution"},
        headers=op_h,
    )
    assert retry_resp.status_code == 409

    detail = client.get("/api/ndrs/NDR-API-1", headers=viewer_h)
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["messages"]) == 2
    assert len(body["tms_operations"]) == 1
    assert body["tms_operations"][0]["status"] == "UNCERTAIN"
    assert len(body["timeline"]) >= 3

    metrics = client.get("/api/metrics", headers=viewer_h).json()
    assert metrics["total_ndrs"] == 1
    assert metrics["uncertain_writes"] == 1

    close_resp = client.post("/api/ndrs/NDR-API-1/close", headers=op_h)
    assert close_resp.status_code == 200
    assert close_resp.json()["status"] == "CLOSED"
