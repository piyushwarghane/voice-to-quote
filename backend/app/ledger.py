"""What customers owe a contractor, and marking payments as received.

Shared by the WhatsApp conversation ("hisaab", "paisa aa gaya") and the dashboard, so both always
agree on what is due. Pure DB logic: no messaging here.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import receipts
from app.models import Contractor, Milestone, Quote
from app.pipeline.followups import names_customer, pct_text
from app.pipeline.words import inr

INVOICE_SENT_STATES = ("sent", "viewed", "paid")


def rupees(amount) -> str:
    return inr(amount).removesuffix(".00")


@dataclass
class Due:
    """Something a customer owes: an unpaid invoice we sent, or the next milestone of an accepted quote."""

    button_id: str  # paid:{invoice_id} | msp:{milestone_id}
    who: str
    amount: Decimal
    label: str  # e.g. "invoice INV/26-27/0002" or "Advance 40% (quote Q/26-27/0001)"
    quote_id: int  # the invoice, or the quote the milestone belongs to
    since: datetime | None = None  # invoice sent / quote accepted
    number: str = ""  # the invoice's or quote's number (a UPI payment note may carry it)

    def text(self) -> str:
        return f"{self.who} — {self.label} — ₹{rupees(self.amount)}"

    @property
    def kind(self) -> str:
        return "invoice" if self.button_id.startswith("paid:") else "milestone"

    @property
    def ref_id(self) -> int:
        return int(self.button_id.partition(":")[2])


def who(q: Quote) -> str:
    return q.customer_name or (f"+{q.customer_phone}" if q.customer_phone else "Customer")


def milestones_of(db: Session, quote_id: int) -> list[Milestone]:
    return list(db.scalars(select(Milestone).where(Milestone.quote_id == quote_id).order_by(Milestone.seq)))


def invoice_sent(db: Session, ms: Milestone) -> bool:
    inv = db.get(Quote, ms.invoice_id) if ms.invoice_id else None
    return inv is not None and inv.status in INVOICE_SENT_STATES


def accepted_milestones(db: Session, c: Contractor) -> list[tuple[Milestone, Quote]]:
    """All milestones of accepted quotes (newest quotes first)."""
    return list(db.execute(
        select(Milestone, Quote).join(Quote, Milestone.quote_id == Quote.id)
        .where(Quote.contractor_id == c.id, Quote.status == "accepted")
        .order_by(Quote.accepted_at.desc(), Milestone.seq)
    ).all())


def milestone_open(db: Session, ms: Milestone) -> bool:
    """No invoice sent for it yet."""
    return ms.status != "invoiced" and not invoice_sent(db, ms)


def open_milestones(db: Session, c: Contractor) -> list[tuple[Milestone, Quote]]:
    return [(ms, q) for ms, q in accepted_milestones(db, c) if milestone_open(db, ms)]


def payments_due(db: Session, c: Contractor) -> list[Due]:
    """Unpaid invoices that were sent, then the next unpaid stage of each accepted quote (unless that
    stage's invoice is already listed)."""
    dues: list[Due] = []
    invoices = db.scalars(
        select(Quote).where(Quote.contractor_id == c.id, Quote.kind == "invoice", Quote.status.in_(("sent", "viewed")))
        .order_by(Quote.sent_at.desc())
    ).all()
    for inv in invoices:
        dues.append(Due(f"paid:{inv.id}", who(inv), inv.grand_total, f"invoice {inv.number}", inv.id, inv.sent_at,
                        inv.number or ""))
    accepted = db.scalars(
        select(Quote).where(Quote.contractor_id == c.id, Quote.kind == "quote", Quote.status == "accepted")
        .order_by(Quote.accepted_at.desc())
    ).all()
    for q in accepted:
        nxt = next((m for m in milestones_of(db, q.id) if m.status != "paid"), None)
        if nxt is not None and not invoice_sent(db, nxt):  # a sent invoice is listed above
            dues.append(Due(f"msp:{nxt.id}", who(q), nxt.amount,
                            f"{nxt.name} {pct_text(nxt.percent)}% (quote {q.number})", q.id, q.accepted_at,
                            q.number or ""))
    return dues


AMOUNT_SLACK = Decimal("1")  # grand totals are rounded to the rupee


def match_payment(dues: list[Due], amount: Decimal | None, payer: str | None = None, note: str | None = None
                  ) -> list[Due]:
    """Which dues a received payment (from a UPI screenshot or bank SMS) is likely for, best first.
    A document number in the payment note wins; then the amount (to the rupee), narrowed by the payer's
    name when that leaves some. Empty when nothing fits: the caller lists everything instead."""
    if note:
        by_number = [d for d in dues if d.number and d.number.lower() in note.lower()]
        if by_number:
            return by_number
    if amount is None:
        return []
    same = [d for d in dues if abs(d.amount - amount) <= AMOUNT_SLACK]
    if payer and len(same) > 1:
        named = [d for d in same if names_customer(payer, d.who)]
        same = named or same
    return same


def upcoming_stages(db: Session, c: Contractor, dues: list[Due]) -> list[tuple[Milestone, Quote]]:
    """Later stages of accepted quotes: not due yet (work not done), no invoice sent."""
    listed = {d.button_id for d in dues}
    return [(ms, q) for ms, q in open_milestones(db, c) if ms.status == "pending" and f"msp:{ms.id}" not in listed]


class PaymentError(ValueError):
    """The thing to mark paid isn't the contractor's, or isn't in a payable state."""


def mark_invoice_paid(db: Session, c: Contractor, invoice_id: int, now: datetime | None = None
                      ) -> tuple[Quote, Milestone | None, bool]:
    """Invoice (and its milestone) -> paid; scheduled reminders see the status and stop.
    Returns (invoice, milestone, was already paid). Commits."""
    inv = db.get(Quote, invoice_id)
    if inv is None or inv.contractor_id != c.id or inv.kind != "invoice" or \
            inv.status not in ("confirmed", "sent", "viewed", "paid"):
        raise PaymentError("invoice not active")
    ms = db.scalar(select(Milestone).where(Milestone.invoice_id == inv.id))
    if inv.status == "paid":
        return inv, ms, True
    now = now or datetime.now(timezone.utc)
    inv.status, inv.paid_at = "paid", now
    if ms is not None:
        ms.status, ms.paid_at = "paid", now
    db.commit()
    return inv, ms, False


def mark_milestone_paid(db: Session, c: Contractor, milestone_id: int, now: datetime | None = None
                        ) -> tuple[Milestone, Quote, bool]:
    """A stage of an accepted quote paid before (or without) its own invoice, e.g. the advance asked on
    the quote's pay page. Returns (milestone, quote, was already paid). Commits.
    If the stage's invoice hasn't been sent, a receipt voucher is issued in the same transaction
    (gst-rules rule 8; see receipts.py)."""
    ms = db.get(Milestone, milestone_id)
    quote = db.get(Quote, ms.quote_id) if ms else None
    if quote is None or quote.contractor_id != c.id or quote.status != "accepted":
        raise PaymentError("stage not active")
    if ms.status == "paid":
        return ms, quote, True
    ms.status, ms.paid_at = "paid", now or datetime.now(timezone.utc)
    if not invoice_sent(db, ms):
        receipts.issue(db, c, ms, quote)
    db.commit()
    return ms, quote, False
