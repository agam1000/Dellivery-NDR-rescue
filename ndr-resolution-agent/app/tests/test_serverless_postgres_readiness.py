import importlib.util
import os
from pathlib import Path
from unittest.mock import Mock
from fastapi.testclient import TestClient
import pytest

from app.core.container import AppContainer, set_container
from app.db.session import (
    get_database_url,
    get_engine,
    get_session_factory,
    init_db,
    normalize_database_url,
)
from app.models.conversation import Conversation, ConversationStatus
from app.models.message import Message, MessageDirection, MessageStatus
from app.service.conversation_store import ConversationStore
from app.service.idempotency_store import IdempotencyStore
from app.service.messaging_adapter import MockMessagingAdapter
from app.service.opt_out_store import OptOutStore
from app.service.tms_client import TMSClient


def test_normalize_database_url():
    assert normalize_database_url("postgres://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("postgresql://u:p@host/db") == "postgresql+psycopg://u:p@host/db"
    assert normalize_database_url("sqlite:///tmp/a.db") == "sqlite:///tmp/a.db"


def test_serverless_requires_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        get_database_url()


def test_opt_out_store_uses_env_secret_and_sqlalchemy(tmp_path, monkeypatch):
    secret = os.urandom(32).hex()
    monkeypatch.setenv("OPT_OUT_SECRET", secret)

    engine = get_engine(f"sqlite:///{tmp_path / 'pg_sim.db'}")
    init_db(engine)
    sf = get_session_factory(engine)

    store = OptOutStore(
        secret_path=tmp_path / "nonexistent.txt",
        db_path=tmp_path / "unused.db",
        session_factory=sf,
    )
    assert not (tmp_path / "unused.db").exists()
    assert store.is_opted_out("+919876543210") is False
    store.opt_out("+919876543210")
    assert store.is_opted_out("9876543210") is True


def test_idempotency_store_sqlalchemy_backend(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'pg_sim.db'}")
    init_db(engine)
    sf = get_session_factory(engine)

    store = IdempotencyStore(db_path=tmp_path / "unused.db", session_factory=sf)
    assert not (tmp_path / "unused.db").exists()

    first = store.prepare("op-1", "schedule_reattempt")
    assert first["is_new"] is True
    assert first["status"] == "PENDING"

    second = store.prepare("op-1", "schedule_reattempt")
    assert second["is_new"] is False
    assert second["idempotency_key"] == first["idempotency_key"]

    store.update_status("op-1", "CONFIRMED")
    assert store.get("op-1")["status"] == "CONFIRMED"


def test_conversation_store_sqlalchemy_backend(tmp_path):
    engine = get_engine(f"sqlite:///{tmp_path / 'pg_sim.db'}")
    init_db(engine)
    sf = get_session_factory(engine)

    store = ConversationStore(db_path=tmp_path / "unused.db", session_factory=sf)
    assert not (tmp_path / "unused.db").exists()

    conv = Conversation(
        awb="AWB-SA-1",
        ndr_id="NDR-SA-1",
        reason_code="CUSTOMER_NOT_REACHABLE",
        normalized_reason="CONTACT_UNAVAILABLE",
        customer_id="cust-hash-1",
        status=ConversationStatus.INITIATED,
    )
    with store.transaction() as conn:
        store.create_conversation(conv, conn=conn)
        msg = Message(
            conversation_id=conv.conversation_id,
            direction=MessageDirection.OUTBOUND,
            content="Hello",
            status=MessageStatus.SENT,
            provider_message_id="prov-1",
        )
        store.add_message(msg, conn=conn)
        conv.status = ConversationStatus.WAITING_FOR_CUSTOMER
        store.update_conversation(conv, conn=conn)

    loaded = store.get_by_ndr_id("NDR-SA-1")
    assert loaded.status == ConversationStatus.WAITING_FOR_CUSTOMER
    assert store.get_active_by_customer_id("cust-hash-1").ndr_id == "NDR-SA-1"
    updated_msg = store.update_message_status_by_provider_id("prov-1", MessageStatus.DELIVERED)
    assert updated_msg.status == MessageStatus.DELIVERED
    assert store.record_webhook_event("evt-1", "status_update") is True
    assert store.record_webhook_event("evt-1", "status_update") is False


def test_app_container_end_to_end_with_sqlalchemy_stores(tmp_path, monkeypatch):
    monkeypatch.setenv("OPT_OUT_SECRET", os.urandom(32).hex())
    monkeypatch.setenv("OPS_OPERATOR_KEY", "op-secret")

    tms = TMSClient("https://tms.example.test", "test-key")
    mock_resp = Mock()
    mock_resp.status_code = 200
    mock_resp.content = b'{"ok": true}'
    mock_resp.json.return_value = {"ok": True}
    mock_resp.raise_for_status.return_value = None
    monkeypatch.setattr(tms.client, "request", Mock(return_value=mock_resp))

    container = AppContainer(
        database_url=f"sqlite:///{tmp_path / 'unified.db'}",
        conv_db_path=str(tmp_path / "unused_conv.db"),
        opt_out_db_path=str(tmp_path / "unused_opt.db"),
        opt_out_secret_path=str(tmp_path / "nonexistent.txt"),
        idempotency_db_path=str(tmp_path / "unused_idem.db"),
        tms_client=tms,
        adapter=MockMessagingAdapter(),
        use_sqlalchemy_stores=True,
    )
    tms.idempotency_store = IdempotencyStore(session_factory=container.session_factory)
    set_container(container)

    try:
        from app.main import app
        client = TestClient(app)
        h = {"X-API-Key": "op-secret"}
        assert client.post(
            "/api/ndrs/ingest",
            json={
                "ndr_id": "NDR-V-1",
                "awb": "AWB-V-1",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "customer": {"phone": "+919876543210", "preferred_language": "en"},
            },
            headers=h,
        ).status_code == 200
        assert client.post(
            "/api/conversations/NDR-V-1/messages",
            json={"phone": "+919876543210", "message": "Tomorrow morning"},
            headers=h,
        ).status_code == 200
        res = client.post("/api/ndrs/NDR-V-1/resolve", headers=h)
        assert res.status_code == 200
        assert res.json()["status"] == "RESOLVED"
        assert not (tmp_path / "unused_conv.db").exists()
        assert not (tmp_path / "unused_opt.db").exists()
    finally:
        set_container(None)


def test_vercel_entrypoint_loads_fastapi_app():
    entrypoint = Path(__file__).resolve().parents[3] / "api" / "index.py"
    assert entrypoint.exists()
    spec = importlib.util.spec_from_file_location("vercel_api_index", entrypoint)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    client = TestClient(mod.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
