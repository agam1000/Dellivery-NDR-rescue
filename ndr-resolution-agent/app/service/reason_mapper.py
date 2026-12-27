from typing import Optional


REASON_CODE_MAP = {
    "CUSTOMER_NOT_REACHABLE": "CONTACT_UNAVAILABLE",
    "ADDRESS_ISSUE": "ADDRESS_CLARIFICATION",
    "FUTURE_DELIVERY_REQUESTED": "DELIVERY_RESCHEDULE",
    "CUSTOMER_REFUSED": "ORDER_CONFIRMATION",
    "COD_NOT_READY": "PAYMENT_READINESS",
}


def normalize_reason_code(reason_code: Optional[str]) -> str:
    if not isinstance(reason_code, str):
        return "UNKNOWN"

    normalized = reason_code.strip().upper()
    if not normalized:
        return "UNKNOWN"

    return REASON_CODE_MAP.get(normalized, "UNKNOWN")


# Clear aliases for callers that may use mapping-oriented terminology.
def map_reason_code(reason_code: Optional[str]) -> str:
    return normalize_reason_code(reason_code)


def map_reason(reason_code: Optional[str]) -> str:
    return normalize_reason_code(reason_code)
