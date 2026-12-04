"""Quote lifecycle after sending: expiry, rejection and renewal. Shared by the WhatsApp conversation, the
customer pay page and the dashboard, so the rules live in one place.

    sent / viewed  --(QUOTE_VALID_DAYS pass, no answer)-->  expired
    sent / viewed / expired  --(contractor marks it lost, or the customer declines on the pay page)-->  rejected
    expired / rejected  --(contractor renews)-->  sent or viewed again, valid for QUOTE_VALID_DAYS more

Nothing here messages anyone: callers decide who to tell. Marking a quote rejected or expired stops its
reminders (each reminder job re-checks the status) and keeps it out of the payments owed (ledger counts
accepted quotes only).
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import settings
from app.jobs import QUOTE_EXPIRE, enqueue
from app.models import Contractor, Quote
from app.pipeline.followups import business_hours

OPEN = ("sent", "viewed")  # with the customer, waiting for an answer
REJECTABLE = OPEN + ("expired",)
RENEWABLE = ("expired", "rejected")


class LifecycleError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def expiry_of(q: Quote) -> datetime | None:
    """When the quote expires (quotes sent before expiry existed count from their send time)."""
    if q.expires_at:
        return _aware(q.expires_at)
    return _aware(q.sent_at) + timedelta(days=settings.quote_valid_days) if q.sent_at else None


def start_validity(db: Session, c: Contractor, q: Quote, now: datetime | None = None) -> None:
    """Set the quote's expiry and schedule the job that expires it (in the caller's transaction).
    The job runs in business hours, since it may ping the contractor."""
    now = now or _now()
    q.expires_at = now + timedelta(days=settings.quote_valid_days)
    enqueue(db, QUOTE_EXPIRE, {"quote_id": q.id}, key=c.wa_phone, run_at=business_hours(q.expires_at))


def expire_if_due(q: Quote, now: datetime | None = None) -> bool:
    """open -> expired once its expiry has passed. False when it was answered, renewed or not yet due."""
    now = now or _now()
    if q.kind != "quote" or q.status not in OPEN:
        return False
    exp = expiry_of(q)
    if exp is None or exp > now:
        return False
    q.status, q.expired_at = "expired", now
    return True


def reject(q: Quote, by: str, reason: str | None = None, now: datetime | None = None) -> bool:
    """-> rejected. Returns False if it already was; raises LifecycleError if it can't be."""
    if q.kind != "quote":
        raise LifecycleError("Only quotations can be marked as rejected.")
    if q.status == "rejected":
        return False
    if q.status not in REJECTABLE:
        raise LifecycleError({
            "accepted": "The customer has already accepted this quote.",
        }.get(q.status, "Only a quote that was sent to the customer can be marked as rejected."))
    q.status, q.rejected_at, q.rejected_by = "rejected", now or _now(), by
    q.reject_reason = (reason or "").strip()[:200] or None
    return True


def renew(db: Session, c: Contractor, q: Quote, now: datetime | None = None) -> None:
    """expired / rejected -> back with the customer for another QUOTE_VALID_DAYS. Their old WhatsApp
    message keeps working: an Accept tap on it is honoured again."""
    if q.kind != "quote" or q.status not in RENEWABLE:
        raise LifecycleError("Only an expired or rejected quote can be renewed.")
    now = now or _now()
    q.status = "viewed" if q.viewed_at else "sent"
    q.expired_at = q.rejected_at = q.rejected_by = q.reject_reason = None
    start_validity(db, c, q, now)
