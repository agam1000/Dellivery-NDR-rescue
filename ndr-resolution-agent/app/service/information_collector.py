
import re
from datetime import date

COLLECTION_RULES = {
    "CONTACT_UNAVAILABLE": "preferred_time",
    "ADDRESS_CLARIFICATION": "corrected_address",
    "DELIVERY_RESCHEDULE": "preferred_date",
    "ORDER_CONFIRMATION": "wants_order",
    "PAYMENT_READINESS": "payment_ready",
}

YES_VALUES = {
    "yes", "y", "yeah", "yep", "haan", "han", "हाँ", "हां", "जी"
}

NO_VALUES = {
    "no", "n", "nope", "nahi", "nahin", "नहीं", "नही"
}


def _result(valid, field, value=None, error=None):
    return {
        "valid": valid,
        "field": field,
        "value": value,
        "error": error,
    }


def _normalize_yes_no(response):
    normalized = response.strip().casefold()

    if normalized in YES_VALUES:
        return True

    if normalized in NO_VALUES:
        return False

    return None


def collect_information(normalized_reason, response, today=None):
    field = COLLECTION_RULES.get(normalized_reason)

    if field is None:
        return _result(
            False, None, error="Unsupported NDR reason"
        )

    if not isinstance(response, str):
        return _result(
            False, field, error="Response must be a string"
        )

    response = response.strip()

    if not response:
        return _result(
            False, field, error="Response cannot be empty"
        )

    if field == "wants_order" or field == "payment_ready":
        value = _normalize_yes_no(response)

        if value is None:
            return _result(
                False, field, error="Please provide a yes or no response"
            )

        return _result(True, field, value)

    if field == "preferred_date":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", response):
            return _result(
                False, field, error="Date must use YYYY-MM-DD format"
            )

        try:
            preferred_date = date.fromisoformat(response)
        except ValueError:
            return _result(
                False, field, error="Invalid calendar date"
            )

        reference_date = today or date.today()

        if preferred_date <= reference_date:
            return _result(
                False, field, error="Date must be in the future"
            )

        if preferred_date.weekday() == 6:
            return _result(
                False, field, error="Sunday delivery is not permitted"
            )

        return _result(True, field, preferred_date.isoformat())

    return _result(True, field, response)
