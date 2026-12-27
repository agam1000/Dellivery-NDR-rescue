MESSAGE_TEMPLATES = {
    "CONTACT_UNAVAILABLE": {
        "en": (
            "We attempted to deliver your order but could not reach you. "
            "What would be a convenient time for another delivery attempt?"
        ),
        "hi": (
            "हमने आपका ऑर्डर डिलीवर करने की कोशिश की, लेकिन आपसे संपर्क नहीं हो पाया। "
            "दोबारा डिलीवरी के लिए कौन सा समय आपके लिए सुविधाजनक रहेगा?"
        ),
    },
    "ADDRESS_CLARIFICATION": {
        "en": (
            "We could not deliver your order because of an address issue. "
            "Could you please confirm your complete delivery address?"
        ),
        "hi": (
            "पते से जुड़ी समस्या के कारण आपका ऑर्डर डिलीवर नहीं हो पाया। "
            "कृपया अपना पूरा डिलीवरी पता कन्फर्म करें।"
        ),
    },
    "DELIVERY_RESCHEDULE": {
        "en": (
            "We understand that you requested a later delivery. "
            "Which date would be convenient for another delivery attempt?"
        ),
        "hi": (
            "हम समझते हैं कि आपने डिलीवरी बाद में करने का अनुरोध किया है। "
            "दोबारा डिलीवरी के लिए कौन सी तारीख आपके लिए सुविधाजनक होगी?"
        ),
    },
    "ORDER_CONFIRMATION": {
        "en": (
            "We could not complete your delivery because the order was refused. "
            "Would you still like to receive this order?"
        ),
        "hi": (
            "ऑर्डर स्वीकार न किए जाने के कारण डिलीवरी पूरी नहीं हो पाई। "
            "क्या आप अभी भी यह ऑर्डर प्राप्त करना चाहते हैं?"
        ),
    },
    "PAYMENT_READINESS": {
        "en": (
            "We could not complete your COD delivery. "
            "Will the cash on delivery amount be available during the next attempt?"
        ),
        "hi": (
            "कैश ऑन डिलीवरी के कारण आपका ऑर्डर डिलीवर नहीं हो पाया। "
            "क्या अगली डिलीवरी के समय भुगतान की राशि उपलब्ध होगी?"
        ),
    },
}

FALLBACK_TEMPLATES = {
    "en": (
        "We could not complete your delivery. "
        "Could you please tell us how we can help resolve this?"
    ),
    "hi": (
        "आपका ऑर्डर डिलीवर नहीं हो पाया। "
        "कृपया बताएं कि हम इस समस्या को हल करने में आपकी कैसे मदद कर सकते हैं?"
    ),
}


def get_message_template(normalized_reason: str, language: str = "en") -> str:
    language = language.strip().lower()

    if language not in ("en", "hi"):
        language = "en"

    templates = MESSAGE_TEMPLATES.get(normalized_reason)

    if templates is None:
        return FALLBACK_TEMPLATES[language]

    return templates.get(language, FALLBACK_TEMPLATES[language])


CLARIFICATION_TEMPLATES = {
    "en": "Sorry, I couldn't understand that response. Please provide a valid answer so we can assist with your delivery.",
    "hi": "क्षमा करें, मैं आपका जवाब समझ नहीं पाया। कृपया सही जानकारी दें ताकि हम आपकी डिलीवरी में सहायता कर सकें।",
}

def get_clarification_template(language="en"):
    if not isinstance(language, str):
        language = "en"

    language = language.strip().lower()

    if language not in ("en", "hi"):
        language = "en"

    return CLARIFICATION_TEMPLATES[language]


REMINDER_TEMPLATES = {
    "en": "Friendly reminder: please share your delivery preference so we can schedule your shipment.",
    "hi": "अनुस्मारक: कृपया अपनी डिलीवरी प्राथमिकता बताएं ताकि हम आपका ऑर्डर दोबारा भेज सकें।",
}

NO_PROMISE_TEMPLATES = {
    "en": "We cannot offer discounts, refunds, or free delivery. Would you like us to re-attempt delivery or process a return?",
    "hi": "हम छूट, रिफंड या मुफ्त डिलीवरी की पेशकश नहीं कर सकते। क्या आप दोबारा डिलीवरी चाहते हैं या ऑर्डर वापस करना चाहते हैं?",
}

ESCALATION_TEMPLATES = {
    "en": "We are connecting your request to our support team so they can assist you further.",
    "hi": "हम आपका अनुरोध अपनी सहायता टीम को भेज रहे हैं ताकि वे आपकी आगे मदद कर सकें।",
}


def _normalize_lang(language) -> str:
    if not isinstance(language, str):
        return "en"
    lang = language.strip().lower()
    return lang if lang in ("en", "hi") else "en"


def get_reminder_template(language="en") -> str:
    return REMINDER_TEMPLATES[_normalize_lang(language)]


def get_no_promise_template(language="en") -> str:
    return NO_PROMISE_TEMPLATES[_normalize_lang(language)]


def get_escalation_template(language="en") -> str:
    return ESCALATION_TEMPLATES[_normalize_lang(language)]
