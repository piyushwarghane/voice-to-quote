"""Pilot metrics (plan §9): time from voice note to sent quote, corrections per quote, quote→accept
rate, days to advance received, plus money totals. Used by the dashboard home page (one contractor)
and GET /admin/metrics (every pilot contractor)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ledger
from app.models import Contractor, Milestone, Quote

SENT = ("sent", "viewed", "accepted", "paid", "rejected", "expired")  # reached the customer
CONFIRMED = ("confirmed",) + SENT


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _median(xs: list[float]) -> float | None:
    return round(median(xs), 1) if xs else None


def _money(x: Decimal) -> str:
    return str(x.quantize(Decimal("0.01")))


def contractor_metrics(db: Session, c: Contractor, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    month_ago = now - timedelta(days=30)
    rows = db.scalars(select(Quote).where(Quote.contractor_id == c.id)).all()
    quotes = [q for q in rows if q.kind == "quote"]
    invoices = [q for q in rows if q.kind == "invoice"]

    sent = [q for q in quotes if q.status in SENT and q.sent_at]
    accepted = [q for q in quotes if q.status == "accepted"]
    # Voice note in -> customer has the quote. created_at is when the draft was made from the note.
    minutes_to_send = [(_aware(q.sent_at) - _aware(q.created_at)).total_seconds() / 60 for q in sent]
    corrections = [max((q.readbacks or 0) - 1, 0) for q in rows if q.status in CONFIRMED and q.readbacks]

    first_paid: list[float] = []
    for q in accepted:
        ms = db.scalar(select(Milestone).where(Milestone.quote_id == q.id, Milestone.seq == 1))
        if ms is not None and ms.paid_at and q.accepted_at:
            first_paid.append((_aware(ms.paid_at) - _aware(q.accepted_at)).total_seconds() / 86400)

    # Money in over the last 30 days: paid milestones, plus paid invoices that aren't a milestone's
    milestone_invoice_ids = set(db.scalars(
        select(Milestone.invoice_id).join(Quote, Milestone.quote_id == Quote.id)
        .where(Quote.contractor_id == c.id, Milestone.invoice_id.is_not(None))))
    collected = sum((m.amount for m in db.scalars(
        select(Milestone).join(Quote, Milestone.quote_id == Quote.id)
        .where(Quote.contractor_id == c.id, Milestone.status == "paid")) if m.paid_at and _aware(m.paid_at) >= month_ago),
        Decimal("0"))
    collected += sum((i.grand_total or Decimal("0") for i in invoices
                      if i.status == "paid" and i.id not in milestone_invoice_ids
                      and i.paid_at and _aware(i.paid_at) >= month_ago), Decimal("0"))

    due = sum((d.amount for d in ledger.payments_due(db, c)), Decimal("0"))
    quoted_30d = sum((q.grand_total or Decimal("0") for q in sent if _aware(q.sent_at) >= month_ago), Decimal("0"))
    return {
        "quotes_total": len([q for q in quotes if q.status != "cancelled"]),
        "quotes_sent": len(sent),
        "quotes_accepted": len(accepted),
        "accept_rate": round(len(accepted) / len(sent), 3) if sent else None,
        "drafts_open": len([q for q in rows if q.status == "awaiting_confirm"]),
        "invoices_sent": len([i for i in invoices if i.status in SENT]),
        "median_minutes_to_send": _median(minutes_to_send),
        "avg_corrections": round(sum(corrections) / len(corrections), 2) if corrections else None,
        "median_days_to_advance": _median(first_paid),
        "quoted_30d": _money(quoted_30d),
        "collected_30d": _money(collected),
        "amount_due": _money(due),
    }


def pilot_metrics(db: Session) -> dict:
    """Every contractor's metrics plus pooled medians/rates across the pilot."""
    per = []
    for c in db.scalars(select(Contractor).order_by(Contractor.id)):
        m = contractor_metrics(db, c)
        per.append({"contractor_id": c.id, "business_name": c.business_name, "wa_phone": c.wa_phone,
                    "last_active": _aware(c.last_inbound_at).isoformat() if c.last_inbound_at else None, **m})
    sent = sum(p["quotes_sent"] for p in per)
    acc = sum(p["quotes_accepted"] for p in per)
    return {
        "contractors": len(per),
        "active_7d": sum(1 for c in db.scalars(select(Contractor))
                         if c.last_inbound_at and _aware(c.last_inbound_at) > datetime.now(timezone.utc) - timedelta(days=7)),
        "quotes_sent": sent,
        "accept_rate": round(acc / sent, 3) if sent else None,
        "per_contractor": per,
    }
