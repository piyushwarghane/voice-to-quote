from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Contractor(Base):
    __tablename__ = "contractors"

    id: Mapped[int] = mapped_column(primary_key=True)
    wa_phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # E.164 without '+', e.g. 919876543210
    business_name: Mapped[str] = mapped_column(String(200))
    owner_name: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    state_code: Mapped[str] = mapped_column(String(2), default="27")  # GST state code; 27 = Maharashtra
    gst_scheme: Mapped[str] = mapped_column(String(20), default="regular")  # regular | composition | unregistered
    upi_vpa: Mapped[str | None] = mapped_column(String(100), nullable=True)
    language: Mapped[str] = mapped_column(String(20), default="hinglish")
    # Advance asked for on the customer's pay page, % of grand total; null = full amount
    advance_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    # Payment schedule for accepted quotes, e.g. [{"name": "Advance", "percent": "40", "aliases": [...]}, ...]
    # (pipeline.followups.parse_schedule). Null = advance_percent + balance, or one full payment.
    milestones: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Last message FROM the contractor: free-form replies are allowed for 24 h after it (WhatsApp CSW)
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    rate_items: Mapped[list["RateItem"]] = relationship(back_populates="contractor", cascade="all, delete-orphan")


class RateItem(Base):
    __tablename__ = "rate_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    aliases: Mapped[str] = mapped_column(Text, default="")  # '|' separated, e.g. "khidki|sliding window"
    # Hinglish/Marathi names suggested by the LLM (app/aliases.py), '|' separated. Kept apart from `aliases`
    # (the contractor's own, never overwritten). NULL = not generated yet; "" = generated, none kept.
    auto_aliases: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(100), default="")
    uom: Mapped[str] = mapped_column(String(20))  # canonical: sqft sqm rft rmt nos kw point lumpsum kg ...
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    hsn_sac: Mapped[str] = mapped_column(String(10), default="")
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("18"))

    contractor: Mapped[Contractor] = relationship(back_populates="rate_items")

    def alias_list(self) -> list[str]:
        return [a.strip() for a in self.aliases.split("|") if a.strip()]

    def auto_alias_list(self) -> list[str]:
        return [a.strip() for a in (self.auto_aliases or "").split("|") if a.strip()]

    def match_names(self) -> list[str]:
        """Everything a spoken item may be matched against: the name, the contractor's aliases, then auto ones."""
        return [self.name, *self.alias_list(), *self.auto_alias_list()]


class Quote(Base):
    __tablename__ = "quotes"
    __table_args__ = (UniqueConstraint("contractor_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    # quote: a quotation (voice note). invoice: a tax invoice / bill of supply (paper bill, Phase 3)
    kind: Mapped[str] = mapped_column(String(10), default="quote", server_default="quote")
    # draft -> awaiting_confirm -> confirmed -> sent -> viewed -> accepted ; or cancelled
    #   sent/viewed -> rejected (contractor marks it, or the customer declines on the pay page)
    #   sent/viewed -> expired (QUOTE_VALID_DAYS after sending); rejected/expired -> renewed back to sent/viewed
    # invoices: awaiting_confirm -> confirmed -> sent -> viewed -> paid ; or cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    customer_phone: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    customer_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)  # printed on tax invoices
    site_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    transcript: Mapped[str] = mapped_column(Text, default="")
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)  # last Extraction (LLM output, as JSON)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # priced lines (see pipeline.pricing)
    questions: Mapped[list] = mapped_column(JSON, default=list)
    pdf_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # key in app.storage
    grand_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)  # frozen at confirm
    # Unguessable id for customer-facing links (/pay/{token}, /q/{token}.pdf) and template button payloads
    public_token: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # invoices
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # quotes, set on send
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[str | None] = mapped_column(String(10), nullable=True)  # contractor | customer
    reject_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)  # customer's, from the pay page
    # Read-backs sent for this draft (first one + one per correction): pilot metric "corrections per quote"
    readbacks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Milestone(Base):
    """One stage of a quote's payment schedule (Phase 4). Frozen when the quote is confirmed, so the
    milestones always add up to that quote. Each one becomes its own tax invoice (`invoice_id`)."""

    __tablename__ = "milestones"
    __table_args__ = (UniqueConstraint("quote_id", "seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # 1-based order
    name: Mapped[str] = mapped_column(String(40))
    percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # invoice lines (pipeline.followups.split_schedule)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # grand total of those lines
    # pending -> invoiced (invoice sent) -> paid. Can go pending -> paid when paid before any invoice
    # (e.g. the advance asked on the quote's own pay page).
    status: Mapped[str] = mapped_column(String(10), default="pending")
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id"), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Payment(Base):
    """Money a customer paid, as recorded by the contractor (payments are UPI-only and marked by them).
    Toward a payment stage (`milestone_id`) and/or a sent invoice (`invoice_id`); a stage is paid once its
    payments add up to its amount, so part payments are just several rows."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id"), index=True)  # the quote, or a stand-alone invoice
    milestone_id: Mapped[int | None] = mapped_column(ForeignKey("milestones.id"), nullable=True, index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id"), nullable=True, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    upi_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payer: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source: Mapped[str] = mapped_column(String(12), default="whatsapp")  # whatsapp | dashboard
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReceiptVoucher(Base):
    """GST receipt voucher (Rule 50, gst-rules rule 8) for money received toward a payment stage before its
    own invoice was issued, e.g. the advance. One per payment, so a part-paid advance has several. A full
    payment carries the milestone's frozen lines; a part payment its GST-inclusive share of them."""

    __tablename__ = "receipt_vouchers"
    __table_args__ = (UniqueConstraint("contractor_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id"), index=True)  # the accepted quote
    milestone_id: Mapped[int] = mapped_column(ForeignKey("milestones.id"), index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"), nullable=True, unique=True)
    number: Mapped[str] = mapped_column(String(16))  # RV/{FY}/0001, own series
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # amount received (incl. GST)
    lines: Mapped[list] = mapped_column(JSON, default=list)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    public_token: Mapped[str] = mapped_column(String(32), unique=True)  # customer link /r/{token}.pdf
    pdf_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PendingMedia(Base):
    """Photos received before the voice note they belong to."""

    __tablename__ = "pending_media"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    storage_key: Mapped[str] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(String(50))
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id"), nullable=True)
    rate_card_draft_id: Mapped[int | None] = mapped_column(ForeignKey("rate_card_drafts.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RateCardDraft(Base):
    """Rate-card rows read from photos of the contractor's old quotes/bills, waiting for their ✅."""

    __tablename__ = "rate_card_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="awaiting_confirm")  # | applied | cancelled
    items: Mapped[list] = mapped_column(JSON, default=list)  # see app.ratecard.rate_card_proposals
    skipped: Mapped[list] = mapped_column(JSON, default=list)  # descriptions we could not turn into a row
    # From the paper: True/False if it says so, None = ask the contractor
    prices_include_gst: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InboundMessage(Base):
    """De-duplicates WhatsApp webhook retries."""

    __tablename__ = "inbound_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wa_message_id: Mapped[str] = mapped_column(String(100), unique=True)
    from_phone: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboundMessage(Base):
    """Messages we sent that we care about (customer templates), updated from webhook `statuses`."""

    __tablename__ = "outbound_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wa_message_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id"), nullable=True, index=True)
    to_phone: Mapped[str] = mapped_column(String(20))
    template: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="accepted")  # accepted|sent|delivered|read|failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Job(Base):
    """Durable work queue (see app.jobs). Also the scheduler: a job runs at or after `run_at`."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "status", "run_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    # Jobs sharing a key never run concurrently (e.g. the sender's phone: keep their messages in order)
    key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued | running | done | dead
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CustomerProof(Base):
    """A payment screenshot / PDF receipt / bank SMS that a customer sent to the bot. Kept until the contractor
    checks their bank and taps (cp:{id}:…) or says no; nothing is recorded from it on its own."""

    __tablename__ = "customer_proofs"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id"))  # the customer's latest sent quote/invoice
    from_phone: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(12))  # screenshot | pdf | sms
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # the picture / PDF
    mime: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sms_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    upi_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)  # the bank's 12-digit UTR
    app_txn_id: Mapped[str | None] = mapped_column(String(40), nullable=True)  # e.g. PhonePe "T2612…"
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)  # sha256 of the file
    payee: Mapped[str | None] = mapped_column(String(120), nullable=True)  # who it says was paid
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | recorded | declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Signup(Base):
    """A contractor registering over WhatsApp (app/signup.py): the current question and the answers so far.
    Deleted once the Contractor row is created or the person cancels."""

    __tablename__ = "signups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wa_phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    step: Mapped[str] = mapped_column(String(20))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class LoginCode(Base):
    """One-time code sent on WhatsApp to log in to the dashboard. Only a hash is stored."""

    __tablename__ = "login_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DashboardSession(Base):
    """A logged-in dashboard browser. The cookie holds the token; only its hash is stored."""

    __tablename__ = "dashboard_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
