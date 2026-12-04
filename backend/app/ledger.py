"""What customers owe a contractor, and recording payments received.

Shared by the WhatsApp conversation ("hisaab", "paisa aa gaya", forwarded UPI SMS) and the dashboard, so
both always agree on what is due. Pure DB logic: no messaging here.

Payments are rows (`Payment`), so a stage or invoice can be paid in parts: what's due is its amount minus
the payments toward it, and it becomes `paid` once they cover it (to within AMOUNT_SLACK). Stages and
invoices marked paid before payments were recorded (no rows) count as fully paid by their status.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import receipts
from app.models import Contractor, Milestone, Payment, Quote, ReceiptVoucher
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
    total: Decimal | None = None  # the full amount; `amount` is what's still due
    paid: Decimal = Decimal("0")  # received so far (part payments)

    def text(self) -> str:
        if self.paid > 0:
            return f"{self.who} — {self.label} — ₹{rupees(self.amount)} baaki (₹{rupees(self.paid)} mil chuka)"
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


ZERO = Decimal("0")


def paid_toward(db: Session, ms: Milestone | None = None, inv: Quote | None = None) -> Decimal:
    """Payments recorded toward a stage and/or its invoice (a stage's invoice and the stage are one debt)."""
    conds = ([Payment.milestone_id == ms.id] if ms else []) + ([Payment.invoice_id == inv.id] if inv else [])
    if not conds:
        return ZERO
    return db.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).where(or_(*conds))) or ZERO


def stage_of(db: Session, inv: Quote) -> Milestone | None:
    return db.scalar(select(Milestone).where(Milestone.invoice_id == inv.id))


def invoice_remaining(db: Session, inv: Quote) -> Decimal:
    if inv.status == "paid":
        return ZERO
    return max(ZERO, (inv.grand_total or ZERO) - paid_toward(db, stage_of(db, inv), inv))


def milestone_target(db: Session, ms: Milestone) -> tuple[Decimal, Quote | None]:
    """What the stage costs: its sent invoice's total if there is one, else the schedule amount."""
    inv = db.get(Quote, ms.invoice_id) if ms.invoice_id else None
    if inv is not None and inv.status in INVOICE_SENT_STATES:
        return inv.grand_total or ms.amount, inv
    return ms.amount, None


def milestone_remaining(db: Session, ms: Milestone) -> Decimal:
    if ms.status == "paid":
        return ZERO
    target, inv = milestone_target(db, ms)
    return max(ZERO, target - paid_toward(db, ms, inv))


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
        left = invoice_remaining(db, inv)
        dues.append(Due(f"paid:{inv.id}", who(inv), left, f"invoice {inv.number}", inv.id, inv.sent_at,
                        inv.number or "", inv.grand_total, (inv.grand_total or ZERO) - left))
    accepted = db.scalars(
        select(Quote).where(Quote.contractor_id == c.id, Quote.kind == "quote", Quote.status == "accepted")
        .order_by(Quote.accepted_at.desc())
    ).all()
    for q in accepted:
        nxt = next((m for m in milestones_of(db, q.id) if m.status != "paid"), None)
        if nxt is not None and not invoice_sent(db, nxt):  # a sent invoice is listed above
            got = paid_toward(db, nxt)
            dues.append(Due(f"msp:{nxt.id}", who(q), max(ZERO, nxt.amount - got),
                            f"{nxt.name} {pct_text(nxt.percent)}% (quote {q.number})", q.id, q.accepted_at,
                            q.number or "", nxt.amount, got))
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
    """The thing to mark paid isn't the contractor's, isn't in a payable state, or the amount is wrong."""


class DuplicatePayment(PaymentError):
    """This UPI reference is already recorded (the same SMS forwarded twice)."""


def payment_with_ref(db: Session, c: Contractor, upi_ref: str) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.contractor_id == c.id, Payment.upi_ref == upi_ref[:40]).limit(1))


@dataclass
class Recorded:
    """The outcome of record_payment."""

    payment: Payment | None  # None when it was already fully paid
    parent: Quote  # the accepted quote (stage) or the invoice
    milestone: Milestone | None
    invoice: Quote | None
    amount: Decimal  # recorded now
    remaining: Decimal  # still due after it
    completed: bool  # this payment settled it
    already: bool  # nothing was due
    receipt: ReceiptVoucher | None = None

    @property
    def label(self) -> str:
        if self.invoice is not None and self.milestone is None:
            return f"invoice {self.invoice.number}"
        name = self.milestone.name if self.milestone else "payment"
        return f"{name} (quote {self.parent.number})" if self.invoice is None else f"{name} (invoice {self.invoice.number})"


def record_payment(db: Session, c: Contractor, kind: str, ref_id: int, amount: Decimal | None = None, *,
                   upi_ref: str | None = None, payer: str | None = None, source: str = "whatsapp",
                   now: datetime | None = None) -> Recorded:
    """Record money received toward an invoice (`kind="invoice"`) or a stage of an accepted quote
    (`kind="milestone"`). `amount` None means everything still due. When it covers what's due the invoice /
    stage becomes paid and its reminders stop. Money toward a stage whose invoice wasn't sent yet gets a
    receipt voucher (gst-rules rule 8). Commits."""
    now = now or datetime.now(timezone.utc)
    if upi_ref and payment_with_ref(db, c, upi_ref) is not None:
        raise DuplicatePayment("already recorded")
    if kind == "invoice":
        inv = db.get(Quote, ref_id)
        if inv is None or inv.contractor_id != c.id or inv.kind != "invoice" or \
                inv.status not in ("confirmed", "sent", "viewed", "paid"):
            raise PaymentError("invoice not active")
        ms = stage_of(db, inv)
        parent = db.get(Quote, ms.quote_id) if ms else inv
        due = invoice_remaining(db, inv)
    elif kind == "milestone":
        ms = db.get(Milestone, ref_id)
        parent = db.get(Quote, ms.quote_id) if ms else None
        if parent is None or parent.contractor_id != c.id or parent.status != "accepted":
            raise PaymentError("stage not active")
        _, inv = milestone_target(db, ms)
        due = milestone_remaining(db, ms)
    else:
        raise PaymentError("unknown kind")
    if due <= 0:
        return Recorded(None, parent, ms, inv, ZERO, ZERO, False, True)
    amount = due if amount is None else Decimal(amount).quantize(Decimal("0.01"))
    if amount <= 0:
        raise PaymentError("The amount must be more than zero.")
    if amount > due + AMOUNT_SLACK:
        raise PaymentError(f"Only ₹{rupees(due)} is due.")
    pay = Payment(contractor_id=c.id, quote_id=parent.id, milestone_id=ms.id if ms else None,
                  invoice_id=inv.id if inv else None, amount=amount, received_at=now,
                  upi_ref=(upi_ref or None) and upi_ref[:40], payer=(payer or None) and payer[:80], source=source)
    db.add(pay)
    db.flush()
    left = max(ZERO, due - amount)
    completed = left < AMOUNT_SLACK  # rounding slack: the last rupee is not chased
    if completed:
        left = ZERO
        if inv is not None:
            inv.status, inv.paid_at = "paid", now
        if ms is not None:
            ms.status, ms.paid_at = "paid", now
    rv = None
    if ms is not None and inv is None:  # stage paid (in part) before its invoice was sent
        rv = receipts.issue(db, c, ms, parent, pay)
    db.commit()
    return Recorded(pay, parent, ms, inv, amount, left, completed, False, rv)


def mark_invoice_paid(db: Session, c: Contractor, invoice_id: int, now: datetime | None = None
                      ) -> tuple[Quote, Milestone | None, bool]:
    """Whatever is still due on the invoice is received. Returns (invoice, milestone, was already paid)."""
    r = record_payment(db, c, "invoice", invoice_id, now=now)
    return r.invoice, r.milestone, r.already


def mark_milestone_paid(db: Session, c: Contractor, milestone_id: int, now: datetime | None = None
                        ) -> tuple[Milestone, Quote, bool]:
    """Whatever is still due on the stage is received (with a receipt voucher if its invoice wasn't sent).
    Returns (milestone, quote, was already paid)."""
    r = record_payment(db, c, "milestone", milestone_id, now=now)
    return r.milestone, r.parent, r.already
