import re


OPT_OUT_KEYWORDS = {
    "stop",
    "unsubscribe",
    "cancel",
    "quit",
    "बंद करो",
    "मैसेज बंद करो",
    "संदेश बंद करो",
}


def is_opt_out_message(message):
    if not isinstance(message, str):
        return False

    normalized = re.sub(r"\s+", " ", message.strip().casefold())

    return normalized in OPT_OUT_KEYWORDS
