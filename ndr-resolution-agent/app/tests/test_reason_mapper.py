
import pytest

from app.service.reason_mapper import normalize_reason_code


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("CUSTOMER_NOT_REACHABLE", "CONTACT_UNAVAILABLE"),
        ("ADDRESS_ISSUE", "ADDRESS_CLARIFICATION"),
        ("FUTURE_DELIVERY_REQUESTED", "DELIVERY_RESCHEDULE"),
        ("CUSTOMER_REFUSED", "ORDER_CONFIRMATION"),
        ("COD_NOT_READY", "PAYMENT_READINESS"),
    ],
)
def test_reason_mapper(reason, expected):
    assert normalize_reason_code(reason) == expected


def test_unknown_reason():
    assert normalize_reason_code("TOTALLY_UNKNOWN_REASON") == "UNKNOWN"


def test_none_reason():
    assert normalize_reason_code(None) == "UNKNOWN"


@pytest.mark.parametrize("reason", ["", "   ", "\t\n"])
def test_empty_reason(reason):
    assert normalize_reason_code(reason) == "UNKNOWN"


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("customer_not_reachable", "CONTACT_UNAVAILABLE"),
        ("Address_Issue", "ADDRESS_CLARIFICATION"),
        ("customer_REFUSED", "ORDER_CONFIRMATION"),
    ],
)
def test_lowercase_and_mixed_case(reason, expected):
    assert normalize_reason_code(reason) == expected


@pytest.mark.parametrize("reason", [123, [], {}, object()])
def test_non_string_reason(reason):
    assert normalize_reason_code(reason) == "UNKNOWN"
