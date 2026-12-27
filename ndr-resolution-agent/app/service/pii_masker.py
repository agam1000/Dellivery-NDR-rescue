import re

_PHONE_PATTERN = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{9}(?!\d)")
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def mask_pii(text: str) -> str:
    """Mask phone numbers and email addresses before logging or sending to external AI."""
    if not isinstance(text, str):
        return ""
    masked = _PHONE_PATTERN.sub("[REDACTED_PHONE]", text)
    masked = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", masked)
    return masked
