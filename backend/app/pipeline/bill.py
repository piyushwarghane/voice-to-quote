"""Paper bill / old quotation -> invoice lines (Phase 3).

Same contract as pipeline.pricing: the LLM only reports what is written on the paper. Every number
is checked and computed here with Decimal, and anything that doesn't add up becomes a question for
the contractor instead of a guess:
- qty × rate must equal the written line amount (within ₹1: handwritten bills round),
- the line amounts must add up to the written total,
- GST % comes from the paper, else the contractor's rate card, else we ask (regular scheme only),
- whether the paper's prices include GST is never assumed (gst-rules rule 10).
"""

import re
from decimal import Decimal

from app.models import RateItem
from app.pipeline.gst import exclusive_of_gst
from app.pipeline.match import match_item
from app.pipeline.schemas import BillLine, ExtractedItem, PaperBill
from app.pipeline.units import normalize_uom, q2
from app.pipeline.words import inr

TOLERANCE = Decimal("1.00")
# 2 digits state code, PAN (5 letters, 4 digits, 1 letter), entity number, 'Z', check character
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
B2C_ADDRESS_LIMIT = Decimal("50000")  # gst-rules rule 6: unregistered recipient above ₹50,000 needs an address
INCLUSIVE_QUESTION = "Bill ke rate GST ke saath hain (inclusive) ya GST alag se lagega?"


def clean_gstin(raw: str | None) -> str | None:
    s = re.sub(r"[\s-]", "", raw or "").upper()
    return s or None


def valid_gstin(raw: str | None) -> bool:
    return bool(GSTIN_RE.match(clean_gstin(raw) or ""))


def _d(x: float | None) -> Decimal | None:
    return None if x is None else Decimal(str(x))


def _n(x: Decimal) -> str:
    return f"{x.normalize():f}"


def as_item(description: str) -> ExtractedItem:
    """A bare ExtractedItem so paper lines can reuse the rate-card matcher."""
    return ExtractedItem(raw_text=description, description=description, material=None, count=None, quantity=None,
                         quantity_unit=None, dims=None, rate_override=None, notes=None)


def _rate_card_item(bl: BillLine, rate_card: list[RateItem], threshold: float) -> RateItem | None:
    if not rate_card:
        return None
    return match_item(as_item(bl.description), rate_card, threshold).item  # None on no match or near-tie


def _qty_rate_amount(bl: BillLine, label: str) -> tuple[Decimal | None, Decimal | None, Decimal | None, str | None]:
    """Fill in the one missing number from the other two; flag what can't be checked or is missing."""
    qty, rate, amount = _d(bl.quantity), _d(bl.rate), _d(bl.amount)
    if qty is not None and qty <= 0:
        qty = None
    if qty is not None and rate is not None and amount is not None:
        calc = q2(qty * rate)
        if abs(calc - amount) > TOLERANCE:
            return None, None, None, (f"{label}: {_n(qty)} × ₹{inr(rate)} = ₹{inr(calc)}, bill pe ₹{inr(amount)} "
                                      "likha hai — kaunsa sahi?")
        return qty, rate, amount, None  # within tolerance the written amount stands
    if qty is not None and rate is not None:
        return qty, rate, q2(qty * rate), None
    if qty is not None and amount is not None:
        return qty, q2(amount / qty), amount, None
    if rate is not None and amount is not None:
        if rate and q2(amount / rate) * rate == amount:
            return q2(amount / rate), rate, amount, None
        return None, None, None, f"{label}: quantity kitni hai?"
    if amount is not None:
        return Decimal("1"), amount, amount, None  # a lump-sum line
    if rate is not None:
        return None, None, None, f"{label}: quantity kitni hai?"
    return None, None, None, f"{label}: amount padh nahi paaya. Kitna hai?"


def price_bill(bill: PaperBill, rate_card: list[RateItem], threshold: float, scheme: str) -> tuple[list[dict], list[str]]:
    """Return (lines, questions). Lines have the same shape as pipeline.pricing lines, plus
    `paper_amount` (the amount as written, before any GST back-calculation)."""
    charges_gst = scheme == "regular"
    lines: list[dict] = []
    questions: list[str] = list(bill.ambiguities)
    if charges_gst and bill.prices_include_gst is None and bill.lines:
        questions.append(INCLUSIVE_QUESTION)

    paper_total = Decimal("0")
    all_priced = True
    for n, bl in enumerate(bill.lines, 1):
        label = f"Line {n} ({bl.description})"
        rc = _rate_card_item(bl, rate_card, threshold)
        # GST %: printed on the paper (or said by the contractor) > rate card > ask
        gst = _d(bl.gst_rate) if bl.gst_rate is not None else (Decimal(str(rc.gst_rate)) if rc else None)
        uom = normalize_uom(bl.unit)
        line = {
            "description": bl.description,
            "source_text": bl.description,
            "material": None,
            "dims": None,
            "count": None,
            "rate_item_id": rc.id if rc else None,
            "hsn_sac": bl.hsn_sac or (rc.hsn_sac if rc else ""),
            "uom": None,
            "qty": None,
            "rate": None,
            "gst_rate": str(gst if gst is not None else Decimal("0")),
            "amount": None,
            "paper_amount": None,
            "match_score": None,
            "problem": None,
        }

        qty, rate, amount, problem = _qty_rate_amount(bl, label)
        if problem is None and bl.unclear:
            problem = f"{label}: number saaf nahi dikh raha — {_n(qty)} × ₹{inr(rate)} = ₹{inr(amount)} sahi hai?"
        if problem is None and charges_gst and gst is None:
            problem = f"{label}: GST kitna % lagega?"
        if problem:
            line["problem"] = problem
            questions.append(problem)
            lines.append(line)
            all_priced = False
            continue

        paper_total += amount
        line["paper_amount"] = str(q2(amount))
        if charges_gst and bill.prices_include_gst:
            rate, amount = exclusive_of_gst(rate, gst), exclusive_of_gst(amount, gst)
        if not uom:
            uom = "nos" if bl.quantity is not None else "lumpsum"
        line.update(uom=uom, qty=str(q2(qty)), rate=str(q2(rate)), amount=str(q2(amount)))
        lines.append(line)

    if all_priced and lines and bill.written_items_total is not None:
        written = _d(bill.written_items_total)
        if abs(paper_total - written) > TOLERANCE:
            questions.append(f"Lines ka jod ₹{inr(paper_total)} hai, bill pe total ₹{inr(written)} likha hai — "
                             "kaunsa sahi?")
    return lines, questions


def invoice_field_questions(customer_name: str | None, gstin: str | None, address: str | None,
                            grand_total: Decimal, scheme: str) -> list[str]:
    """Recipient details a tax invoice / bill of supply must carry (gst-rules rules 6 and 7)."""
    qs: list[str] = []
    if not (customer_name or "").strip():
        qs.append("Customer (buyer) ka naam kya hai?")
    if gstin and not valid_gstin(gstin):
        qs.append(f"Customer GSTIN '{gstin}' sahi nahi lag raha (15 characters). Dobara check karke bhejiye.")
    if scheme == "regular" and not gstin and grand_total > B2C_ADDRESS_LIMIT and not (address or "").strip():
        qs.append("₹50,000 se upar ke invoice pe customer ka address zaroori hai. Address kya hai?")
    return qs
