import pytest

from app.service.message_templates import get_message_template


@pytest.mark.parametrize(
    "reason",
    [
        "CONTACT_UNAVAILABLE",
        "ADDRESS_CLARIFICATION",
        "DELIVERY_RESCHEDULE",
        "ORDER_CONFIRMATION",
        "PAYMENT_READINESS",
    ],
)
@pytest.mark.parametrize("language", ["en", "hi"])
def test_supported_reason_and_language(reason, language):
    message = get_message_template(reason, language)

    assert isinstance(message, str)
    assert message.strip()


@pytest.mark.parametrize("language", ["en", "hi"])
def test_unknown_reason_uses_fallback(language):
    message = get_message_template("UNKNOWN", language)

    assert message.strip()


def test_unsupported_language_defaults_to_english():
    message = get_message_template("CONTACT_UNAVAILABLE", "fr")

    assert message == get_message_template("CONTACT_UNAVAILABLE", "en")


def test_language_is_case_insensitive():
    message = get_message_template("CONTACT_UNAVAILABLE", "HI")

    assert message == get_message_template("CONTACT_UNAVAILABLE", "hi")


def test_empty_language_defaults_to_english():
    message = get_message_template("CONTACT_UNAVAILABLE", "")

    assert message == get_message_template("CONTACT_UNAVAILABLE", "en")


def test_none_reason_uses_fallback():
    message = get_message_template(None, "en")

    assert message == get_message_template("UNKNOWN", "en")