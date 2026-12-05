"""Receipt vouchers for payments received before the invoice (gst-rules rule 8, CGST Rule 50). [CA]

When the contractor records money received toward a payment stage whose invoice has not been sent yet
(typically the advance asked on the quote's pay page), the supplier owes GST on that advance and must issue
a receipt voucher. We issue one per payment (so a part-paid advance has several), in its own series
`RV/{FY}/0001`:

- regular scheme: RECEIPT VOUCHER with the tax in it (CGST+SGST, or IGST for a site in another state).
  A payment of the whole stage carries the milestone's frozen lines, so the stage's later tax invoice
  charges exactly the same tax; a part payment carries its share, treating the amount received as
  GST-inclusive (gst-rules rule 10) [CA];
- composition / unregistered: a PAYMENT RECEIPT without tax lines (they collect no GST).

The stage's later invoice lists the vouchers and the balance still payable (`advance_note`).
Nothing here messages anyone: the contractor forwards the PDF, and the customer's pay page links it.
"""

import secrets
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Contractor, Milestone, Payment, Quote, ReceiptVoucher
from app.pipeline.gst import IST, Totals, compute_totals, exclusive_of_gst, financial_year
from app.pipeline.words import inr


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def for_milestone(db: Session, milestone_id: int) -> list[ReceiptVoucher]:
    return list(db.scalars(select(ReceiptVoucher).where(ReceiptVoucher.milestone_id == milestone_id)
                           .order_by(ReceiptVoucher.id)))


def share_lines(lines: list[dict], stage_total: Decimal, received: Decimal, taxed: bool = True) -> list[dict]:
    """A part payment's share of the stage's lines. Regular scheme: its GST-inclusive share (each line's gross,
    amount + its GST, scaled by received / stage gross, then split back into taxable value). [CA]
    Composition / unregistered (`taxed=False`): no GST is charged (gst-rules rule 2/3), so the rate-card's GST %
    is ignored and each line is simply its share of what was received."""
    priced = [ln for ln in lines if ln.get("amount") is not None]

    def rate(ln: dict) -> Decimal:
        return Decimal(str(ln.get("gst_rate") or 0)) if taxed else Decimal("0")

    gross = [Decimal(str(ln["amount"])) * (100 + rate(ln)) / 100 for ln in priced]
    total = sum(gross, Decimal("0")) or Decimal(stage_total)
    out = []
    for ln, g in zip(priced, gross):
        taxable = exclusive_of_gst(g * Decimal(received) / total, rate(ln))
        out.append({**ln, "description": f"Part payment towards {ln['description']}", "qty": "1",
                    "rate": str(taxable), "amount": str(taxable)})
    return out


def issue(db: Session, c: Contractor, ms: Milestone, quote: Quote, payment: Payment) -> ReceiptVoucher:
    """The voucher for one payment toward a stage whose invoice wasn't sent (in the caller's transaction)."""
    if (rv := db.scalar(select(ReceiptVoucher).where(ReceiptVoucher.payment_id == payment.id))) is not None:
        return rv
    received = _aware(payment.received_at)
    prefix = f"RV/{financial_year(received)}/"  # 14 characters: fits Rule 46/50's 16
    seq = db.scalar(select(func.count()).select_from(ReceiptVoucher).where(
        ReceiptVoucher.contractor_id == c.id, ReceiptVoucher.number.like(f"{prefix}%")))
    whole = Decimal(payment.amount) == Decimal(ms.amount)
    lines = ms.lines if whole else share_lines(ms.lines or [], ms.amount, payment.amount,
                                               taxed=c.gst_scheme == "regular")
    rv = ReceiptVoucher(contractor_id=c.id, quote_id=quote.id, milestone_id=ms.id, payment_id=payment.id,
                        number=f"{prefix}{seq + 1:04d}", amount=payment.amount, lines=lines, received_at=received,
                        public_token=secrets.token_urlsafe(9))
    db.add(rv)
    db.flush()
    return rv


def totals_of(c: Contractor, quote: Quote, rv: ReceiptVoucher) -> Totals:
    return compute_totals(rv.lines or [], c.state_code, quote.site_state_code, c.gst_scheme)


def date_text(dt: datetime) -> str:
    return _aware(dt).astimezone(IST).strftime("%d-%m-%Y")


def advance_note(db: Session, invoice: Quote) -> str | None:
    """For a milestone invoice whose stage was paid (in part) earlier: the line that ties it to the vouchers."""
    ms = db.scalar(select(Milestone).where(Milestone.invoice_id == invoice.id))
    rvs = for_milestone(db, ms.id) if ms else []
    if not rvs:
        return None
    got = sum((Decimal(r.amount) for r in rvs), Decimal("0"))
    refs = ", ".join(f"{r.number} dated {date_text(r.received_at)}" for r in rvs)
    noun = "Receipt Voucher" if len(rvs) == 1 else "Receipt Vouchers"
    balance = max(Decimal("0"), Decimal(invoice.grand_total or 0) - got)
    return (f"Amount of Rs. {inr(got)} received in advance against {noun} {refs}; GST on it was paid then. "
            f"Balance payable: Rs. {inr(balance)}.")


def pdf_filename(rv: ReceiptVoucher) -> str:
    return f"Receipt-{rv.number.replace('/', '-')}.pdf"


async def load_pdf(storage, db: Session, rv: ReceiptVoucher) -> bytes:
    """The stored PDF, rendered and stored on first use (commits the key)."""
    if rv.pdf_key:
        try:
            return await storage.get(rv.pdf_key)
        except FileNotFoundError:
            pass
    from app.pdf.render import render_receipt_pdf

    c, quote, ms = db.get(Contractor, rv.contractor_id), db.get(Quote, rv.quote_id), db.get(Milestone, rv.milestone_id)
    data = render_receipt_pdf(c, quote, ms, rv, totals_of(c, quote, rv))
    rv.pdf_key = f"pdfs/{c.id}/{pdf_filename(rv)}"
    await storage.put(rv.pdf_key, data, "application/pdf")
    db.commit()
    return data
