from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import os
import pytest

from app.models.conversation import (
    Conversation,
    ConversationStatus,
    validate_transition,
)
from app.models.message import MessageDirection
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore
from app.service.opt_out_service import OptOutService
from app.service.opt_out_store import OptOutStore
from app.service.outbound_messaging import OutboundMessagingService


@pytest.fixture
def secret_file(tmp_path):
    path = tmp_path / "opt_out_secret.txt"
    path.write_text(os.urandom(32).hex())
    return path


@pytest.fixture
def real_engine(tmp_path, secret_file):
    conv_store = ConversationStore(tmp_path / "conversations.db")
    opt_out_store = OptOutStore(
        secret_path=secret_file,
        db_path=tmp_path / "opt_outs.db",
    )
    opt_out_service = OptOutService(store=opt_out_store)
    messaging_service = OutboundMessagingService(opt_out_service=opt_out_service)
    engine = ConversationEngine(
        store=conv_store,
        messaging_service=messaging_service,
        opt_out_service=opt_out_service,
    )
    return engine, conv_store, opt_out_service


def _sample_ndr(ndr_id="NDR-100", awb="AWB-100", phone="+919876543210"):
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


def test_customer_identity_verification_allows_equivalent_phone_formats(real_engine):
    engine, conv_store, _ = real_engine
    engine.start_conversation(_sample_ndr(phone="+919876543210"))

    result = engine.process_customer_response(
        "NDR-100",
        "9876543210",
        "Tomorrow evening",
    )

    assert result["status"] == "READY_FOR_VALIDATION"
    assert conv_store.get_by_ndr_id("NDR-100").collected_data["preferred_time"] == "Tomorrow evening"


def test_customer_identity_verification_rejects_mismatched_phone(real_engine):
    engine, conv_store, _ = real_engine
    conv = engine.start_conversation(_sample_ndr(phone="+919876543210"))

    with pytest.raises(ValueError, match="identity verification"):
        engine.process_customer_response(
            "NDR-100",
            "+919111111111",
            "Tomorrow evening",
        )

    saved = conv_store.get_by_ndr_id("NDR-100")
    assert saved.status == ConversationStatus.WAITING_FOR_CUSTOMER
    messages = conv_store.get_messages(conv.conversation_id)
    assert len(messages) == 1


def test_customer_identity_verification_rejects_invalid_phone(real_engine):
    engine, _, _ = real_engine
    engine.start_conversation(_sample_ndr(phone="+919876543210"))

    with pytest.raises(ValueError, match="identity verification"):
        engine.process_customer_response("NDR-100", "not-a-phone", "Tomorrow")


def test_concurrent_inbound_responses_only_one_succeeds(real_engine):
    engine, conv_store, _ = real_engine
    conv = engine.start_conversation(_sample_ndr())

    barrier = Barrier(2)

    def send_response(text):
        barrier.wait()
        try:
            res = engine.process_customer_response("NDR-100", "+919876543210", text)
            return res["status"]
        except ValueError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(send_response, ["Morning", "Evening"]))

    assert outcomes.count("READY_FOR_VALIDATION") == 1
    assert outcomes.count("rejected") == 1

    messages = conv_store.get_messages(conv.conversation_id)
    inbound = [m for m in messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound) == 1


def test_transactional_rollback_on_failure(real_engine, monkeypatch):
    engine, conv_store, _ = real_engine
    conv = engine.start_conversation(_sample_ndr())

    def failing_update(*args, **kwargs):
        raise RuntimeError("Simulated DB write failure")

    monkeypatch.setattr(conv_store, "update_conversation", failing_update)

    with pytest.raises(RuntimeError, match="Simulated DB write failure"):
        engine.process_customer_response("NDR-100", "+919876543210", "Tomorrow")

    messages = conv_store.get_messages(conv.conversation_id)
    inbound = [m for m in messages if m.direction == MessageDirection.INBOUND]
    assert len(inbound) == 0


def test_invalid_state_transitions_are_rejected(tmp_path):
    store = ConversationStore(tmp_path / "conversations.db")
    conv = Conversation(
        awb="AWB1",
        ndr_id="NDR1",
        reason_code="CUSTOMER_NOT_REACHABLE",
        normalized_reason="CONTACT_UNAVAILABLE",
        status=ConversationStatus.COMPLETED,
    )
    store.create_conversation(conv)

    conv.status = ConversationStatus.WAITING_FOR_CUSTOMER
    with pytest.raises(ValueError, match="Invalid conversation status transition"):
        store.update_conversation(conv)

    with pytest.raises(ValueError, match="Invalid conversation status transition"):
        validate_transition(ConversationStatus.SUPPRESSED, ConversationStatus.READY_FOR_VALIDATION)


def test_integration_stop_suppresses_current_and_future_ndrs(real_engine):
    engine, conv_store, _ = real_engine

    first = engine.start_conversation(_sample_ndr(ndr_id="NDR-STOP-1", awb="AWB-1", phone="+919876543210"))
    assert first.status == ConversationStatus.WAITING_FOR_CUSTOMER

    stop_result = engine.process_customer_response("NDR-STOP-1", "09876543210", "STOP")
    assert stop_result["status"] == "SUPPRESSED"
    assert conv_store.get_by_ndr_id("NDR-STOP-1").status == ConversationStatus.SUPPRESSED

    second = engine.start_conversation(_sample_ndr(ndr_id="NDR-STOP-2", awb="AWB-2", phone="9876543210"))
    assert second.status == ConversationStatus.SUPPRESSED
    assert conv_store.get_messages(second.conversation_id) == []
