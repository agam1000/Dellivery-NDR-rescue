
import re
from datetime import date, timedelta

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


VALID_SLOTS = {"morning", "afternoon", "evening"}


def validate_extracted_intent(
    normalized_reason: str,
    intent_result,
    raw_response: str,
    today: date = None,
) -> dict:
    """Deterministically validate LLM/fallback-extracted intent against business rules.

    The LLM never bypasses business rules:
    - Re-attempt window: today (0) to 3 days ahead, no Sundays.
    - Slots: morning, afternoon, evening.
    - Address update: requires non-empty line1 and valid 6-digit pincode when provided.
    - Unsupported requests (discounts/refunds) and prompt injections are rejected safely.
    """
    reference_date = today or date.today()

    if getattr(intent_result, "is_prompt_injection", False):
        return _result(False, None, error="Prompt injection detected")

    if getattr(intent_result, "is_abusive", False):
        return _result(False, None, error="Abusive message escalated to human review")

    if intent_result.intent == "unsupported_request":
        return _result(
            False,
            None,
            error="Cannot promise discounts, refunds, or free delivery",
        )

    if intent_result.intent == "ambiguous":
        return _result(False, COLLECTION_RULES.get(normalized_reason), error="Response is ambiguous")

    if intent_result.intent == "rto":
        return {
            "valid": True,
            "field": "wants_order",
            "value": False,
            "error": None,
            "structured": {"action": "rto"},
        }

    if intent_result.intent == "switch_to_prepaid":
        return {
            "valid": True,
            "field": "payment_mode_switch",
            "value": "PREPAID",
            "error": None,
            "structured": {"action": "prepaid"},
        }

    if normalized_reason in ("CONTACT_UNAVAILABLE", "DELIVERY_RESCHEDULE"):
        target_date = None
        if intent_result.preferred_date:
            try:
                target_date = date.fromisoformat(intent_result.preferred_date)
            except ValueError:
                return _result(False, "preferred_date", error="Invalid calendar date")
        elif intent_result.day_offset is not None:
            if not (0 <= intent_result.day_offset <= 3):
                return _result(
                    False,
                    "preferred_date",
                    error="Re-attempt must be between today and 3 days ahead",
                )
            target_date = reference_date + timedelta(days=intent_result.day_offset)

        if target_date is not None:
            delta = (target_date - reference_date).days
            if delta < 0 or delta > 3:
                return _result(
                    False,
                    "preferred_date",
                    error="Re-attempt must be between today and 3 days ahead",
                )
            if target_date.weekday() == 6:
                return _result(
                    False,
                    "preferred_date",
                    error="Sunday delivery is not permitted",
                )

        slot = intent_result.slot
        if slot is not None and slot not in VALID_SLOTS:
            return _result(False, "preferred_time", error="Invalid delivery slot")

        if normalized_reason == "DELIVERY_RESCHEDULE":
            if target_date is not None:
                return {
                    "valid": True,
                    "field": "preferred_date",
                    "value": target_date.isoformat(),
                    "error": None,
                    "structured": {
                        "action": "reattempt",
                        "preferred_date": target_date.isoformat(),
                        "slot": slot,
                    },
                }
            return collect_information(normalized_reason, raw_response, today=today)

        # CONTACT_UNAVAILABLE
        base = collect_information(normalized_reason, raw_response, today=today)
        if base["valid"]:
            base["structured"] = {
                "action": "reattempt",
                "preferred_date": target_date.isoformat() if target_date else None,
                "slot": slot,
            }
        return base

    if normalized_reason == "ADDRESS_CLARIFICATION":
        if intent_result.pincode is not None and not re.fullmatch(r"[1-9]\d{5}", str(intent_result.pincode)):
            return _result(False, "corrected_address", error="Invalid 6-digit pincode")
        base = collect_information(normalized_reason, raw_response, today=today)
        if base["valid"]:
            base["structured"] = {
                "action": "address_update",
                "line1": intent_result.line1 or base["value"],
                "landmark": intent_result.landmark,
                "pincode": intent_result.pincode,
            }
        return base

    if normalized_reason in ("ORDER_CONFIRMATION", "PAYMENT_READINESS"):
        field = COLLECTION_RULES[normalized_reason]
        if intent_result.intent == "confirm_yes":
            return {"valid": True, "field": field, "value": True, "error": None, "structured": {}}
        if intent_result.intent == "confirm_no":
            return {"valid": True, "field": field, "value": False, "error": None, "structured": {}}
        return collect_information(normalized_reason, raw_response, today=today)

    return collect_information(normalized_reason, raw_response, today=today)
