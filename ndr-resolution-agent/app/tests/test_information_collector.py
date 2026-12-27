
from datetime import date

import pytest

from app.service.information_collector import collect_information


@pytest.mark.parametrize(
    ("reason", "response", "expected_field"),
    [
        ("CONTACT_UNAVAILABLE", "Tomorrow evening", "preferred_time"),
        ("ADDRESS_CLARIFICATION", "108 Civil Lines, Mumbai", "corrected_address"),
        ("DELIVERY_RESCHEDULE", "2027-01-04", "preferred_date"),
        ("ORDER_CONFIRMATION", "yes", "wants_order"),
        ("PAYMENT_READINESS", "yes", "payment_ready"),
    ],
)
def test_valid_responses(reason, response, expected_field):
    result = collect_information(reason, response, today=date(2026, 12, 27))

    assert result["valid"] is True
    assert result["field"] == expected_field
    assert result["value"] is not None
    assert result["error"] is None


@pytest.mark.parametrize(
    ("reason", "response", "expected"),
    [
        ("ORDER_CONFIRMATION", "yes", True),
        ("ORDER_CONFIRMATION", "no", False),
        ("PAYMENT_READINESS", "haan", True),
        ("PAYMENT_READINESS", "नहीं", False),
    ],
)
def test_yes_no_normalization(reason, response, expected):
    result = collect_information(reason, response)

    assert result["valid"] is True
    assert result["value"] is expected


@pytest.mark.parametrize(
    ("reason", "response"),
    [
        ("ORDER_CONFIRMATION", "maybe"),
        ("PAYMENT_READINESS", "not sure"),
    ],
)
def test_invalid_yes_no_response(reason, response):
    result = collect_information(reason, response)

    assert result["valid"] is False
    assert result["value"] is None


@pytest.mark.parametrize(
    "response",
    [
        "",
        "   ",
        "not-a-date",
        "2027-13-01",
        "2027-02-30",
        "2026-12-27",
        "2026-12-26",
        "2027-01-03",
    ],
)
def test_invalid_delivery_dates(response):
    result = collect_information(
        "DELIVERY_RESCHEDULE",
        response,
        today=date(2026, 12, 27),
    )

    assert result["valid"] is False
    assert result["field"] == "preferred_date"


def test_valid_future_delivery_date():
    result = collect_information(
        "DELIVERY_RESCHEDULE",
        "2027-01-04",
        today=date(2026, 12, 27),
    )

    assert result["valid"] is True
    assert result["value"] == "2027-01-04"


def test_unknown_reason():
    result = collect_information("UNKNOWN", "Some response")

    assert result["valid"] is False
    assert result["field"] is None


def test_non_string_response():
    result = collect_information("CONTACT_UNAVAILABLE", 123)

    assert result["valid"] is False


def test_empty_address():
    result = collect_information("ADDRESS_CLARIFICATION", "   ")

    assert result["valid"] is False


def test_empty_preferred_time():
    result = collect_information("CONTACT_UNAVAILABLE", "")

    assert result["valid"] is False


def test_address_is_trimmed():
    result = collect_information(
        "ADDRESS_CLARIFICATION",
        "  108 Civil Lines, Mumbai  ",
    )

    assert result["valid"] is True
    assert result["value"] == "108 Civil Lines, Mumbai"
