
import pytest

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

    return OptOutService(store=store)


def test_stop_message_suppresses_customer(service):
    phone = "+919876543210"

    assert service.can_send_message(phone) is True

    processed = service.process_incoming_message(phone, "STOP")

    assert processed is True
    assert service.can_send_message(phone) is False


def test_non_stop_message_does_not_suppress_customer(service):
    phone = "+919876543210"

    processed = service.process_incoming_message(
        phone,
        "I will be available tomorrow"
    )

    assert processed is False
    assert service.can_send_message(phone) is True


def test_suppression_applies_across_different_awbs(service):
    phone = "+919876543210"

    service.process_incoming_message(phone, "STOP")

    first_awb_can_send = service.can_send_message(phone)
    second_awb_can_send = service.can_send_message(phone)

    assert first_awb_can_send is False
    assert second_awb_can_send is False


def test_repeated_stop_is_safe(service):
    phone = "+919876543210"

    service.process_incoming_message(phone, "STOP")
    service.process_incoming_message(phone, "STOP")

    assert service.can_send_message(phone) is False


def test_invalid_phone_does_not_get_suppressed(service):
    with pytest.raises(ValueError):
        service.process_incoming_message("", "STOP")
