import pytest

from app.models.message import Message, MessageDirection, MessageStatus
from app.service.outbound_messaging import OutboundMessagingService
from app.service.opt_out_service import OptOutService
from app.service.opt_out_store import OptOutStore


@pytest.fixture
def service(tmp_path):
    secret_path = tmp_path / "secret.txt"
    secret_path.write_text("a" * 64)

    store = OptOutStore(
        secret_path=secret_path,
        db_path=tmp_path / "opt_outs.db"
    )

    opt_out_service = OptOutService(store=store)

    return OutboundMessagingService(
        opt_out_service=opt_out_service
    ), opt_out_service


def make_outbound_message():
    return Message(
        conversation_id="conversation-1",
        direction=MessageDirection.OUTBOUND,
        content="Your delivery is being rescheduled.",
        status=MessageStatus.PENDING
    )


def test_allows_message_for_customer_not_opted_out(service):
    outbound, _ = service

    message = make_outbound_message()

    result = outbound.prepare_message(
        "+919876543210",
        message
    )

    assert result is message


def test_blocks_message_for_opted_out_customer(service):
    outbound, opt_out_service = service
    phone = "+919876543210"

    opt_out_service.process_incoming_message(phone, "STOP")

    result = outbound.prepare_message(
        phone,
        make_outbound_message()
    )

    assert result is None


def test_blocks_message_across_different_conversations(service):
    outbound, opt_out_service = service
    phone = "+919876543210"

    opt_out_service.process_incoming_message(phone, "STOP")

    first = outbound.prepare_message(
        phone,
        make_outbound_message()
    )

    second_message = make_outbound_message()
    second_message.conversation_id = "conversation-2"

    second = outbound.prepare_message(
        phone,
        second_message
    )

    assert first is None
    assert second is None


def test_rejects_inbound_message(service):
    outbound, _ = service

    inbound = Message(
        conversation_id="conversation-1",
        direction=MessageDirection.INBOUND,
        content="STOP",
        status=MessageStatus.RECEIVED
    )

    with pytest.raises(ValueError):
        outbound.prepare_message("+919876543210", inbound)


def test_rejects_non_message_input(service):
    outbound, _ = service

    with pytest.raises(TypeError):
        outbound.prepare_message("+919876543210", "Hello")
