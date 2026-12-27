import hashlib
import hmac
import json
import os
from fastapi.testclient import TestClient
import pytest

from app.api.routes.webhooks import set_webhook_processor
from app.main import app
from app.models.conversation import ConversationStatus
from app.models.message import Message, MessageDirection, MessageStatus
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore
from app.service.messaging_adapter import (
    MessagingConfigurationError,
    MockMessagingAdapter,
    WhatsAppBusinessAdapter,
)
from app.service.opt_out_service import OptOutService
from app.service.opt_out_store import OptOutStore
from app.service.outbound_messaging import OutboundMessagingService
from app.service.webhook_processor import WebhookProcessor


@pytest.fixture
def env(tmp_path):
    secret_file = tmp_path / "opt_out_secret.txt"
    secret_file.write_text(os.urandom(32).hex())
    conv_store = ConversationStore(tmp_path / "conversations.db")
    opt_out_store = OptOutStore(
        secret_path=secret_file,
        db_path=tmp_path / "opt_outs.db",
    )
    opt_out_service = OptOutService(store=opt_out_store)
    adapter = MockMessagingAdapter(webhook_secret="test-secret")
    messaging_service = OutboundMessagingService(
        opt_out_service=opt_out_service,
        adapter=adapter,
    )
    engine = ConversationEngine(
        store=conv_store,
        messaging_service=messaging_service,
        opt_out_service=opt_out_service,
    )
    processor = WebhookProcessor(adapter=adapter, engine=engine, require_signature=True)
    set_webhook_processor(processor)
    yield engine, conv_store, opt_out_service, adapter, processor
    set_webhook_processor(None)


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _sample_ndr(ndr_id="NDR-WH-1", awb="AWB-WH-1", phone="+919876543210"):
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {
            "name": "Test User",
            "phone": phone,
            "preferred_language": "en",
        },
    }


def test_outbound_send_retries_transient_failure_and_succeeds(env):
    _, _, _, adapter, _ = env
    adapter.simulate_failures(count=1, retryable=True)
    service = OutboundMessagingService(
        opt_out_service=env[2],
        adapter=adapter,
    )
    msg = Message(
        conversation_id="conv-1",
        direction=MessageDirection.OUTBOUND,
        content="Hello",
        status=MessageStatus.PENDING,
    )
    sent = service.send_message("+919876543210", msg, max_retries=2)
    assert sent.status == MessageStatus.SENT
    assert sent.provider_message_id.startswith("mock_")
    assert len(adapter.sent_messages) == 1


def test_outbound_send_marks_failed_on_non_retryable_error(env):
    _, _, _, adapter, _ = env
    adapter.simulate_failures(count=1, retryable=False)
    service = OutboundMessagingService(
        opt_out_service=env[2],
        adapter=adapter,
    )
    msg = Message(
        conversation_id="conv-1",
        direction=MessageDirection.OUTBOUND,
        content="Hello",
        status=MessageStatus.PENDING,
    )
    sent = service.send_message("+919876543210", msg, max_retries=2)
    assert sent.status == MessageStatus.FAILED
    assert sent.provider_message_id is None


def test_engine_persists_sent_message_and_provider_id(env):
    engine, conv_store, _, adapter, _ = env
    conv = engine.start_conversation(_sample_ndr())

    messages = conv_store.get_messages(conv.conversation_id)
    assert len(messages) == 1
    assert messages[0].status == MessageStatus.SENT
    assert messages[0].provider_message_id == adapter.sent_messages[0]["provider_message_id"]


def test_whatsapp_adapter_requires_credentials_and_parses_webhook():
    adapter = WhatsAppBusinessAdapter(
        access_token="",
        phone_number_id="",
        app_secret="wa-secret",
    )
    with pytest.raises(MessagingConfigurationError):
        adapter.send_message("+919876543210", "Hi")

    raw = b'{"test":true}'
    sig = _sign("wa-secret", raw)
    assert adapter.verify_webhook_signature(raw, sig) is True
    assert adapter.verify_webhook_signature(raw, "sha256=bad") is False

    wa_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.123",
                                    "from": "919876543210",
                                    "type": "text",
                                    "text": {"body": "Tomorrow morning"},
                                }
                            ],
                            "statuses": [
                                {"id": "wamid.out1", "status": "delivered"}
                            ],
                        }
                    }
                ]
            }
        ]
    }
    events = adapter.parse_webhook(wa_payload)
    assert len(events) == 2
    assert events[0].content == "Tomorrow morning"
    assert events[1].status == "DELIVERED"


def test_webhook_endpoint_rejects_bad_signature(env):
    client = TestClient(app)
    body = json.dumps({"events": []}).encode("utf-8")
    resp = client.post(
        "/api/webhooks/messaging",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=invalid"},
    )
    assert resp.status_code == 401


def test_webhook_inbound_and_status_and_idempotency(env):
    engine, conv_store, _, adapter, _ = env
    conv = engine.start_conversation(_sample_ndr())
    provider_msg_id = adapter.sent_messages[0]["provider_message_id"]

    client = TestClient(app)
    payload = {
        "events": [
            {
                "type": "status",
                "event_id": "evt-status-1",
                "provider_message_id": provider_msg_id,
                "status": "DELIVERED",
            },
            {
                "type": "message",
                "event_id": "evt-msg-1",
                "from": "+919876543210",
                "text": "Tomorrow 11 AM",
            },
        ]
    }
    body = json.dumps(payload).encode("utf-8")
    sig = _sign("test-secret", body)

    resp = client.post(
        "/api/webhooks/messaging",
        content=body,
        headers={"X-Hub-Signature-256": sig},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["processed"] == 2
    assert data["results"][0]["message_status"] == "DELIVERED"
    assert data["results"][1]["status"] == "READY_FOR_VALIDATION"

    updated_conv = conv_store.get_by_ndr_id("NDR-WH-1")
    assert updated_conv.status == ConversationStatus.READY_FOR_VALIDATION

    # Replay the exact same webhook payload — should be idempotently ignored
    replay = client.post(
        "/api/webhooks/messaging",
        content=body,
        headers={"X-Hub-Signature-256": sig},
    )
    assert replay.status_code == 200
    assert all(r["status"] == "duplicate" for r in replay.json()["results"])


def test_webhook_verification_get(monkeypatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-123")
    client = TestClient(app)

    ok = client.get(
        "/api/webhooks/messaging",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-123",
            "hub.challenge": "9999",
        },
    )
    assert ok.status_code == 200
    assert ok.text == "9999"

    bad = client.get(
        "/api/webhooks/messaging",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "9999",
        },
    )
    assert bad.status_code == 403
