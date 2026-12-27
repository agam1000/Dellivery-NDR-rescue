import pytest

from app.models.conversation import ConversationStatus
from app.models.message import MessageDirection
from app.service.conversation_engine import ConversationEngine
from app.service.conversation_store import ConversationStore


class MockMessagingService:

    def __init__(self, opted_out=False):
        self.opted_out = opted_out

    def prepare_message(self, phone, message):
        if self.opted_out:
            return None
        return message


class MockOptOutService:

    def __init__(self):
        self.opted_out = False

    def process_incoming_message(self, phone, message):
        if message.strip().lower() == "stop":
            self.opted_out = True
            return True
        return False


@pytest.fixture
def setup(tmp_path):
    store = ConversationStore(tmp_path / "conversations.db")
    messaging = MockMessagingService()
    opt_out = MockOptOutService()

    engine = ConversationEngine(
        store=store,
        messaging_service=messaging,
        opt_out_service=opt_out,
    )

    ndr = {
        "ndr_id": "NDR001",
        "awb": "AWB001",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "customer": {
            "phone": "+919876543210",
            "preferred_language": "en",
        },
    }

    conversation = engine.start_conversation(ndr)

    return engine, store, conversation


def test_valid_response_completes_collection(setup):
    engine, store, conversation = setup

    result = engine.process_customer_response(
        "NDR001",
        "+919876543210",
        "Tomorrow between 10 AM and 2 PM",
    )

    updated = store.get_by_ndr_id("NDR001")

    assert result["status"] == "READY_FOR_VALIDATION"
    assert updated.status == ConversationStatus.READY_FOR_VALIDATION
    assert updated.collected_data["preferred_time"] == "Tomorrow between 10 AM and 2 PM"
    assert result["collected_data"]["preferred_time"] == "Tomorrow between 10 AM and 2 PM"

def test_invalid_response_requests_clarification(setup):
    engine, store, conversation = setup

    result = engine.process_customer_response(
        "NDR001",
        "+919876543210",
        "",
    )

    assert result["status"] == "INVALID_RESPONSE"
    assert conversation.status == ConversationStatus.WAITING_FOR_CUSTOMER

    messages = store.get_messages(conversation.conversation_id)
    assert len(messages) == 3
    assert messages[-1].direction == MessageDirection.OUTBOUND


def test_stop_suppresses_conversation(setup):
    engine, store, conversation = setup

    result = engine.process_customer_response(
        "NDR001",
        "+919876543210",
        "STOP",
    )

    assert result["status"] == "SUPPRESSED"
    updated = store.get_by_ndr_id("NDR001")
    assert updated.status == ConversationStatus.SUPPRESSED


def test_unknown_conversation_is_rejected(setup):
    engine, store, conversation = setup

    with pytest.raises(ValueError, match="Conversation not found"):
        engine.process_customer_response(
            "UNKNOWN",
            "+919876543210",
            "Tomorrow",
        )


def test_response_after_ready_validation_is_rejected(setup):
    engine, store, conversation = setup

    engine.process_customer_response(
        "NDR001",
        "+919876543210",
        "Tomorrow",
    )

    with pytest.raises(ValueError):
        engine.process_customer_response(
            "NDR001",
            "+919876543210",
            "Another response",
        )


def test_inbound_message_is_persisted(setup):
    engine, store, conversation = setup

    engine.process_customer_response(
        "NDR001",
        "+919876543210",
        "Tomorrow",
    )

    messages = store.get_messages(conversation.conversation_id)

    inbound = [
        message for message in messages
        if message.direction == MessageDirection.INBOUND
    ]

    assert len(inbound) == 1
    assert inbound[0].content == "Tomorrow"
