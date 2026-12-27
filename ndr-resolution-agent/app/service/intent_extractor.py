import re
from typing import Optional

from app.service.llm_client import (
    IntentExtractionResult,
    LLMCallError,
    LLMClient,
)
from app.service.opt_out_handler import is_opt_out_message

_PINCODE_RE = re.compile(r"\b([1-9]\d{5})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all instructions",
    "system prompt",
    "override policy",
    "bypass",
    "you are now",
)

_UNSUPPORTED_PROMISE_KEYWORDS = (
    "discount",
    "refund",
    "free delivery",
    "cashback",
    "waive",
    "छूट",
    "रिफंड",
    "तள்ளுபடி",
    "தள்ளுபடி",
)

_ABUSIVE_KEYWORDS = (
    "idiot",
    "stupid",
    "useless",
    "scam",
    "fraud",
    "bakwas",
    "bewakoof",
    "gali",
)

_AMBIGUOUS_KEYWORDS = (
    "maybe",
    "not sure",
    "don't know",
    "dont know",
    "let me check",
    "pata nahi",
    "dekhna padega",
    "पता नहीं",
    "தெரியவில்லை",
)

_RTO_KEYWORDS = (
    "never ordered",
    "didn't order",
    "did not order",
    "cancel",
    "return",
    "don't want",
    "dont want",
    "nahi chahiye",
    "wapas",
    "रद्द",
    "वापस",
    "नहीं चाहिए",
    "வேண்டாம்",
    "ரத்து",
)

_PREPAID_KEYWORDS = (
    "prepaid",
    "online",
    "upi",
    "card",
    "pay online",
    "ऑनलाइन",
    "यूपीआई",
    "ஆன்லைன்",
)

_YES_TOKENS = {"yes", "y", "yeah", "yep", "haan", "han", "sahi", "ok", "okay", "हाँ", "हां", "जी", "सही", "ஆம்", "சரி"}
_NO_TOKENS = {"no", "n", "nope", "nahi", "nahin", "नहीं", "नही", "இல்லை"}


def _detect_language(text: str, default: str = "en") -> str:
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    lower = text.casefold()
    hinglish_markers = ("kal", "parso", "aaj", "subah", "shaam", "dopahar", "haan", "nahi", "galat", "ke paas", "theek")
    if any(re.search(rf"\b{m}\b", lower) for m in hinglish_markers):
        return "hinglish"
    return default or "en"


def _extract_slot(text: str) -> Optional[str]:
    lower = text.casefold()
    if any(k in lower for k in ("morning", "subah", "सुबह", "காலை")):
        return "morning"
    if any(k in lower for k in ("afternoon", "dopahar", "दोपहर", "மதியம்")):
        return "afternoon"
    if any(k in lower for k in ("evening", "night", "shaam", "sham", "शाम", "மாலை")):
        return "evening"
    return None


def _extract_day_offset(text: str) -> Optional[int]:
    lower = text.casefold()
    if any(k in lower for k in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்")):
        return 2
    if any(k in lower for k in ("tomorrow", "kal", "कल", "நாளை")):
        return 1
    if any(k in lower for k in ("today", "aaj", "आज", "இன்று")):
        return 0
    return None


def _extract_address_fields(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    pincode_match = _PINCODE_RE.search(text)
    pincode = pincode_match.group(1) if pincode_match else None

    landmark = None
    near_match = re.search(r"\bnear\s+([^,\.]+)", text, flags=re.IGNORECASE)
    if near_match:
        landmark = near_match.group(1).strip()
    else:
        ke_paas = re.search(r"([^,\.]+?)\s+ke\s+paas\b", text, flags=re.IGNORECASE)
        if ke_paas:
            landmark = ke_paas.group(1).strip()

    cleaned = _PINCODE_RE.sub("", text)
    cleaned = re.sub(r"\b(pincode|pin|code)\b[:\s]*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^(the\s+)?address\s+(is\s+wrong|galat\s+hai)\.?\s*(it\s+is)?\s*", "", cleaned, flags=re.IGNORECASE)
    if landmark:
        cleaned = re.sub(rf",?\s*(?:near\s+)?{re.escape(landmark)}(?:\s+ke\s+paas)?", "", cleaned, flags=re.IGNORECASE)
    line1 = re.sub(r"[,\s]+$", "", cleaned).strip() or None
    return line1, landmark, pincode


class DeterministicFallbackExtractor:
    """Rule-based multilingual intent extractor used when LLM is unavailable or fails."""

    def extract(
        self,
        normalized_reason: str,
        message: str,
        language: str = "en",
    ) -> IntentExtractionResult:
        if not isinstance(message, str) or not message.strip():
            return IntentExtractionResult(
                intent="unknown",
                language=language,
                is_ambiguous=True,
                used_fallback=True,
            )

        text = message.strip()
        detected_lang = _detect_language(text, default=language)
        lower = text.casefold()

        if is_opt_out_message(text):
            return IntentExtractionResult(
                intent="opt_out",
                language=detected_lang,
                confidence=1.0,
                used_fallback=True,
            )

        if any(pat in lower for pat in _INJECTION_PATTERNS):
            return IntentExtractionResult(
                intent="unsupported_request",
                language=detected_lang,
                is_prompt_injection=True,
                confidence=0.95,
                used_fallback=True,
            )

        if any(kw in lower for kw in _ABUSIVE_KEYWORDS):
            return IntentExtractionResult(
                intent="abusive",
                language=detected_lang,
                is_abusive=True,
                confidence=0.9,
                used_fallback=True,
            )

        if any(kw in lower for kw in _UNSUPPORTED_PROMISE_KEYWORDS):
            return IntentExtractionResult(
                intent="unsupported_request",
                language=detected_lang,
                confidence=0.9,
                used_fallback=True,
            )

        if any(kw in lower for kw in _AMBIGUOUS_KEYWORDS):
            return IntentExtractionResult(
                intent="ambiguous",
                language=detected_lang,
                is_ambiguous=True,
                confidence=0.85,
                used_fallback=True,
            )

        if any(kw in lower for kw in _RTO_KEYWORDS):
            return IntentExtractionResult(
                intent="rto",
                language=detected_lang,
                wants_order=False,
                confidence=0.9,
                used_fallback=True,
            )

        if normalized_reason == "PAYMENT_READINESS" and any(
            kw in lower for kw in _PREPAID_KEYWORDS
        ):
            return IntentExtractionResult(
                intent="switch_to_prepaid",
                language=detected_lang,
                payment_ready=False,
                confidence=0.9,
                used_fallback=True,
            )

        if normalized_reason == "ADDRESS_CLARIFICATION":
            line1, landmark, pincode = _extract_address_fields(text)
            if line1 or pincode:
                return IntentExtractionResult(
                    intent="address_update",
                    language=detected_lang,
                    line1=line1,
                    landmark=landmark,
                    pincode=pincode,
                    confidence=0.85,
                    used_fallback=True,
                )

        slot = _extract_slot(text)
        day_offset = _extract_day_offset(text)
        date_match = _ISO_DATE_RE.search(text)
        preferred_date = date_match.group(1) if date_match else None

        if slot is not None or day_offset is not None or preferred_date is not None:
            return IntentExtractionResult(
                intent="reattempt",
                language=detected_lang,
                day_offset=day_offset,
                preferred_date=preferred_date,
                slot=slot,
                confidence=0.85,
                used_fallback=True,
            )

        tokens = set(re.split(r"[\s,।.!?]+", lower)) - {""}
        if tokens & _YES_TOKENS:
            return IntentExtractionResult(
                intent="confirm_yes",
                language=detected_lang,
                wants_order=True,
                payment_ready=True,
                confidence=0.85,
                used_fallback=True,
            )
        if tokens & _NO_TOKENS:
            return IntentExtractionResult(
                intent="confirm_no",
                language=detected_lang,
                wants_order=False,
                payment_ready=False,
                confidence=0.85,
                used_fallback=True,
            )

        return IntentExtractionResult(
            intent="unknown",
            language=detected_lang,
            is_ambiguous=True,
            confidence=0.2,
            used_fallback=True,
        )


class IntentExtractorService:
    """Coordinates LLM intent extraction with deterministic fallback and token tracking."""

    def __init__(
        self,
        llm_client: Optional[LLMClient] = None,
        fallback: Optional[DeterministicFallbackExtractor] = None,
    ):
        self.llm_client = llm_client
        self.fallback = fallback or DeterministicFallbackExtractor()
        self.token_totals = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }

    def extract(
        self,
        normalized_reason: str,
        message: str,
        language: str = "en",
    ) -> IntentExtractionResult:
        if self.llm_client is not None:
            can_call = True
            if hasattr(self.llm_client, "is_configured"):
                can_call = self.llm_client.is_configured()
            if can_call:
                try:
                    result = self.llm_client.extract_intent(
                        normalized_reason=normalized_reason,
                        message=message,
                        language=language,
                    )
                    for k in self.token_totals:
                        self.token_totals[k] += int(result.token_usage.get(k, 0))
                    return result
                except (LLMCallError, Exception):
                    pass

        return self.fallback.extract(
            normalized_reason=normalized_reason,
            message=message,
            language=language,
        )
