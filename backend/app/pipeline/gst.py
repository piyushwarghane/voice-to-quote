"""GST computation. Rates live on rate-card items (config), never hard-coded here.

Rules encoded (have a CA review before launch):
- regular scheme: tax invoice; intra-state -> CGST + SGST (half each), inter-state -> IGST.
- composition / unregistered: bill of supply, no GST charged.
- Place of supply for works on immovable property = site location (site_state_code); defaults to
  the contractor's own state when unknown.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

TWO = Decimal("0.01")
IST = timezone(timedelta(hours=5, minutes=30))  # document dates and FY boundaries are Indian dates


def _q(x: Decimal) -> Decimal:
    return x.quantize(TWO, rounding=ROUND_HALF_UP)


@dataclass
class TaxSlab:
    rate: Decimal
    taxable: Decimal = Decimal("0")
    cgst: Decimal = Decimal("0")
    sgst: Decimal = Decimal("0")
    igst: Decimal = Decimal("0")


@dataclass
class Totals:
    doc_type: str  # "tax_invoice" | "bill_of_supply" | "estimate"
    inter_state: bool
    subtotal: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    round_off: Decimal
    grand_total: Decimal
    slabs: list[TaxSlab] = field(default_factory=list)

    @property
    def total_tax(self) -> Decimal:
        return self.cgst + self.sgst + self.igst


def compute_totals(
    lines: list[dict], contractor_state: str, site_state: str | None, scheme: str
) -> Totals:
    """`lines` items need 'amount' and 'gst_rate'. Unpriced lines (amount None) are skipped.
    scheme "estimate": a plain estimate (prices only, no GST shown), for any contractor. A quotation is not a
    tax invoice (gst-rules rule 4); the quotation, bills and receipts made from it charge GST as usual."""
    charges_gst = scheme == "regular"
    inter_state = bool(site_state) and site_state != contractor_state

    slabs: dict[Decimal, TaxSlab] = defaultdict(lambda: TaxSlab(Decimal("0")))
    subtotal = Decimal("0")
    for ln in lines:
        if ln.get("amount") is None:
            continue
        amount = Decimal(str(ln["amount"]))
        subtotal += amount
        if not charges_gst:
            continue
        rate = Decimal(str(ln.get("gst_rate") or 0))
        slab = slabs[rate]
        slab.rate = rate
        slab.taxable += amount

    cgst = sgst = igst = Decimal("0")
    for slab in slabs.values():
        tax = slab.taxable * slab.rate / 100
        if inter_state:
            slab.igst = _q(tax)
            igst += slab.igst
        else:
            slab.cgst = _q(tax / 2)
            slab.sgst = _q(tax / 2)
            cgst += slab.cgst
            sgst += slab.sgst

    subtotal = _q(subtotal)
    exact = subtotal + cgst + sgst + igst
    grand = exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return Totals(
        doc_type="tax_invoice" if charges_gst else ("estimate" if scheme == "estimate" else "bill_of_supply"),
        inter_state=inter_state,
        subtotal=subtotal,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        round_off=_q(grand - exact),
        grand_total=grand,
        slabs=sorted(slabs.values(), key=lambda s: s.rate),
    )


def financial_year(dt) -> str:
    """Indian FY label, e.g. 2026-11-24 -> '26-27'. Aware datetimes are converted to IST first."""
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.astimezone(IST)
    start = dt.year if dt.month >= 4 else dt.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def exclusive_of_gst(price: Decimal, rate: Decimal) -> Decimal:
    """Taxable value of a GST-inclusive price: price × 100 / (100 + rate), to paise.
    gst-rules rule 10. Only call it after the contractor said the prices include GST."""
    price, rate = Decimal(str(price)), Decimal(str(rate))
    return _q(price * 100 / (100 + rate))
