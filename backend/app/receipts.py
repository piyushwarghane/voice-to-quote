"""Receipt vouchers for payments received before the invoice (gst-rules rule 8, CGST Rule 50). [CA]

When the contractor marks a payment stage as received and that stage's invoice has not been sent yet
(typically the advance asked on the quote's pay page), the supplier owes GST on the advance and must issue
a receipt voucher. We issue one per milestone, in its own series `RV/{FY}/0001`:

- regular scheme: RECEIPT VOUCHER with the tax in it (CGST+SGST, or IGST for a site in another state),
  from the milestone's frozen lines, so the stage's later tax invoice charges exactly the same tax;
- composition / unregistered: a PAYMENT RECEIPT without tax lines (they collect no GST).

The stage's later invoice says the amount was received against this voucher (`advance_note`).
Nothing here messages anyone: the contractor forwards the PDF, and the customer's pay page links it.
"""

import secrets
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Contractor, Milestone, Quote, ReceiptVoucher
from app.pipeline.gst import IST, Totals, compute_totals, financial_year
from app.pipeline.words import inr


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def for_milestone(db: Session, milestone_id: int) -> ReceiptVoucher | None:
    return db.scalar(select(ReceiptVoucher).where(ReceiptVoucher.milestone_id == milestone_id))


def issue(db: Session, c: Contractor, ms: Milestone, quote: Quote, now: datetime | None = None) -> ReceiptVoucher:
    """The voucher for a stage paid before its invoice (in the caller's transaction). Returns the existing
    one if the stage already has a voucher."""
    if (rv := for_milestone(db, ms.id)) is not None:
        return rv
    received = _aware(ms.paid_at or now or datetime.now(timezone.utc))
    prefix = f"RV/{financial_year(received)}/"  # 14 characters: fits Rule 46/50's 16
    seq = db.scalar(select(func.count()).select_from(ReceiptVoucher).where(
        ReceiptVoucher.contractor_id == c.id, ReceiptVoucher.number.like(f"{prefix}%")))
    rv = ReceiptVoucher(contractor_id=c.id, quote_id=quote.id, milestone_id=ms.id, number=f"{prefix}{seq + 1:04d}",
                        amount=ms.amount, lines=ms.lines, received_at=received,
                        public_token=secrets.token_urlsafe(9))
    db.add(rv)
    db.flush()
    return rv


def totals_of(c: Contractor, quote: Quote, rv: ReceiptVoucher) -> Totals:
    return compute_totals(rv.lines or [], c.state_code, quote.site_state_code, c.gst_scheme)


def date_text(dt: datetime) -> str:
    return _aware(dt).astimezone(IST).strftime("%d-%m-%Y")


def advance_note(db: Session, invoice: Quote) -> str | None:
    """For a milestone invoice whose stage was paid earlier: the line that ties it to the voucher."""
    ms = db.scalar(select(Milestone).where(Milestone.invoice_id == invoice.id))
    rv = for_milestone(db, ms.id) if ms else None
    if rv is None:
        return None
    return (f"Amount of Rs. {inr(rv.amount)} received in advance against Receipt Voucher {rv.number} dated "
            f"{date_text(rv.received_at)}; GST on it was paid then. Balance payable: Rs. 0.00.")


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
