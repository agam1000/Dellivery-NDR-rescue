
import pytest

from app.models.conversation import ConversationStatus
from app.models.message import MessageDirection, MessageStatus
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore


class MockMessagingService:

    def __init__(self, opted_out=False):
        self.opted_out = opted_out

    def prepare_message(self, phone, message):
        if self.opted_out:
            return None
        return message


@pytest.fixture
def store(tmp_path):
    return ConversationStore(
        db_path=tmp_path / "conversations.db"
    )


@pytest.fixture
def ndr():
    return {
        "ndr_id": "NDR001",
        "awb": "AWB001",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {
            "name": "Test Customer",
            "phone": "+919876543210",
            "preferred_language": "en",
        },
    }


def test_start_conversation_creates_conversation(store, ndr):
    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(),
    )

    conversation = engine.start_conversation(ndr)

    assert conversation.ndr_id == "NDR001"
    assert conversation.awb == "AWB001"
    assert conversation.normalized_reason == "CONTACT_UNAVAILABLE"
    assert conversation.status == ConversationStatus.WAITING_FOR_CUSTOMER

    persisted = store.get_by_ndr_id("NDR001")
    assert persisted is not None
    assert persisted.conversation_id == conversation.conversation_id


def test_start_conversation_stores_initial_message(store, ndr):
    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(),
    )

    conversation = engine.start_conversation(ndr)
    messages = store.get_messages(conversation.conversation_id)

    assert len(messages) == 1
    assert messages[0].direction == MessageDirection.OUTBOUND
    assert messages[0].status == MessageStatus.PENDING
    assert messages[0].content


def test_start_conversation_uses_hindi_template(store, ndr):
    ndr["customer"]["preferred_language"] = "hi"

    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(),
    )

    conversation = engine.start_conversation(ndr)
    messages = store.get_messages(conversation.conversation_id)

    assert conversation.language == "hi"
    assert len(messages) == 1
    assert "आपका" in messages[0].content


def test_duplicate_ndr_does_not_create_second_message(store, ndr):
    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(),
    )

    first = engine.start_conversation(ndr)
    second = engine.start_conversation(ndr)

    assert first.conversation_id == second.conversation_id

    messages = store.get_messages(first.conversation_id)
    assert len(messages) == 1


def test_opted_out_customer_is_suppressed(store, ndr):
    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(opted_out=True),
    )

    conversation = engine.start_conversation(ndr)

    assert conversation.status == ConversationStatus.SUPPRESSED

    messages = store.get_messages(conversation.conversation_id)
    assert messages == []


def test_unknown_reason_uses_fallback_template(store, ndr):
    ndr["reason_code"] = "UNKNOWN_REASON"

    engine = ConversationEngine(
        store=store,
        messaging_service=MockMessagingService(),
    )

    conversation = engine.start_conversation(ndr)
    messages = store.get_messages(conversation.conversation_id)

    assert conversation.normalized_reason == "UNKNOWN"
    assert len(messages) == 1
    assert messages[0].content
