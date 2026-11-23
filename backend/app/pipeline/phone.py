"""Indian phone numbers -> WhatsApp E.164 digits without '+' (e.g. 919876543210)."""

import re

_ONLY_PHONE = re.compile(r"^[\s+()\-.\d]{10,20}$")


def normalize_in_phone(raw: str | None) -> str | None:
    """'98765 43210', '+91-98765-43210', '098765 43210', '919876543210' -> '919876543210'.
    Returns None if it isn't a plausible Indian mobile number."""
    if not raw:
        return None
    d = re.sub(r"\D", "", raw)
    if len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) == 10:
        d = "91" + d
    if len(d) == 12 and d.startswith("91") and d[2] in "6789":
        return d
    return None


def looks_like_phone_only(text: str) -> str | None:
    """A message that is nothing but a phone number (the contractor answering 'customer ka number?')."""
    return normalize_in_phone(text) if _ONLY_PHONE.match(text.strip()) else None
