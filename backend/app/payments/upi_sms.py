"""Read a forwarded bank SMS about a UPI credit ("Rs.12,347.00 credited to a/c XX1234 ... UPI Ref
433912345678 ... from RAHUL PATIL"). Plain pattern matching, no LLM: bank SMS are short and formulaic.

Returns None when the text doesn't look like a bank payment SMS, so ordinary chat ("2nd item 1800 karo")
is never mistaken for one. Debit SMS (money sent) come back with is_payment_received=False.
"""

import re
from decimal import Decimal, InvalidOperation

from app.pipeline.schemas import PaymentProof

AMOUNT_RE = re.compile(r"(?:rs\.?|inr|₹)\s*:?\s*([\d,]+(?:\.\d{1,2})?)", re.I)
CREDIT_RE = re.compile(r"\b(credited|received|deposited|recd|rcvd)\b", re.I)
DEBIT_RE = re.compile(r"\b(debited|sent|paid to|transferred to)\b", re.I)
BANKISH_RE = re.compile(r"\b(upi|a/c|acct|account|vpa|bank|imps|neft|utr|ref)\b", re.I)
REF_RE = re.compile(r"(?<![\d.,])(\d{12})(?!\d)")  # UPI reference (RRN) is 12 digits
VPA_RE = re.compile(r"\b([\w.\-]{2,}@[a-z]{2,})\b", re.I)
NAME_RES = [
    re.compile(r"\b(?:trf|transfer|received|credited)?\s*from\s+([A-Za-z][A-Za-z .]{1,40}?)\s*(?=\b(?:ref|refno|on|upi|via|a/c|vpa)\b|[.,;(]|$)", re.I),
    re.compile(r"\bupi/p2[am]/\d+/([A-Za-z][A-Za-z .]{1,40}?)/", re.I),
    re.compile(r";\s*([A-Za-z][A-Za-z .]{1,40}?)\s+credited\b", re.I),
]
MAX_SMS = 600


def parse_upi_sms(text: str) -> PaymentProof | None:
    t = " ".join((text or "").split())
    if not t or len(t) > MAX_SMS:
        return None
    m = AMOUNT_RE.search(t)
    if not m or not BANKISH_RE.search(t) or not (CREDIT_RE.search(t) or DEBIT_RE.search(t)):
        return None
    received = bool(CREDIT_RE.search(t)) and not re.search(r"\bdebited\b", t, re.I)
    payer = None
    for rx in NAME_RES:
        if (n := rx.search(t)) and not VPA_RE.fullmatch(n.group(1).strip()):
            cand = n.group(1).strip(" .")
            if cand.lower() not in {"your", "a", "the", "vpa", "upi"} and len(cand) > 1:
                payer = cand
                break
    if payer is None and (v := VPA_RE.search(t)):
        payer = v.group(1)
    ref = REF_RE.search(t)
    return PaymentProof(is_payment_received=received, amount=m.group(1), payer_name=payer,
                        upi_ref=ref.group(1) if ref else None, app_txn_id=None, note=t)


def split_refs(*values: str | None) -> tuple[str | None, str | None]:
    """(UTR, app transaction ID) from whatever a reader returned: the 12-digit bank reference is the UTR (the
    same number a bank SMS carries), anything else is the app's own ID. Fixes values put in the wrong field."""
    utr = other = None
    for v in values:
        clean = re.sub(r"[\s\-]", "", v or "")
        if not clean.isalnum():
            continue
        if re.fullmatch(r"\d{12}", clean):
            utr = utr or clean
        else:
            other = other or clean[:40]
    return utr, other


def amount_of(proof: PaymentProof) -> Decimal | None:
    raw = (proof.amount or "").replace(",", "").replace("₹", "").strip()
    raw = re.sub(r"^(rs\.?|inr)\s*", "", raw, flags=re.I)
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value > 0 else None
