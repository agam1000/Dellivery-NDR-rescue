import pytest

from app.service.opt_out_handler import is_opt_out_message


@pytest.mark.parametrize(
    "message",
    [
        "STOP",
        "stop",
        " Stop ",
        "UNSUBSCRIBE",
        "cancel",
        "QUIT",
        "बंद करो",
        "मैसेज बंद करो",
        "संदेश बंद करो",
        "  STOP   ",
    ],
)
def test_recognizes_opt_out_messages(message):
    assert is_opt_out_message(message) is True


@pytest.mark.parametrize(
    "message",
    [
        "Please don't stop my delivery",
        "I want to cancel my order",
        "Can you stop the delivery?",
        "Hello",
        "Yes",
        "",
        "   ",
        None,
        123,
    ],
)
def test_rejects_non_opt_out_messages(message):
    assert is_opt_out_message(message) is False
