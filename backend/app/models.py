from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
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
    category: Mapped[str] = mapped_column(String(100), default="")
    uom: Mapped[str] = mapped_column(String(20))  # canonical: sqft sqm rft rmt nos kw point lumpsum kg ...
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    hsn_sac: Mapped[str] = mapped_column(String(10), default="")
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("18"))

    contractor: Mapped[Contractor] = relationship(back_populates="rate_items")

    def alias_list(self) -> list[str]:
        return [a.strip() for a in self.aliases.split("|") if a.strip()]


class Quote(Base):
    __tablename__ = "quotes"
    __table_args__ = (UniqueConstraint("contractor_id", "number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    # draft -> awaiting_confirm -> confirmed -> sent -> viewed -> accepted ; or cancelled
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    customer_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    site_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    transcript: Mapped[str] = mapped_column(Text, default="")
    extraction: Mapped[dict] = mapped_column(JSON, default=dict)  # last Extraction (LLM output, as JSON)
    lines: Mapped[list] = mapped_column(JSON, default=list)  # priced lines (see pipeline.pricing)
    questions: Mapped[list] = mapped_column(JSON, default=list)
    pdf_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    grand_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)  # frozen at confirm
    # Unguessable id for customer-facing links (/pay/{token}, /q/{token}.pdf) and template button payloads
    public_token: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PendingMedia(Base):
    """Photos received before the voice note they belong to."""

    __tablename__ = "pending_media"

    id: Mapped[int] = mapped_column(primary_key=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True)
    path: Mapped[str] = mapped_column(Text)
    mime: Mapped[str] = mapped_column(String(50))
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("quotes.id"), nullable=True)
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
