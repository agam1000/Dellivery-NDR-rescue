import pytest

from app.models.conversation import Conversation, ConversationStatus
from app.models.message import Message, MessageDirection, MessageStatus
from app.service.conversation_store import ConversationStore
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

@pytest.fixture
def store(tmp_path):
    db_path = tmp_path / "conversations.db"
    return ConversationStore(db_path)


@pytest.fixture
def conversation():
    return Conversation(
        awb="TEST123",
        ndr_id="NDR001",
        reason_code="ADDRESS_ISSUE",
        normalized_reason="ADDRESS_CLARIFICATION"
    )


def test_create_conversation(store, conversation):
    result = store.create_conversation(conversation)

    assert result.conversation_id == conversation.conversation_id

    saved = store.get_conversation(conversation.conversation_id)

    assert saved is not None
    assert saved.awb == "TEST123"
    assert saved.ndr_id == "NDR001"


def test_get_conversation_by_id(store, conversation):
    store.create_conversation(conversation)

    result = store.get_conversation(conversation.conversation_id)

    assert result is not None
    assert result.conversation_id == conversation.conversation_id


def test_get_conversation_by_ndr_id(store, conversation):
    store.create_conversation(conversation)

    result = store.get_by_ndr_id("NDR001")

    assert result is not None
    assert result.ndr_id == "NDR001"


def test_get_nonexistent_conversation(store):
    assert store.get_conversation("invalid-id") is None


def test_duplicate_ndr_prevention(store, conversation):
    store.create_conversation(conversation)

    duplicate = Conversation(
        awb="TEST456",
        ndr_id="NDR001",
        reason_code="CUSTOMER_REFUSED",
        normalized_reason="ORDER_CONFIRMATION"
    )

    with pytest.raises(ValueError, match="already exists"):
        store.create_conversation(duplicate)


def test_update_conversation_status(store, conversation):
    store.create_conversation(conversation)

    conversation.status = ConversationStatus.COLLECTING_INFORMATION

    store.update_conversation(conversation)

    saved = store.get_conversation(conversation.conversation_id)

    assert saved.status == ConversationStatus.COLLECTING_INFORMATION


def test_update_collected_data(store, conversation):
    store.create_conversation(conversation)

    conversation.collected_data = {
        "preferred_delivery_date": "2026-12-29",
        "customer_confirmed": True
    }

    store.update_conversation(conversation)

    saved = store.get_conversation(conversation.conversation_id)

    assert saved.collected_data == conversation.collected_data


def test_update_nonexistent_conversation(store, conversation):
    with pytest.raises(ValueError, match="Conversation not found"):
        store.update_conversation(conversation)


def test_add_and_retrieve_message(store, conversation):
    store.create_conversation(conversation)

    message = Message(
        conversation_id=conversation.conversation_id,
        direction=MessageDirection.OUTBOUND,
        content="When would you prefer delivery?",
        status=MessageStatus.PENDING
    )

    store.add_message(message)

    messages = store.get_messages(conversation.conversation_id)

    assert len(messages) == 1
    assert messages[0].message_id == message.message_id
    assert messages[0].direction == MessageDirection.OUTBOUND
    assert messages[0].status == MessageStatus.PENDING
    assert messages[0].content == "When would you prefer delivery?"


def test_reject_message_for_nonexistent_conversation(store):
    message = Message(
        conversation_id="invalid-conversation",
        direction=MessageDirection.INBOUND,
        content="Tomorrow works",
        status=MessageStatus.RECEIVED
    )

    with pytest.raises(Exception):
        store.add_message(message)


def test_empty_message_history(store, conversation):
    store.create_conversation(conversation)

    assert store.get_messages(conversation.conversation_id) == []


def test_persistence_after_reopening(tmp_path, conversation):
    db_path = tmp_path / "conversations.db"

    first_store = ConversationStore(db_path)
    first_store.create_conversation(conversation)

    second_store = ConversationStore(db_path)

    saved = second_store.get_conversation(conversation.conversation_id)

    assert saved is not None
    assert saved.ndr_id == "NDR001"
    assert saved.awb == "TEST123"


def test_concurrent_duplicate_ndr_prevention(tmp_path):
    store = ConversationStore(tmp_path / "conversations.db")
    barrier = Barrier(2)

    conversations = [
        Conversation(
            awb="AWB-001",
            ndr_id="NDR-CONCURRENT",
            reason_code="CUSTOMER_NOT_REACHABLE",
            normalized_reason="CONTACT_UNAVAILABLE",
        ),
        Conversation(
            awb="AWB-002",
            ndr_id="NDR-CONCURRENT",
            reason_code="ADDRESS_ISSUE",
            normalized_reason="ADDRESS_CLARIFICATION",
        ),
    ]

    def create_conversation(conversation):
        barrier.wait()

        try:
            store.create_conversation(conversation)
            return "created"
        except ValueError:
            return "duplicate"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(create_conversation, conversations)
        )

    assert results.count("created") == 1
    assert results.count("duplicate") == 1

    saved = store.get_by_ndr_id("NDR-CONCURRENT")

    assert saved is not None