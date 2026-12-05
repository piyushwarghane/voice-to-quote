"""Conversation state machine. Two kinds of people message us:

Contractor (registered number):
    photo(s) / PDF -> stored as pending media; a menu offers "Bill banao" / "Rate card banao"
    "bill banao" (caption, text or button) -> paper bill read by vision -> invoice draft read-back
        (same confirm / edit / send loop as a quote; numbered INV/{FY}/0001)
    "rate card banao" -> rates read from old quotes -> rate-card draft -> contractor taps save
    voice/text (no open draft) -> extract -> price -> read-back   [quote: awaiting_confirm]
    reply (open draft) -> confirm | edit (re-price, read-back again) | cancel | new quote
    confirm (no open questions) -> number + PDF to the contractor      [quote: confirmed]
    "📤 Customer ko bhejo" tap -> quote_sent template to the customer  [quote: sent]
    (no customer number yet -> contractor sends the number or shares a contact first)

Customer (the number a quote was sent to):
    template read receipt -> [quote: viewed] (contractor pinged when inside their 24 h window)
    Accept tap -> [quote: accepted], contractor pinged with the payment schedule, customer gets the
        pay link for the first milestone
    Question tap / free text -> relayed to the contractor
    no answer -> quote_reminder template on day 2 and day 5 (scheduled jobs)
    still no answer after QUOTE_VALID_DAYS -> [quote: expired] (contractor pinged inside their window)
    "Not interested" on the pay page -> [quote: rejected], contractor told
    Accept tap on an expired / rejected quote -> customer told, contractor offered a Renew button

Phase 4, payments (contractor):
    confirming a quote freezes its payment schedule (Milestone rows: advance / stages / balance)
    "carcass ho gaya" / "balance ka bill bhejo" -> milestone invoice draft -> same confirm / send loop
    invoice sent -> payment_reminder template at +3 and +7 days until it is marked paid
    "paisa aa gaya" -> which payment? -> tap -> [invoice: paid] / milestone paid, reminders stop
    "hisaab" -> list of what customers still owe
    stage paid before its invoice ("advance aa gaya" -> tap) -> receipt voucher PDF to the contractor (receipts.py)
    forwarded bank SMS, or UPI screenshot ("paisa aa gaya" caption / Payment aaya button) -> matched to a due
        -> same paid:/msp: confirm tap (payments are UPI-only: nothing is marked paid without it)
    "Patil ne mana kar diya" -> which quote? -> tap -> [quote: rejected], reminders stop (customer not told)
    Renew tap on an expired / rejected quote -> back to sent/viewed for QUOTE_VALID_DAYS more

Nothing reaches a customer without the contractor's explicit tap on the send button.
"""

import hashlib
import logging
import re
import secrets
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.jobs import PAYMENT_REMINDER as PAYMENT_REMINDER_JOB
from app.jobs import QUOTE_NUDGE, WA_INBOUND, enqueue
from app import aliases, ledger, lifecycle, receipts, signup
from app.payments.upi_sms import VPA_RE, amount_of, parse_upi_sms, split_refs
from app.ledger import INVOICE_SENT_STATES, Due, PaymentError, milestones_of  # noqa: F401  (re-exported)
from app.models import (Contractor, CustomerProof, InboundMessage, Job, Milestone, OutboundMessage, Payment, PendingMedia,
                        Quote, RateCardDraft, RateItem)
from app.payments.upi import payable_amount, valid_vpa
from app.pdf.render import pdf_filename, render_quote_pdf
from app.pipeline.bill import clean_gstin, invoice_field_questions, price_bill, valid_gstin
from app.pipeline.followups import (MATCH_SCORE, business_hours, contractor_schedule, gst_switch, is_greeting,
                                    is_make_quotation, is_paid, is_payment_claim, wants_estimate,
                                    is_rejection, spoken_amount,
                                    is_status, is_trigger, milestone_score, names_customer, pct_text, split_schedule)
from app.pipeline.gst import compute_totals, financial_year
from app.pipeline.llm import LLM
from app.pipeline.phone import looks_like_phone_only, normalize_in_phone
from app.pipeline.pricing import price_extraction
from app.pipeline.schemas import BillLine, Extraction, PaperBill, PaymentProof
from app.pipeline.states import state_code, state_name
from app.pipeline.words import inr
from app.ratecard import proposal_values, rate_card_proposals
from app.readback import build_readback, lines_summary, rate_card_readback
from app.register import is_register_text
from app.whatsapp import templates as tpl
from app.storage import Storage, get_storage
from app.whatsapp.client import Doc, Messenger

log = logging.getLogger(__name__)

NEW_QUOTE_RE = re.compile(r"^\s*(naya|new|nava|navin)\s+quote\b", re.I)
# Whole-message commands only, so a voice note that merely mentions a "bill" still makes a quote.
_DO = r"(\s+(banao|bana\s*do|banado|bana\s*de|banva|banav[ao]|chahiye|karo|update\s*karo))?\s*[.!]?\s*$"
BILL_RE = re.compile(r"^\s*((isk[oa]|iska|ye|yeh|is)\s+(ka\s+)?)?(bill|invoice|gst\s+bill)" + _DO, re.I)
RATECARD_RE = re.compile(r"^\s*((inse|inka|isse|in\s+se)\s+)?(mera\s+)?rate\s*card" + _DO, re.I)
BATCH_WAIT = timedelta(seconds=20)  # after "bill banao" on a photo, wait for the other pages of the same bill
MAX_PAGES = 10
NOTE_BILL = ("These pages are ONE paper bill or quotation that the contractor wants turned into a GST invoice "
             "for their customer. Read every item row.")
NOTE_RATECARD = ("These are photos of the contractor's own OLD quotations or bills, possibly several different "
                 "documents. We only need the item rates to build their rate card: read every item row from every "
                 "document. Customer fields may be null.")
EXT = {"audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac",
       "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}
CSW = timedelta(hours=23, minutes=30)  # WhatsApp's window is 24 h; keep a margin for clock skew/queueing
PROOF_NEEDED = ("🧾 Payment confirm karne ke liye proof bhejiye:\n"
                "• UPI app ka screenshot (PhonePe / GPay / Paytm mein payment kholkar *Share receipt*), ya\n"
                "• bank ka SMS yahan forward kijiye.\n"
                "Proof milte hi {biz} ko bhej denge.")
CUSTOMER_RELAY_DAYS = 30  # customer messages are relayed to the contractor this long after a quote was sent
STATUS_RANK = {"accepted": 0, "sent": 1, "delivered": 2, "read": 3}
CUSTOMER_ACTIONS = {tpl.ACCEPT, tpl.ASK}
FIRST_CONTACT = (tpl.QUOTE_SENT, tpl.INVOICE_SENT)  # templates that carry the document itself
SENT_STATES = ("sent", "viewed", "accepted", "paid", "rejected", "expired")


@dataclass
class Inbound:
    wa_message_id: str
    from_phone: str
    kind: str  # text | audio | image | button | contact | other
    text: str | None = None  # text body, image caption, or the shared contact's phone
    media_id: str | None = None
    mime: str | None = None
    button_id: str | None = None


@dataclass
class StatusUpdate:
    """Delivery status of a message we sent (webhook `statuses[]`)."""

    wa_message_id: str
    status: str  # sent | delivered | read | failed
    recipient: str
    error: str | None = None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rupees(amount) -> str:
    return ledger.rupees(amount)


def _noun(quote: Quote) -> str:
    return {"invoice": "Invoice", "estimate": "Estimate"}.get(quote.kind, "Quote")


def _scheme(c: Contractor, quote: Quote) -> str:
    """The GST treatment of this document: an estimate shows no GST, whatever the contractor's scheme."""
    return "estimate" if quote.kind == "estimate" else c.gst_scheme


def amount_due(db: Session, quote: Quote, c: Contractor) -> tuple[Decimal, str, bool]:
    """What the customer is asked to pay on the pay page / after accepting: (amount, label, already paid).
    Invoice: what's left of its total. Quote: what's left of its first milestone (the advance, or the full
    amount for a single stage). Part payments already received are taken off."""
    total = quote.grand_total or Decimal("0")
    if quote.kind == "invoice":
        left = ledger.invoice_remaining(db, quote)
        label = "Total amount" if left == total else f"Balance due (invoice total ₹{inr(total)})"
        return left, label, quote.status == "paid"
    ms = milestones_of(db, quote.id)
    if not ms:  # quotes confirmed before Phase 4
        amount = payable_amount(total, c.advance_percent)
        label = f"Advance ({pct_text(c.advance_percent)}% of ₹{inr(total)})" if amount != total else "Total amount"
        return amount, label, False
    first = ms[0]
    left = ledger.milestone_remaining(db, first)
    label = "Total amount" if len(ms) == 1 else f"{first.name} ({pct_text(first.percent)}% of ₹{inr(total)})"
    if 0 < left < first.amount:
        label += f", ₹{inr(first.amount - left)} received"
    return left, label, first.status == "paid"


def command(text: str | None) -> str | None:
    """'bill' / 'ratecard' when the whole message (or photo caption) asks for one, else None."""
    if not text:
        return None
    if BILL_RE.match(text):
        return "bill"
    if RATECARD_RE.match(text):
        return "ratecard"
    return None


def greeting_hint(c: Contractor) -> str:
    """Reply to "Hi" / "namaste" with no draft open: how to start a quote, instead of an empty draft."""
    name = (c.owner_name or "").split()
    return (
        f"🙏 Namaste{' ' + name[0] if name else ''} ji!\n"
        "🎙️ Naya quote: site se *voice note* bhejiye. Customer ka naam, jagah, items aur size boliye.\n"
        "_Jaise: \"Patil ji, Kothrud. Kitchen carcass 42 square feet, loft 2 nos.\"_\n"
        "📄 Kaagaz ka bill: photo bhejkar *bill banao* likhiye.\n"
        "💰 Kiska kitna baaki: *hisaab* likhiye.\n"
        "✅ Payment aaya: bank ka SMS ya UPI screenshot yahan forward kijiye."
    )


class Conversation:
    def __init__(
        self,
        messenger: Messenger,
        llm: LLM,
        transcribe: Callable[[Path], Awaitable[str]],
        session_factory=SessionLocal,
        storage: Storage | None = None,
    ) -> None:
        self.wa = messenger
        self.llm = llm
        self.transcribe = transcribe
        self.session_factory = session_factory
        self.storage = storage or get_storage()

    # ---------- entry points ----------
    async def handle(self, msg: Inbound) -> None:
        with self.session_factory() as db:
            try:
                # Template quick-replies route by their payload, so a contractor testing with their own
                # number as the "customer" still gets the customer flow.
                if msg.kind == "button" and (msg.button_id or "").partition(":")[0] in CUSTOMER_ACTIONS:
                    await self._on_customer_button(db, msg)
                    return
                contractor = db.scalar(select(Contractor).where(Contractor.wa_phone == msg.from_phone))
                if contractor is None:
                    # A customer we sent a quote to is relayed to their contractor; anyone else may register.
                    # The site's "Register" message always goes to signup, even from a customer.
                    wants_signup = msg.kind == "text" and is_register_text(msg.text)
                    if wants_signup or not await self._on_customer_message(db, msg):
                        new = await signup.handle(self.wa, db, msg.from_phone, msg.kind, msg.text, msg.button_id)
                        if new is not None:
                            await self.wa.send_text(new.wa_phone, greeting_hint(new))
                    return
                if (msg.kind == "button" and (msg.button_id or "").startswith(signup.PREFIX + ":")) or (
                        msg.kind == "text" and is_register_text(msg.text)):
                    contractor.last_inbound_at = _now()
                    db.commit()
                    await self.wa.send_text(contractor.wa_phone, "✅ Aap pehle se registered hain.\n\n"
                                            + greeting_hint(contractor))
                    return
                contractor.last_inbound_at = _now()
                db.commit()
                await self._dispatch(db, contractor, msg)
            except Exception:
                # At-most-once on purpose: re-running a half-done step (LLM call, new draft, messages
                # already sent) is worse than asking the user to resend. So never let this escape to
                # the job queue's retry; transient WhatsApp errors are retried per request in the client.
                log.exception("Failed handling message %s", msg.wa_message_id)
                db.rollback()
                try:
                    await self.wa.send_text(msg.from_phone, "⚠️ Kuch gadbad ho gayi. Kripya dobara bhejiye.")
                except Exception:
                    log.exception("Could not tell %s about the failure either", msg.from_phone)

    async def handle_status(self, st: StatusUpdate) -> None:
        with self.session_factory() as db:
            om = db.scalar(select(OutboundMessage).where(OutboundMessage.wa_message_id == st.wa_message_id))
            if om is None or om.status == "failed":
                return
            quote = db.get(Quote, om.quote_id) if om.quote_id else None
            if st.status == "failed":
                om.status, om.error = "failed", st.error
                if om.template not in FIRST_CONTACT:  # a reminder failed: record it, nothing to undo
                    log.warning("template %s to %s failed: %s", om.template, om.to_phone, st.error)
                    db.commit()
                    return
                if quote and quote.status == "sent":
                    quote.status = "confirmed"  # lets the contractor fix the number and tap send again
                db.commit()
                if quote:
                    c = db.get(Contractor, quote.contractor_id)
                    await self._notify(
                        c, quote,
                        f"⚠️ {_noun(quote)} {quote.number} customer (+{om.to_phone}) tak nahi pahuncha. "
                        "Sahi WhatsApp number bhejiye, ya PDF khud forward kar dijiye.",
                        (tpl.SEND_FAILED, tpl.send_failed_components(
                            "invoice" if quote.kind == "invoice" else "quotation", quote.number or "-", om.to_phone)),
                    )
                return
            if STATUS_RANK.get(st.status, -1) <= STATUS_RANK.get(om.status, -1):
                return  # statuses can arrive out of order; only move forward
            om.status = st.status
            viewed = st.status == "read" and quote and quote.status == "sent" and om.template in FIRST_CONTACT
            if viewed:
                quote.status, quote.viewed_at = "viewed", _now()
            db.commit()
            if viewed:  # nice to know: free-form inside the window only, never a paid template
                c = db.get(Contractor, quote.contractor_id)
                who = quote.customer_name or f"+{om.to_phone}"
                await self._notify(c, quote, f"👀 {who} ne {_noun(quote).lower()} {quote.number} dekh liya.", None)

    # ---------- contractor ----------
    async def _dispatch(self, db: Session, c: Contractor, msg: Inbound) -> None:
        if msg.kind == "image" or (msg.kind == "document" and _page_mime(msg.mime)):
            await self._on_image(db, c, msg)
        elif msg.kind == "document":
            await self.wa.send_text(c.wa_phone, "📎 Sirf PDF ya photo padh sakta hoon.")
        elif msg.kind == "button":
            await self._on_button(db, c, msg.button_id or "")
        elif msg.kind == "contact":
            phone = normalize_in_phone(msg.text)
            if phone:
                await self._on_phone(db, c, phone)
            else:
                await self.wa.send_text(c.wa_phone, "Is contact mein Indian mobile number nahi mila.")
        elif msg.kind == "audio":
            _, data, mime = await self._save_media(c, msg.media_id, msg.mime)
            text = await self._transcribe_bytes(data, mime)
            if not text:
                await self.wa.send_text(c.wa_phone, "🎙️ Voice note samajh nahi aaya. Thoda saaf bolkar dobara bhejiye.")
                return
            await self.wa.send_text(c.wa_phone, f"🎙️ Suna: _{text}_")
            await self._on_text(db, c, text)
        elif msg.kind == "text" and msg.text:
            await self._on_text(db, c, msg.text)
        else:
            await self.wa.send_text(c.wa_phone, "Voice note, text ya photo bhejiye.")

    async def _on_image(self, db: Session, c: Contractor, msg: Inbound) -> None:
        key, _, mime = await self._save_media(c, msg.media_id, msg.mime)
        already = self._pending_media(db, c)
        db.add(PendingMedia(contractor_id=c.id, storage_key=key, mime=mime or "image/jpeg"))
        action = command(msg.text)
        if not action and msg.text and is_paid(msg.text):  # screenshot captioned "paisa aa gaya"
            db.flush()
            await self._read_payment_screenshot(db, c, self._pending_media(db, c)[-1:])
            return
        if action:
            # Pages of one bill arrive as separate messages (often with the caption on the first one):
            # start reading a little later, through the job queue, so the remaining pages are included.
            if self._go_queued(db, c):
                db.commit()
                return
            go = Inbound(f"{msg.wa_message_id}:go", c.wa_phone, "button", button_id=f"{action}:go")
            enqueue(db, WA_INBOUND, asdict(go), key=c.wa_phone, run_at=_now() + BATCH_WAIT)
            db.commit()
            await self.wa.send_text(c.wa_phone, "📄 Mil gaya. Aur pages/photos hain to abhi bhej dijiye, "
                                                f"{BATCH_WAIT.seconds} sec mein padhna shuru karta hoon.")
            return
        db.commit()
        if not already:
            await self.wa.send_buttons(
                c.wa_phone,
                "📷 Mil gaya.\n🎙️ Site ki photo hai? Ab voice note bhejiye.\n"
                "📄 Kaagaz ka bill/quotation hai? *Bill banao* dabaiye.\n"
                "📒 Purane quotes se rate card banana hai? *Rate card* dabaiye.\n"
                "💰 Customer ke UPI payment ka screenshot hai? *Payment aaya* dabaiye.",
                [("bill:go", "📄 Bill banao"), ("ratecard:go", "📒 Rate card banao"), ("pay:go", "💰 Payment aaya")],
            )

    async def _on_text(self, db: Session, c: Contractor, text: str) -> None:
        if action := command(text):
            await (self._new_bill if action == "bill" else self._new_rate_card)(db, c)
            return
        if (proof := parse_upi_sms(text)) is not None:
            # A forwarded bank SMS is never a reply to a draft, so this is checked even with one open.
            await self._on_payment_proof(db, c, proof)
            return
        open_quote = self._open_quote(db, c)
        if open_quote is None:
            # Phase 4 messages about money already quoted. Only with no draft open, so a reply to a
            # read-back ("haan ho gaya") is never taken for a payment or a stage.
            if is_greeting(text):
                await self.wa.send_text(c.wa_phone, greeting_hint(c))
                return
            if is_status(text):
                await self._payment_status(db, c)
                return
            if is_paid(text):
                await self._on_paid_text(db, c, text)
                return
            if is_rejection(text) and await self._on_reject_text(db, c, text):
                return
            if is_make_quotation(text) and await self._on_make_quotation_text(db, c, text):
                return
            if is_trigger(text) and await self._on_milestone_text(db, c, text):
                return
        if open_quote is None and (phone := looks_like_phone_only(text)):
            await self._on_phone(db, c, phone)
            return
        if open_quote and open_quote.kind in ("quote", "estimate") and (to := gst_switch(text)) and to != open_quote.kind:
            await self._switch_kind(db, c, open_quote, to)  # "bina GST" / "GST ke saath" on the read-back
            return
        if open_quote and not NEW_QUOTE_RE.match(text):
            await self._on_reply(db, c, open_quote, text)
        else:
            if open_quote:
                open_quote.status = "cancelled"
                db.commit()
            await self._new_quote(db, c, text)

    async def _on_phone(self, db: Session, c: Contractor, phone: str) -> None:
        """Contractor sent a bare number / shared a contact: it's the customer's number."""
        draft = self._open_quote(db, c)
        if draft is not None:
            draft.customer_phone = phone
            db.commit()
            await self.wa.send_text(c.wa_phone, f"📇 Customer number save kiya: +{phone}")
            return
        quote = db.scalar(
            select(Quote).where(Quote.contractor_id == c.id, Quote.status == "confirmed", Quote.kind != "estimate")
            .order_by(Quote.id.desc()).limit(1)
        )
        if quote is None:
            await self.wa.send_text(c.wa_phone, "Number mila, lekin bhejne ke liye koi taiyaar quote nahi hai.")
            return
        quote.customer_phone = phone
        db.commit()
        await self._offer_send(c, quote, phone)

    async def _new_quote(self, db: Session, c: Contractor, text: str) -> None:
        await self.wa.send_text(c.wa_phone, "⏳ Quote bana raha hoon...")
        media = self._pending_media(db, c)
        images = [(await self.storage.get(m.storage_key), m.mime) for m in media]
        extraction = await self.llm.extract(text, images, [aliases.card_label(r) for r in c.rate_items])
        kind = "estimate" if wants_estimate(text) else "quote"
        quote = Quote(contractor_id=c.id, kind=kind, status="awaiting_confirm", transcript=text)
        db.add(quote)
        db.flush()
        for m in media:
            m.quote_id = quote.id
        await self._reprice_and_readback(db, c, quote, extraction)

    async def _on_reply(self, db: Session, c: Contractor, quote: Quote, text: str) -> None:
        invoice = quote.kind == "invoice"
        interpret = self.llm.interpret_bill_reply if invoice else self.llm.interpret_reply
        decision = await interpret(quote.extraction, lines_summary(quote.lines), quote.questions, text)
        if decision.intent == "confirm":
            await self._confirm(db, c, quote)
        elif decision.intent == "cancel":
            quote.status = "cancelled"
            db.commit()
            await self.wa.send_text(c.wa_phone, f"❌ {_noun(quote)} cancel kar diya.")
        elif decision.intent == "edit" and decision.updated is not None:
            quote.transcript = f"{quote.transcript}\n[correction] {text}"
            if invoice:
                await self._reprice_bill_and_readback(db, c, quote, decision.updated)
            else:
                await self._reprice_and_readback(db, c, quote, decision.updated)
        elif decision.intent == "new_quote":
            quote.status = "cancelled"
            db.commit()
            await self._new_quote(db, c, text)
        else:
            await self.wa.send_text(
                c.wa_phone, decision.reply_text
                or f"Samjha nahi. {_noun(quote)} sahi hai to 'haan' likhiye, ya badlaav batayein."
            )

    async def _on_button(self, db: Session, c: Contractor, button_id: str) -> None:
        action, _, qid = button_id.partition(":")
        if action == "bill":
            await self._new_bill(db, c)
            return
        if action == "ratecard":
            await self._new_rate_card(db, c)
            return
        if action == "pay":
            rows = self._pending_media(db, c)
            await self._read_payment_screenshot(db, c, rows[-1:])
            return
        if action in ("rc_save", "rc_incl", "rc_cancel"):
            await self._on_rate_card_button(db, c, action, qid)
            return
        if action == "ms":
            await self._start_milestone_invoice(db, c, qid)
            return
        if action in ("est", "gstq", "toq"):
            q = db.get(Quote, int(qid)) if qid.isdigit() else None
            if q is None or q.contractor_id != c.id:
                await self.wa.send_text(c.wa_phone, "Yeh draft ab active nahi hai.")
            elif action == "toq":
                await self._estimate_to_quote(db, c, q)
            else:
                await self._switch_kind(db, c, q, "estimate" if action == "est" else "quote")
            return
        if action == "paid":
            await self._mark_invoice_paid(db, c, qid)
            return
        if action == "pp":
            await self._mark_part_paid(db, c, qid)
            return
        if action == "msp":
            await self._mark_milestone_paid(db, c, qid)
            return
        if action in (tpl.SEE_PROOF, "cp", "cpn"):
            await self._on_customer_proof_button(db, c, action, qid)
            return
        if action == "rej":
            await self._mark_rejected(db, c, qid)
            return
        if action == "renew":
            await self._renew(db, c, qid)
            return
        if action == "no":
            await self.wa.send_text(c.wa_phone, "👍 Theek hai.")
            return
        quote = db.get(Quote, int(qid)) if qid.isdigit() else None
        if quote is None or quote.contractor_id != c.id:
            await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
            return
        if action in ("confirm", "cancel"):
            if quote.status != "awaiting_confirm":
                await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
            elif action == "confirm":
                await self._confirm(db, c, quote)
            else:
                quote.status = "cancelled"
                db.commit()
                await self.wa.send_text(c.wa_phone, f"❌ {_noun(quote)} cancel kar diya.")
        elif action == "send":
            if quote.kind == "estimate":
                await self.wa.send_text(c.wa_phone, "📝 Estimate customer ko seedha nahi jaata: PDF khud forward kijiye. "
                                                    "Customer maan jaaye toh *📋 Quotation banao* dabaiye.")
            elif quote.status == "confirmed":
                await self._send_to_customer(db, c, quote)
            elif quote.status in SENT_STATES:
                await self.wa.send_text(c.wa_phone, f"{_noun(quote)} {quote.number} pehle hi customer ko bhej diya gaya hai.")
            else:
                await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
        elif action == "keep":
            await self.wa.send_text(c.wa_phone, "👍 Theek hai, PDF khud forward kar dijiye.")

    # ---------- customer ----------
    async def _on_customer_button(self, db: Session, msg: Inbound) -> None:
        action, _, token = (msg.button_id or "").partition(":")
        quote = db.scalar(select(Quote).where(Quote.public_token == token)) if token else None
        # Only the number the quote was sent to may act on it.
        if (quote is None or quote.customer_phone != msg.from_phone or quote.status == "cancelled"
                or (quote.kind == "invoice" and action == tpl.ACCEPT)):
            await self.wa.send_text(msg.from_phone, "Yeh quote ab active nahi hai.")
            return
        c = db.get(Contractor, quote.contractor_id)
        who = quote.customer_name or f"+{msg.from_phone}"

        if action == tpl.ASK:
            await self.wa.send_text(msg.from_phone, f"Apna sawal yahin likh dijiye, hum {c.business_name} tak pahuncha denge.")
            await self._notify(c, quote, f"❓ {who} ko quote {quote.number} par kuch poochna hai. Number: +{msg.from_phone}",
                               (tpl.CUSTOMER_MESSAGE,
                                tpl.customer_message_components(who, quote.number or "-", msg.from_phone)))
            return

        if quote.status == "accepted":
            await self.wa.send_text(msg.from_phone, "✅ Yeh quote pehle hi accept ho chuka hai.")
            return
        if lifecycle.expire_if_due(quote):  # past its date, though the expiry job hasn't run yet
            db.commit()
        if quote.status in lifecycle.RENEWABLE:
            # Expired, or declined earlier: the customer wants it after all. The contractor decides.
            why = "expire ho gaya hai" if quote.status == "expired" else "band kar diya gaya tha"
            await self.wa.send_text(msg.from_phone, f"⌛ Yeh quotation {why}. {c.business_name} ko bata diya hai, "
                                                    "woh aapse sampark karenge.")
            await self._notify(
                c, quote,
                f"🔔 {who} quote {quote.number} (₹{_rupees(quote.grand_total)}) accept karna chahte hain, lekin "
                f"woh {'expire ho chuka hai' if quote.status == 'expired' else 'rejected mark hai'}.\n"
                f"Renew karein to unka Accept phir se chalega ({settings.quote_valid_days} din). Number: +{msg.from_phone}",
                (tpl.CUSTOMER_MESSAGE, tpl.customer_message_components(who, quote.number or "-", msg.from_phone)),
                buttons=[(f"renew:{quote.id}", "♻️ Renew karo"), ("no:0", "❌ Nahi")],
            )
            return
        if quote.status not in ("sent", "viewed"):
            await self.wa.send_text(msg.from_phone, "Yeh quote ab active nahi hai.")
            return
        now = _now()
        quote.status, quote.accepted_at = "accepted", now
        quote.viewed_at = quote.viewed_at or now
        self._create_milestones(db, c, quote)  # quotes confirmed before Phase 4 get their schedule now
        db.commit()

        amount, _, paid = amount_due(db, quote, c)
        link = valid_vpa(c.upi_vpa) and bool(quote.grand_total) and not paid
        reply = f"✅ Dhanyavaad! {c.business_name} ko bata diya gaya hai."
        if link:
            label = "Advance" if amount != quote.grand_total else "Payment"
            reply += f"\n\n💳 {label} ₹{_rupees(amount)} UPI se: {self._pay_url(quote)}"
        await self.wa.send_text(msg.from_phone, reply)
        text = f"🎉 {who} ne quote {quote.number} (₹{_rupees(quote.grand_total)}) accept kar liya!"
        text += self._schedule_text(db, quote, first_link=link)
        await self._notify(c, quote, text, (tpl.QUOTE_ACCEPTED, tpl.quote_accepted_components(
            who, quote.number or "-", _rupees(quote.grand_total))))

    async def _on_customer_message(self, db: Session, msg: Inbound) -> bool:
        """Free text/media from a customer we've sent a quote to: relay to the contractor."""
        since = _now() - timedelta(days=CUSTOMER_RELAY_DAYS)
        quote = db.scalar(
            select(Quote)
            .where(Quote.customer_phone == msg.from_phone, Quote.status.in_(SENT_STATES))
            .order_by(Quote.sent_at.desc())
            .limit(1)
        )
        if quote is None or quote.sent_at is None or _aware(quote.sent_at) < since:
            return False
        c = db.get(Contractor, quote.contractor_id)
        who = quote.customer_name or f"+{msg.from_phone}"
        media = None  # (storage key, bytes, mime) of a picture / PDF the customer sent
        if msg.kind in ("image", "document") and msg.media_id:
            try:
                media = await self._save_media(c, msg.media_id, msg.mime)
            except Exception:
                log.exception("customer media %s not downloaded", msg.wa_message_id)
        # Proof of payment (UPI screenshot, PDF receipt, bank SMS): shown to the contractor with mark buttons.
        # The customer's own words ("maine bhej diya") are not proof and are only relayed.
        proof = await self._read_customer_proof(db, c, quote, msg, media)
        if isinstance(proof, str):  # the same proof / payment again: tell the customer, don't ping the contractor
            await self.wa.send_text(msg.from_phone, proof)
            return True
        if proof is not None:
            await self.wa.send_text(msg.from_phone, f"👍 Payment ki jaankari {c.business_name} ko bhej di. Woh bank mein "
                                                    "check karke confirm karenge, phir aapko yahin bata denge.")
            await self._offer_customer_proof(db, c, proof)
            return True
        if msg.kind == "text" and is_payment_claim(msg.text or ""):  # words aren't proof: ask for it, don't relay
            await self.wa.send_text(msg.from_phone, PROOF_NEEDED.format(biz=c.business_name))
            return True
        text = f"💬 {who} (quote {quote.number}):\n{msg.text or ''}".rstrip() + f"\n\nJawab: https://wa.me/{msg.from_phone}"
        template = (tpl.CUSTOMER_MESSAGE, tpl.customer_message_components(who, quote.number or "-", msg.from_phone))
        if media and self._in_window(c):  # the picture / PDF itself, not just "they sent something"
            try:
                key, data, mime = media
                doc = Doc(data, f"{who}{EXT.get(mime, '.bin')}", mime)
                if mime.startswith("image/"):
                    await self.wa.send_image(c.wa_phone, doc, caption=text)
                else:
                    await self.wa.send_document(c.wa_phone, doc, caption=text)
            except Exception:
                log.exception("customer media not forwarded to contractor %s", c.id)
        else:
            if msg.kind != "text" and media is None:
                text = text.replace("\n\nJawab:", f"\n[{msg.kind} bheja hai, seedha unse dekh lijiye]\n\nJawab:", 1)
            await self._notify(c, quote, text, template)
        await self.wa.send_text(msg.from_phone, f"👍 {c.business_name} tak pahuncha diya. Woh jaldi jawab denge.")
        return True

    # ---------- a customer sends proof of payment ----------
    @staticmethod
    def _in_window(c: Contractor) -> bool:
        return bool(c.last_inbound_at and _now() - _aware(c.last_inbound_at) < CSW)

    @staticmethod
    def _known_payment(db: Session, c: Contractor, *refs: str | None, exclude_proof: int | None = None) -> str | None:
        """'recorded' when a payment with this UTR / app transaction ID is recorded, else the status of an
        earlier customer proof carrying it ('open' / 'declined' / 'recorded'), else None."""
        refs = {r for r in refs if r}
        if not refs:
            return None
        if any(ledger.payment_with_ref(db, c, r) is not None for r in refs):
            return "recorded"
        q = select(CustomerProof).where(CustomerProof.contractor_id == c.id,
                                        CustomerProof.upi_ref.in_(refs) | CustomerProof.app_txn_id.in_(refs))
        if exclude_proof is not None:
            q = q.where(CustomerProof.id != exclude_proof)
        earlier = db.scalars(q).all()
        if any(p.status == "recorded" for p in earlier):
            return "recorded"
        return earlier[0].status if earlier else None

    @staticmethod
    def _known_proof_reply(c: Contractor, status: str) -> str:
        if status == "recorded":
            return "✅ Yeh payment pehle hi record ho chuka hai. Dhanyavaad! 🙏"
        return f"🧾 Yeh proof pehle hi mil chuka hai aur {c.business_name} ko bhej diya hai. Woh check karke confirm karenge."

    async def _read_customer_proof(self, db: Session, c: Contractor, quote: Quote, msg: Inbound,
                                   media: tuple[str, bytes, str] | None) -> CustomerProof | str | None:
        """A bank SMS the customer pasted (a debit: money they sent), or a picture / PDF that reads as a
        completed payment. None for anything else (it is relayed instead). A string (the reply for the
        customer) when it is a proof or payment we already have: the identical file again, or the same UTR /
        app transaction ID (a reader may return either number from the same screenshot)."""
        digest = hashlib.sha256(media[1]).hexdigest() if media is not None else None
        if digest is not None:
            same = db.scalar(select(CustomerProof).where(CustomerProof.contractor_id == c.id,
                                                         CustomerProof.content_hash == digest).limit(1))
            if same is not None:
                return self._known_proof_reply(c, same.status)
        if msg.kind == "text":
            sms = parse_upi_sms(msg.text or "")
            if sms is None or sms.is_payment_received:  # ordinary chat, or a credit SMS: not proof of paying us
                return None
            vpa = VPA_RE.search(sms.note or "")
            row = CustomerProof(source="sms", sms_text=(msg.text or "")[:1000], amount=amount_of(sms),
                                upi_ref=sms.upi_ref, app_txn_id=sms.app_txn_id, payee=vpa.group(1) if vpa else None)
        elif media is not None and (media[2].startswith("image/") or media[2] == "application/pdf"):
            key, data, mime = media
            try:
                sent = await self.llm.read_sent_payment([(data, mime)])
            except Exception:
                log.exception("customer payment proof not read (contractor %s)", c.id)
                return None
            if sent is None or not sent.is_successful_payment:
                return None
            row = CustomerProof(source="pdf" if mime == "application/pdf" else "screenshot", storage_key=key, mime=mime,
                                amount=amount_of(PaymentProof(is_payment_received=True, amount=sent.amount,
                                                              payer_name=None, upi_ref=None, app_txn_id=None,
                                                              note=None)),
                                upi_ref=sent.upi_ref, app_txn_id=sent.app_txn_id,
                                payee=sent.payee_upi_id or sent.payee_name, note=sent.note)
        else:
            return None
        row.contractor_id, row.quote_id, row.from_phone = c.id, quote.id, msg.from_phone
        row.upi_ref, row.app_txn_id = split_refs(row.upi_ref, row.app_txn_id)
        row.content_hash = digest
        if (known := self._known_payment(db, c, row.upi_ref, row.app_txn_id)) is not None:
            return self._known_proof_reply(c, known)
        row.payee = (row.payee or "")[:120] or None
        row.note = (row.note or "")[:200] or None
        db.add(row)
        db.commit()
        return row

    async def _offer_customer_proof(self, db: Session, c: Contractor, proof: CustomerProof) -> None:
        """Inside the contractor's 24 h window: the proof and the mark buttons. Outside it: the payment_proof
        template, whose "See proof" tap (pv:{id}) opens the window and shows them."""
        if self._in_window(c):
            await self._show_customer_proof(db, c, proof)
            return
        quote = db.get(Quote, proof.quote_id)
        what = f"{'invoice' if quote.kind == 'invoice' else 'quotation'} {quote.number}"
        try:
            await self.wa.send_template(c.wa_phone, tpl.PAYMENT_PROOF, settings.wa_template_lang,
                                        tpl.payment_proof_components(ledger.who(quote), _rupees(proof.amount)
                                                                     if proof.amount else "-", what, proof.id))
        except Exception:
            log.exception("payment_proof template not sent to contractor %s", c.id)

    def _customer_dues(self, db: Session, c: Contractor, phone: str) -> list[Due]:
        return [d for d in self._payments_due(db, c)
                if (q := db.get(Quote, d.quote_id)) is not None and q.customer_phone == phone]

    @staticmethod
    def _proof_button(proof: CustomerProof, d: Due, amount: Decimal) -> str:
        """cp:{proof_id}:{m|i}:{id}:{amount}: record `amount` toward this due from this proof."""
        return f"cp:{proof.id}:{'i' if d.kind == 'invoice' else 'm'}:{d.ref_id}:{min(amount, d.amount):.2f}"

    async def _show_customer_proof(self, db: Session, c: Contractor, proof: CustomerProof) -> None:
        quote = db.get(Quote, proof.quote_id)
        who = ledger.who(quote)
        try:  # the proof itself first, so the contractor sees what the customer sent
            if proof.storage_key:
                doc = Doc(await self.storage.get(proof.storage_key), f"payment-proof{EXT.get(proof.mime or '', '.jpg')}",
                          proof.mime or "image/jpeg")
                send = self.wa.send_image if (proof.mime or "").startswith("image/") else self.wa.send_document
                await send(c.wa_phone, doc, caption=f"🧾 {who} ka payment proof")
            elif proof.sms_text:
                await self.wa.send_text(c.wa_phone, f"🧾 {who} ka bank SMS:\n\n{proof.sms_text}")
        except Exception:
            log.exception("customer proof %s not shown", proof.id)
        if proof.status == "recorded":
            await self.wa.send_text(c.wa_phone, "✅ Yeh payment pehle hi record ho chuka hai.")
            return
        if proof.status == "declined":
            await self.wa.send_text(c.wa_phone, "Isko aapne ❌ kar diya tha. Paisa aaya ho to 'Patil ka 10000 aaya' likhiye.")
            return
        got = f"💰 {who} ne ₹{_rupees(proof.amount)} bheja hai" if proof.amount else f"💰 {who} ne payment bheja hai"
        if proof.upi_ref or proof.app_txn_id:
            got += f" (UPI ref {proof.upi_ref or proof.app_txn_id})"
        if self._known_payment(db, c, proof.upi_ref, proof.app_txn_id, exclude_proof=proof.id) == "recorded":
            proof.status = "recorded"
            db.commit()
            await self.wa.send_text(c.wa_phone, f"{got}.\n✅ Yeh payment pehle hi record ho chuka hai.")
            return
        warn = ""
        if proof.amount is not None:
            customer_quotes = select(Quote.id).where(Quote.contractor_id == c.id, Quote.customer_phone == proof.from_phone)
            recent = db.scalar(select(Payment.id).where(
                Payment.contractor_id == c.id, Payment.quote_id.in_(customer_quotes), Payment.amount == proof.amount,
                Payment.created_at >= _now() - timedelta(hours=24)).limit(1))
            if recent is not None:
                warn += (f"\n⚠️ {who} ka ₹{_rupees(proof.amount)} aaj pehle hi record hua hai. Dobara toh nahi? Bank "
                         "mein dono payment dikhein tabhi mark kijiye.")
        if proof.payee and "@" in proof.payee and c.upi_vpa and proof.payee.lower() != c.upi_vpa.lower():
            warn = f"\n⚠️ Isme payment *{proof.payee}* ko gaya dikh raha hai, aapke UPI ID {c.upi_vpa} ko nahi."
        dues = self._customer_dues(db, c, proof.from_phone)
        if not dues:
            await self.wa.send_text(c.wa_phone, f"{got}.{warn}\nLekin {who} ka koi baaki payment nahi hai, isliye "
                                                "kuch record nahi kiya.")
            return
        caution = ("⚠️ Yeh customer ka bheja hua proof hai: pehle bank mein check kijiye, phir tap kijiye. Tap karne "
                   "par customer ko confirm aur baaki amount bhej diya jayega.")
        no = (f"cpn:{proof.id}", "❌ Nahi")
        amount = proof.amount
        hits = ledger.match_payment(dues, amount, None, proof.note) or dues
        if len(hits) > 1:
            pool = hits[:2]
            lines = "\n".join(f"{i}. {d.text()}" for i, d in enumerate(pool, 1))
            await self.wa.send_buttons(
                c.wa_phone, f"{got}{warn}\n\nKis payment ka hai?\n{lines}\n\n{caution}",
                [(self._proof_button(proof, d, amount or d.amount), f"{i}. {d.number or d.who}"[:20])
                 for i, d in enumerate(pool, 1)] + [no],
            )
            return
        d = hits[0]
        if amount is None:
            ask, buttons = "Amount padh nahi paaya. Poora paid mark karun?", [
                (self._proof_button(proof, d, d.amount), f"✅ Poora ₹{_rupees(d.amount)}"[:20]), no]
        elif amount < d.amount - ledger.AMOUNT_SLACK:
            ask, buttons = f"₹{_rupees(amount)} mark karun? Baaki ₹{_rupees(d.amount - amount)} rahega.", [
                (self._proof_button(proof, d, amount), f"✅ ₹{_rupees(amount)} mark karo"[:20]),
                (self._proof_button(proof, d, d.amount), f"Poora ₹{_rupees(d.amount)}"[:20]), no]
        else:
            extra = (f" (Extra ₹{_rupees(amount - d.amount)} agle stage mein nahi judega.)"
                     if amount > d.amount + ledger.AMOUNT_SLACK else "")
            ask, buttons = f"Poora paid mark karun?{extra}", [(self._proof_button(proof, d, d.amount), "✅ Haan, paid"), no]
        await self.wa.send_buttons(c.wa_phone, f"{got}{warn}\n\n{d.text()}\n\n{ask}\n\n{caution}", buttons)

    async def _on_customer_proof_button(self, db: Session, c: Contractor, action: str, ref: str) -> None:
        """pv:{id} (template "See proof"), cp:{id}:{m|i}:{due id}:{amount} (mark), cpn:{id} (no)."""
        pid, _, rest = ref.partition(":")
        proof = db.get(CustomerProof, int(pid)) if pid.isdigit() else None
        if proof is None or proof.contractor_id != c.id:
            await self.wa.send_text(c.wa_phone, "Yeh payment ab active nahi hai.")
            return
        if action == "pv":
            await self._show_customer_proof(db, c, proof)
            return
        if proof.status != "open":
            await self.wa.send_text(c.wa_phone, "✅ Yeh payment pehle hi record ho chuka hai." if proof.status == "recorded"
                                    else "Isko aapne ❌ kar diya tha.")
            return
        if action == "cpn":
            proof.status = "declined"
            db.commit()
            await self.wa.send_text(c.wa_phone, "👍 Theek hai, kuch record nahi kiya. Customer ko kuch nahi bheja.")
            return
        kind, rid, amt = (rest.split(":") + ["", "", ""])[:3]
        try:
            amount = Decimal(amt)
        except InvalidOperation:
            amount = None
        if kind not in ("i", "m") or amount is None:
            await self.wa.send_text(c.wa_phone, "Yeh payment ab active nahi hai.")
            return
        # Check again at the tap: the same payment may have been recorded since the buttons were shown
        # (the contractor's own bank SMS, another picture of it), possibly under the other reference number.
        same_file = proof.content_hash and db.scalar(select(CustomerProof.id).where(
            CustomerProof.contractor_id == c.id, CustomerProof.id != proof.id, CustomerProof.status == "recorded",
            CustomerProof.content_hash == proof.content_hash).limit(1))
        if same_file or self._known_payment(db, c, proof.upi_ref, proof.app_txn_id, exclude_proof=proof.id) == "recorded":
            proof.status = "recorded"
            db.commit()
            await self.wa.send_text(c.wa_phone, "✅ Yeh payment pehle hi record ho chuka hai. Dobara record nahi kiya.")
            return
        quote = db.get(Quote, proof.quote_id)
        r = await self._record(db, c, "invoice" if kind == "i" else "milestone", rid, amount,
                               proof.upi_ref or proof.app_txn_id,
                               payer=ledger.who(quote), receipt_to_customer=True)
        if r is None:
            return
        proof.status = "recorded"
        db.commit()
        if not await self._tell_customer_paid(db, c, proof, r):
            await self.wa.send_text(c.wa_phone, "⚠️ Customer ko confirm message nahi ja paya. Receipt aur baaki amount "
                                                "khud bata dijiye.")

    async def _tell_customer_paid(self, db: Session, c: Contractor, proof: CustomerProof, r: ledger.Recorded) -> bool:
        """After the contractor's tap: confirm to the customer what was received and what is still due, with the
        receipt voucher if one was issued. Free text inside the customer's 24 h window, else payment_confirmed."""
        phone, token = proof.from_phone, r.parent.public_token
        still = (f"Baaki: ₹{_rupees(r.remaining)}. Baaki payment yahan kar sakte hain: "
                 f"{settings.public_base_url.rstrip('/')}/pay/{token}" if r.remaining > 0
                 else f"{r.label} ka poora payment mil gaya. Dhanyavaad! 🙏")
        text = f"✅ {c.business_name} ne aapka ₹{_rupees(r.amount)} ka payment confirm kar diya ({r.label}).\n{still}"
        last = db.scalar(select(func.max(InboundMessage.created_at)).where(InboundMessage.from_phone == phone))
        try:
            if last is not None and _now() - _aware(last) < CSW:
                if r.receipt is not None:
                    doc = Doc(await receipts.load_pdf(self.storage, db, r.receipt), receipts.pdf_filename(r.receipt))
                    await self.wa.send_document(phone, doc, caption=f"{text}\n🧾 Receipt {r.receipt.number}")
                else:
                    await self.wa.send_text(phone, text)
            else:
                await self.wa.send_template(phone, tpl.PAYMENT_CONFIRMED, settings.wa_template_lang,
                                            tpl.payment_confirmed_components(_rupees(r.amount), r.label, c.business_name,
                                                                             _rupees(r.remaining), token))
            return True
        except Exception:
            log.exception("payment confirmation not sent to customer %s", phone)
            return False

    # ---------- core steps ----------
    async def _reprice_and_readback(self, db: Session, c: Contractor, quote: Quote, extraction: Extraction) -> None:
        old_lines = quote.lines
        rows = list(c.rate_items)
        lines, questions = price_extraction(extraction, rows, settings.match_threshold)
        learned = aliases.learn(db, rows, old_lines, extraction.items, lines, settings.match_threshold)
        # Place of supply = site state (gst-rules rule 1). An unrecognised state is a question, never a guess.
        site_code = state_code(extraction.site_state)
        if extraction.site_state and site_code is None:
            questions.append(f"Site ka state '{extraction.site_state}' samajh nahi aaya. Kaunse state mein hai?")
        quote.extraction = extraction.model_dump()
        quote.lines = lines
        quote.questions = questions
        quote.customer_name = extraction.customer_name
        quote.customer_phone = normalize_in_phone(extraction.customer_phone) or quote.customer_phone
        quote.site_address = extraction.site_address
        quote.site_state_code = site_code
        quote.readbacks = (quote.readbacks or 0) + 1
        db.commit()

        body = self._readback_body(c, quote)
        if learned:
            body += "\n\n📒 Yaad rakh liya: " + ", ".join(f"'{w}' = {r.name}" for w, r in learned)
        await self._send_readback(c, quote, body)

    def _readback_body(self, c: Contractor, quote: Quote, head: str = "") -> str:
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, _scheme(c, quote))
        body = build_readback(quote.customer_name, quote.lines, quote.questions, totals, state_name(quote.site_state_code))
        if quote.kind == "estimate":
            head = head or "📝 *Estimate* (bina GST, sirf rate aur total)"
        return f"{head}\n{body}" if head else body

    async def _send_readback(self, c: Contractor, quote: Quote, body: str) -> None:
        """Open questions: plain text (nothing to confirm yet). Otherwise ✅ / ❌ buttons, plus the switch between
        a quotation with GST and a plain estimate (only where it changes something: GST-registered, or already
        an estimate)."""
        if quote.questions:
            await self.wa.send_text(c.wa_phone, body)
            return
        buttons = [(f"confirm:{quote.id}", "✅ Sahi hai"), (f"cancel:{quote.id}", "❌ Cancel")]
        if quote.kind == "estimate":
            buttons.append((f"gstq:{quote.id}", "🧾 GST ke saath"))
        elif quote.kind == "quote" and c.gst_scheme == "regular":
            buttons.append((f"est:{quote.id}", "📝 Estimate (no GST)"))
        await self.wa.send_buttons(c.wa_phone, body, buttons)

    async def _switch_kind(self, db: Session, c: Contractor, quote: Quote, kind: str) -> None:
        """An open draft becomes a plain estimate ("est") or a quotation with GST ("gstq")."""
        if quote.status != "awaiting_confirm" or quote.kind not in ("quote", "estimate"):
            await self.wa.send_text(c.wa_phone, "Yeh draft ab active nahi hai.")
            return
        quote.kind = kind
        db.commit()
        head = "" if kind == "estimate" else "🧾 *Quotation* (GST ke saath)"
        await self._send_readback(c, quote, self._readback_body(c, quote, head))

    async def _estimate_to_quote(self, db: Session, c: Contractor, est: Quote) -> None:
        """The customer agreed to an estimate: the same lines as a new quotation draft, with GST, which then goes
        through the usual confirm → send → Accept → pay flow. The estimate itself never had a pay link."""
        if est.kind != "estimate" or est.status not in ("confirmed", "converted"):
            await self.wa.send_text(c.wa_phone, "Yeh estimate ab active nahi hai.")
            return
        if est.status == "converted":
            await self.wa.send_text(c.wa_phone, f"Estimate {est.number} se quotation pehle hi ban chuka hai.")
            return
        if (draft := self._open_quote(db, c)) is not None:
            await self.wa.send_text(c.wa_phone, f"Pehle khula draft ({draft.customer_name or 'customer'}) ✅ confirm "
                                                "ya ❌ cancel kijiye, phir quotation banaunga.")
            return
        quote = Quote(contractor_id=c.id, kind="quote", status="awaiting_confirm",
                      transcript=f"[from estimate {est.number}]", extraction=est.extraction,
                      lines=[dict(ln) for ln in est.lines or []], questions=[], customer_name=est.customer_name,
                      customer_phone=est.customer_phone, customer_gstin=est.customer_gstin,
                      site_address=est.site_address, site_state_code=est.site_state_code, readbacks=1)
        est.status = "converted"
        db.add(quote)
        db.commit()
        head = f"🧾 *Quotation* estimate {est.number} se (GST ke saath)"
        await self._send_readback(c, quote, self._readback_body(c, quote, head))

    async def _on_make_quotation_text(self, db: Session, c: Contractor, text: str) -> bool:
        """"Patil ka quotation banao" with no draft open: the matching estimate, else a pick list."""
        ests = list(db.scalars(select(Quote).where(Quote.contractor_id == c.id, Quote.kind == "estimate",
                                                   Quote.status == "confirmed").order_by(Quote.id.desc()).limit(10)))
        if not ests:
            return False
        named = [q for q in ests if names_customer(text, q.customer_name)]
        pick = named or ests
        if len(pick) == 1:
            await self._estimate_to_quote(db, c, pick[0])
            return True
        await self.wa.send_buttons(c.wa_phone, "Kaunse estimate ka quotation banana hai?",
                                   [(f"toq:{q.id}", f"{(q.customer_name or q.number)[:16]} ₹{inr(q.grand_total or 0)}"[:20])
                                    for q in pick[:3]])
        return True

    # ---------- Phase 3: paper bill -> invoice ----------
    async def _new_bill(self, db: Session, c: Contractor) -> None:
        media = self._pending_media(db, c)
        if not media:
            await self.wa.send_text(c.wa_phone, "📄 Pehle bill ki photo ya PDF bhejiye, phir 'bill banao' likhiye.")
            return
        await self.wa.send_text(c.wa_phone, "⏳ Bill padh raha hoon...")
        files = [(await self.storage.get(m.storage_key), m.mime) for m in media]
        bill = await self.llm.read_bill(files, NOTE_BILL)
        if not bill.lines:
            await self.wa.send_text(c.wa_phone, "📄 Is photo mein bill ke items nahi mile. Saaf photo dobara bhejiye.")
            return
        if (open_quote := self._open_quote(db, c)) is not None:
            open_quote.status = "cancelled"
        quote = Quote(contractor_id=c.id, kind="invoice", status="awaiting_confirm", transcript="[paper bill]")
        db.add(quote)
        db.flush()
        for m in media:
            m.quote_id = quote.id
        await self._reprice_bill_and_readback(db, c, quote, bill)

    async def _reprice_bill_and_readback(self, db: Session, c: Contractor, quote: Quote, bill: PaperBill) -> None:
        lines, questions = price_bill(bill, list(c.rate_items), settings.match_threshold, c.gst_scheme)
        site_code = state_code(bill.site_state)
        if bill.site_state and site_code is None:
            questions.append(f"Site ka state '{bill.site_state}' samajh nahi aaya. Kaunse state mein hai?")
        gstin = clean_gstin(bill.customer_gstin)
        quote.extraction = bill.model_dump()
        quote.lines = lines
        quote.customer_name = bill.customer_name
        quote.customer_phone = normalize_in_phone(bill.customer_phone) or quote.customer_phone
        quote.customer_gstin = gstin if valid_gstin(gstin) else None
        quote.site_address = bill.site_address
        quote.site_state_code = site_code
        totals = compute_totals(lines, c.state_code, site_code, c.gst_scheme)
        questions += invoice_field_questions(quote.customer_name, gstin, quote.site_address, totals.grand_total,
                                             c.gst_scheme)
        quote.questions = questions
        quote.readbacks = (quote.readbacks or 0) + 1
        db.commit()

        notes = []
        title = "🧾 *Invoice draft*"
        if (ms := db.scalar(select(Milestone).where(Milestone.invoice_id == quote.id))) is not None:
            parent = db.get(Quote, ms.quote_id)
            title = f"🧾 *Invoice draft* ({ms.name} {pct_text(ms.percent)}%)"
            notes.append(f"Quote {parent.number} ka stage {ms.seq}: {ms.name}.")
        if c.gst_scheme == "regular" and bill.prices_include_gst:
            notes.append("Bill ke rate GST ke saath the; GST alag karke dikhaya hai.")
        if quote.customer_gstin:
            notes.append(f"Customer GSTIN: {quote.customer_gstin}")
        body = build_readback(quote.customer_name, lines, questions, totals, state_name(site_code),
                              title=title, notes=notes)
        await self._send_readback(c, quote, body)

    # ---------- Phase 3: rate card from old quotes ----------
    async def _new_rate_card(self, db: Session, c: Contractor) -> None:
        media = self._pending_media(db, c)
        if not media:
            await self.wa.send_text(c.wa_phone, "📒 Pehle purane quotes/bills ki photos bhejiye, phir 'rate card banao' "
                                                "likhiye.")
            return
        await self.wa.send_text(c.wa_phone, f"⏳ {len(media)} photo se rates padh raha hoon...")
        files = [(await self.storage.get(m.storage_key), m.mime) for m in media]
        bill = await self.llm.read_bill(files, NOTE_RATECARD)
        proposals, skipped = rate_card_proposals(bill, list(c.rate_items), settings.match_threshold)
        if not proposals:
            await self.wa.send_text(c.wa_phone, "📒 In photos se koi rate nahi mila. Har item ka rate aur unit "
                                                "(sqft, rft, nos...) dikhna chahiye.")
            return
        for old in db.scalars(select(RateCardDraft).where(RateCardDraft.contractor_id == c.id,
                                                          RateCardDraft.status == "awaiting_confirm")):
            old.status = "cancelled"
        # Rate-card rates are before GST. Composition/unregistered contractors charge no GST, so their
        # paper rates are taken as is; for regular ones we never assume (gst-rules rule 10).
        inclusive = bill.prices_include_gst if c.gst_scheme == "regular" else False
        draft = RateCardDraft(contractor_id=c.id, items=proposals, skipped=skipped, prices_include_gst=inclusive)
        db.add(draft)
        db.flush()
        for m in media:
            m.rate_card_draft_id = draft.id
        db.commit()

        body = rate_card_readback(proposals, skipped, ask_gst=inclusive is None)
        if inclusive is None:
            buttons = [(f"rc_save:{draft.id}", "✅ GST alag se"), (f"rc_incl:{draft.id}", "✅ GST included"),
                       (f"rc_cancel:{draft.id}", "❌ Cancel")]
        else:
            buttons = [(f"rc_save:{draft.id}", "✅ Save karo"), (f"rc_cancel:{draft.id}", "❌ Cancel")]
        await self.wa.send_buttons(c.wa_phone, body, buttons)

    async def _on_rate_card_button(self, db: Session, c: Contractor, action: str, ref: str) -> None:
        draft = db.get(RateCardDraft, int(ref)) if ref.isdigit() else None
        if draft is None or draft.contractor_id != c.id or draft.status != "awaiting_confirm":
            await self.wa.send_text(c.wa_phone, "Yeh rate card draft ab active nahi hai.")
            return
        if action == "rc_cancel":
            draft.status = "cancelled"
            db.commit()
            await self.wa.send_text(c.wa_phone, "❌ Rate card draft cancel kar diya.")
            return
        inclusive = draft.prices_include_gst if draft.prices_include_gst is not None else action == "rc_incl"
        rows = {r.id: r for r in c.rate_items}
        added = updated = 0
        for p in draft.items:
            rate, gst = proposal_values(p, inclusive)
            row = rows.get(p.get("existing_id"))
            if row is not None:
                row.rate = rate
                if p.get("gst_rate") is not None:
                    row.gst_rate = gst
                if p.get("hsn_sac"):
                    row.hsn_sac = p["hsn_sac"][:10]
                updated += 1
            else:
                c.rate_items.append(RateItem(contractor_id=c.id, name=p["name"][:200], uom=p["uom"], rate=rate,
                                             hsn_sac=(p.get("hsn_sac") or "")[:10], gst_rate=gst))
                added += 1
        draft.status = "applied"
        db.flush()
        aliases.request_fill(db, c.id)
        db.commit()
        await self.wa.send_text(c.wa_phone, f"✅ Rate card save ho gaya: {added} naye, {updated} update. "
                                            "Items ke Hinglish/Marathi naam (jaise almari, kapat, otta) bhi apne aap "
                                            "jod raha hoon.\nAb site ka voice note bhejiye, quote isi rate se banega.")

    async def _confirm(self, db: Session, c: Contractor, quote: Quote) -> None:
        if quote.questions:
            qs = "\n".join(f"• {q}" for q in quote.questions)
            await self.wa.send_text(c.wa_phone, f"Pehle in sawalon ka jawab dijiye:\n{qs}")
            return
        if not any(ln.get("amount") is not None for ln in quote.lines):
            await self.wa.send_text(c.wa_phone, f"{_noun(quote)} mein koi priced item nahi hai.")
            return

        fy = financial_year(_now())
        # Separate series for quotes and invoices (gst-rules rule 5); both fit Rule 46's 16 characters.
        # Estimates get their own series too (EST/26-27/0001, 14 characters): they never become bills.
        prefix = f"{ {'invoice': 'INV', 'estimate': 'EST'}.get(quote.kind, 'Q') }/{fy}/"
        seq = db.scalar(
            select(func.count()).select_from(Quote).where(Quote.contractor_id == c.id, Quote.number.like(f"{prefix}%"))
        )
        quote.number = f"{prefix}{seq + 1:04d}"
        quote.status = "confirmed"
        if quote.kind != "estimate":  # an estimate has no customer link (no Accept, no pay page)
            quote.public_token = quote.public_token or secrets.token_urlsafe(9)
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, _scheme(c, quote))
        quote.grand_total = totals.grand_total
        self._create_milestones(db, c, quote)
        doc = await self._store_pdf(c, quote, totals)
        db.commit()

        if quote.kind == "estimate":
            await self.wa.send_buttons(
                c.wa_phone,
                f"📝 Estimate {quote.number} taiyaar (₹{_rupees(quote.grand_total)}). Yeh PDF customer ko khud forward "
                "kijiye.\nCustomer maan jaaye toh *📋 Quotation banao* dabaiye: GST ke saath quotation banega, jo Accept "
                "aur UPI payment link ke saath customer ko jaayega.",
                [(f"toq:{quote.id}", "📋 Quotation banao")], document=doc)
            return

        phone = normalize_in_phone(quote.customer_phone)
        if phone:
            await self._offer_send(c, quote, phone, document=doc)
        else:
            await self.wa.send_document(
                c.wa_phone, doc,
                caption=f"✅ {_noun(quote)} {quote.number} taiyaar. Customer ko seedha bhejne ke liye unka WhatsApp number "
                        "bhejiye (ya contact share kijiye). Ya yeh PDF khud forward kar dijiye.",
            )

    async def _offer_send(self, c: Contractor, quote: Quote, phone: str, document: Doc | None = None) -> None:
        """The explicit ✅ gate: nothing goes to the customer until the contractor taps send."""
        head = f"✅ {_noun(quote)} {quote.number} taiyaar (₹{_rupees(quote.grand_total)}).\n" if document else ""
        who = quote.customer_name or "Customer"
        gets = "invoice PDF aur UPI payment link" if quote.kind == "invoice" else "Accept button aur UPI payment link"
        await self.wa.send_buttons(
            c.wa_phone,
            f"{head}{who} (+{phone}) ko WhatsApp par bhejun? Unhe {gets} milega.",
            [(f"send:{quote.id}", "📤 Customer ko bhejo"), (f"keep:{quote.id}", "Main khud bhejunga")],
            document=document,
        )

    async def _send_to_customer(self, db: Session, c: Contractor, quote: Quote) -> None:
        phone = normalize_in_phone(quote.customer_phone)
        if not phone:
            await self.wa.send_text(c.wa_phone, "Customer ka WhatsApp number bhejiye (ya contact share kijiye).")
            return
        try:
            doc = await self._load_pdf(c, quote)
            media_id = await self.wa.upload_media(doc)
            customer, total = quote.customer_name or "Sir/Madam", _rupees(quote.grand_total)
            if quote.kind == "invoice":
                template = tpl.INVOICE_SENT
                detail = "tax invoice" if c.gst_scheme == "regular" else "bill of supply"
                stage = db.scalar(select(Milestone).where(Milestone.invoice_id == quote.id))
                if stage is not None:  # "(Advance 40%, tax invoice)"
                    detail = f"{stage.name} {pct_text(stage.percent)}%, {detail}"
                components = tpl.invoice_sent_components(media_id, doc.filename, customer, c.business_name,
                                                         quote.number, total, detail, quote.public_token)
            else:
                template = tpl.QUOTE_SENT
                components = tpl.quote_sent_components(media_id, doc.filename, customer, c.business_name,
                                                       quote.number, total, quote.public_token)
            wamid = await self.wa.send_template(phone, template, settings.wa_template_lang, components)
        except Exception:
            log.exception("customer template failed for quote %s", quote.id)
            db.rollback()
            await self.wa.send_text(c.wa_phone, "⚠️ Customer ko bhej nahi paaya. Abhi PDF khud forward kar dijiye.")
            return
        db.add(OutboundMessage(wa_message_id=wamid or f"local-{uuid.uuid4().hex}", quote_id=quote.id,
                               to_phone=phone, template=template))
        now = _now()
        quote.customer_phone = phone
        quote.status, quote.sent_at = "sent", now
        ms = db.scalar(select(Milestone).where(Milestone.invoice_id == quote.id)) if quote.kind == "invoice" else None
        if ms is not None and ms.status == "paid":  # e.g. the advance was paid on the quote's pay page
            quote.status, quote.paid_at = "paid", ms.paid_at or now
        elif ms is not None:
            ms.status = "invoiced"
        if quote.status == "sent":
            # Follow-ups, in the same transaction as the send; each job re-checks the status when it runs.
            kind, days = ((PAYMENT_REMINDER_JOB, settings.payment_reminder_days) if quote.kind == "invoice"
                          else (QUOTE_NUDGE, settings.quote_nudge_days))
            for n, d in enumerate(days, 1):
                enqueue(db, kind, {"quote_id": quote.id, "n": n}, key=c.wa_phone,
                        run_at=business_hours(now + timedelta(days=d)))
            if quote.kind == "quote":
                lifecycle.start_validity(db, c, quote, now)
        db.commit()
        if quote.status == "paid":
            after = "Payment pehle hi mil chuka hai, invoice paid hai."
        elif quote.kind == "invoice":
            after = "Payment link bhi saath gaya hai; paisa aane tak reminder jayenge."
        else:
            after = "Accept hote hi bataunga."
        await self.wa.send_text(c.wa_phone, f"📤 {_noun(quote)} {quote.number} {quote.customer_name or 'customer'} "
                                            f"ko bhej diya. {after}")

    async def _notify(
        self, c: Contractor, quote: Quote, text: str, template: tuple[str, list[dict]] | None,
        buttons: list[tuple[str, str]] | None = None,
    ) -> None:
        """Message the contractor: free-form `text` (with reply `buttons`, if any) inside their 24 h window,
        else the fixed-wording `template` (name, components) from whatsapp.templates, or nothing when it is
        None (news not worth a paid template)."""
        try:
            if c.last_inbound_at and _now() - _aware(c.last_inbound_at) < CSW:
                if buttons:
                    await self.wa.send_buttons(c.wa_phone, text, buttons)
                else:
                    await self.wa.send_text(c.wa_phone, text)
            elif template:
                await self.wa.send_template(c.wa_phone, template[0], settings.wa_template_lang, template[1])
        except Exception:
            log.exception("could not notify contractor %s", c.id)

    # ---------- Phase 4: payment schedule, milestone invoices, paid ----------
    def _create_milestones(self, db: Session, c: Contractor, quote: Quote) -> None:
        """Freeze the quote's payment schedule (once). Amounts are each milestone invoice's grand total."""
        if quote.kind != "quote" or not quote.number or milestones_of(db, quote.id):
            return
        schedule = contractor_schedule(c.milestones, c.advance_percent)
        for seq, (m, lines) in enumerate(zip(schedule, split_schedule(quote.lines, schedule, quote.number)), 1):
            totals = compute_totals(lines, c.state_code, quote.site_state_code, c.gst_scheme)
            db.add(Milestone(quote_id=quote.id, seq=seq, name=m["name"], percent=Decimal(m["percent"]),
                             aliases=m["aliases"], lines=lines, amount=totals.grand_total))
        db.flush()

    def _schedule_text(self, db: Session, quote: Quote, first_link: bool) -> str:
        ms = milestones_of(db, quote.id)
        if not ms:
            return ""
        out = ["", "", "💰 *Payment schedule:*"]
        for m in ms:
            note = " (customer ko UPI link gaya hai)" if m.seq == 1 and first_link else ""
            out.append(f"{m.seq}. {m.name} {pct_text(m.percent)}% — ₹{_rupees(m.amount)}{note}")
        out.append("")
        if len(ms) == 1:
            out.append("Kaam pura hone par 'kaam ho gaya' bolo, main invoice bana dunga. Paisa aaye to 'paisa aa gaya' bolo.")
        else:
            nxt = ms[1].name.lower()
            out.append("Paisa aaye to 'paisa aa gaya' bolo. Agla stage pura ho to bataiye (jaise "
                       f"'{nxt} ka bill bhejo'), main invoice bana dunga.")
        return "\n".join(out)

    def _invoice_sent(self, db: Session, ms: Milestone) -> bool:
        return ledger.invoice_sent(db, ms)

    def _accepted_milestones(self, db: Session, c: Contractor) -> list[tuple[Milestone, Quote]]:
        return ledger.accepted_milestones(db, c)

    def _milestone_open(self, db: Session, ms: Milestone) -> bool:
        return ledger.milestone_open(db, ms)

    def _open_milestones(self, db: Session, c: Contractor) -> list[tuple[Milestone, Quote]]:
        return ledger.open_milestones(db, c)

    async def _on_milestone_text(self, db: Session, c: Contractor, text: str) -> bool:
        """'carcass ho gaya' / 'balance ka bill bhejo': start the matching milestone invoice.
        False when no milestone matches, so the message is handled as a new quote."""
        cands = self._accepted_milestones(db, c)
        if not cands:
            return False
        names = [q.customer_name for _, q in cands]
        scored = [(milestone_score(text, ms.name, ms.aliases or [], names), ms, q) for ms, q in cands]
        hits = [h for h in scored if h[0] >= MATCH_SCORE]
        if not hits:
            return False
        hits = [h for h in hits if names_customer(text, h[2].customer_name)] or hits
        open_hits = [h for h in hits if self._milestone_open(db, h[1])]
        if not open_hits:  # the stage they named is already billed
            _, ms, q = hits[0]
            inv = db.get(Quote, ms.invoice_id) if ms.invoice_id else None
            await self.wa.send_text(c.wa_phone, f"{q.customer_name or q.number} — {ms.name} ka invoice "
                                                f"{inv.number if inv else ''} pehle hi bhej diya gaya hai.")
            return True
        best = max(h[0] for h in open_hits)
        hits = [h for h in open_hits if h[0] == best]
        if len(hits) == 1:
            await self._start_milestone_invoice(db, c, str(hits[0][1].id))
            return True
        lines = [f"{i}. {q.customer_name or q.number} — {ms.name} {pct_text(ms.percent)}% — ₹{_rupees(ms.amount)}"
                 for i, (_, ms, q) in enumerate(hits[:3], 1)]
        more = "\n\nYahan nahi hai? Customer ke naam ke saath bataiye." if len(hits) > 3 else ""
        await self.wa.send_buttons(
            c.wa_phone, "🧾 Kiska invoice banaun?\n" + "\n".join(lines) + more,
            [(f"ms:{ms.id}", f"{i}. {(q.customer_name or q.number)}"[:20]) for i, (_, ms, q) in enumerate(hits[:3], 1)],
        )
        return True

    async def _start_milestone_invoice(self, db: Session, c: Contractor, ref: str) -> None:
        ms = db.get(Milestone, int(ref)) if ref.isdigit() else None
        quote = db.get(Quote, ms.quote_id) if ms else None
        if quote is None or quote.contractor_id != c.id or quote.status != "accepted":
            await self.wa.send_text(c.wa_phone, "Yeh stage ab active nahi hai.")
            return
        inv = db.get(Quote, ms.invoice_id) if ms.invoice_id else None
        if inv is not None and inv.status != "cancelled":
            if inv.status in INVOICE_SENT_STATES:
                await self.wa.send_text(c.wa_phone, f"Invoice {inv.number} ({ms.name}) pehle hi bhej diya gaya hai.")
                return
            if inv.status == "confirmed":
                phone = normalize_in_phone(inv.customer_phone)
                if phone:
                    await self._offer_send(c, inv, phone, document=await self._load_pdf(c, inv))
                else:
                    await self.wa.send_document(c.wa_phone, await self._load_pdf(c, inv),
                                                caption=f"Invoice {inv.number} taiyaar hai. Customer ka number bhejiye.")
                return
            inv.status = "cancelled"  # an old draft for this stage: start it again from the schedule
        if (open_quote := self._open_quote(db, c)) is not None:
            open_quote.status = "cancelled"
        inv = Quote(contractor_id=c.id, kind="invoice", status="awaiting_confirm",
                    transcript=f"[milestone {ms.seq}] {ms.name}", customer_phone=quote.customer_phone)
        db.add(inv)
        db.flush()
        ms.invoice_id = inv.id
        # Phrased as a paper bill so corrections ("address Baner hai") reuse the Phase 3 edit loop.
        bill = PaperBill(
            customer_name=quote.customer_name, customer_phone=quote.customer_phone,
            customer_gstin=quote.customer_gstin, site_address=quote.site_address,
            site_state=state_name(quote.site_state_code) or None, bill_date=None,
            lines=[BillLine(description=ln["description"], hsn_sac=ln["hsn_sac"] or None, quantity=1,
                            unit="lumpsum", rate=float(ln["amount"]), amount=float(ln["amount"]),
                            gst_rate=float(ln["gst_rate"]), unclear=False) for ln in ms.lines],
            written_items_total=None, prices_include_gst=False, ambiguities=[],
        )
        await self._reprice_bill_and_readback(db, c, inv, bill)

    def _payments_due(self, db: Session, c: Contractor) -> list[Due]:
        return ledger.payments_due(db, c)

    async def _on_paid_text(self, db: Session, c: Contractor, text: str) -> None:
        """'Patil ka paisa aa gaya' / 'Patil ka 10000 aaya': with an amount, it's matched like a forwarded
        SMS (part payments included); without one, pick from what's owed."""
        if (amount := spoken_amount(text)) is not None:
            proof = PaymentProof(is_payment_received=True, amount=str(amount), payer_name=None, upi_ref=None,
                                 app_txn_id=None, note=None)
            await self._on_payment_proof(db, c, proof, name_hint=text)
            return
        dues = self._payments_due(db, c)
        if not dues:
            await self.wa.send_text(c.wa_phone, "Koi baaki payment nahi mili. (Pehle quote accept ho ya invoice bheja jaye.)")
            return
        dues = [d for d in dues if names_customer(text, d.who)] or dues
        if len(dues) == 1:
            d = dues[0]
            await self.wa.send_buttons(
                c.wa_phone, f"💰 {d.text()}\n\nYeh payment aa gaya? Paid mark karun? (Iske reminder band ho jayenge.)\n"
                            "Thoda hi aaya? Amount ke saath likhiye, jaise 'Patil ka 10000 aaya'.",
                [(d.button_id, "✅ Haan, paid"), ("no:0", "❌ Nahi")],
            )
            return
        lines = [f"{i}. {d.text()}" for i, d in enumerate(dues[:3], 1)]
        more = "\n\nYahan nahi hai? Customer ke naam ke saath likhiye, jaise 'Patil ka paisa aa gaya'." if len(dues) > 3 else ""
        await self.wa.send_buttons(
            c.wa_phone, "💰 Kiska payment aaya?\n" + "\n".join(lines) + more,
            [(d.button_id, f"{i}. {d.who}"[:20]) for i, d in enumerate(dues[:3], 1)],
        )

    # ---------- "payment aaya": a forwarded bank SMS or UPI screenshot ----------
    async def _read_payment_screenshot(self, db: Session, c: Contractor, rows: list[PendingMedia]) -> None:
        """Read a UPI screenshot (vision), then suggest which due it pays. The image is used up either way,
        so it never ends up in a quote."""
        if not rows:
            await self.wa.send_text(c.wa_phone, "📷 Payment ka screenshot bhejiye (ya bank ka SMS forward kijiye).")
            return
        try:
            images = [(await self.storage.get(m.storage_key), m.mime) for m in rows]
            proof = await self.llm.read_payment(images)
        except Exception:
            log.exception("payment screenshot read failed for contractor %s", c.id)
            proof = None
        for m in rows:
            db.delete(m)
        db.commit()
        if proof is None:
            await self.wa.send_text(c.wa_phone, "⚠️ Screenshot padh nahi paaya. Bank ka SMS forward kijiye, "
                                                "ya 'Patil ka paisa aa gaya' likhiye.")
            return
        await self._on_payment_proof(db, c, proof)

    @staticmethod
    def _part_button(d: Due, amount: Decimal, upi_ref: str | None = None) -> str:
        """pp:{m|i}:{id}:{amount}[:{upi_ref}]: record `amount` toward this due (all of it or part), keeping
        the UPI reference so the same SMS can't be recorded twice."""
        ref = f":{upi_ref}" if upi_ref and upi_ref.isalnum() else ""
        return f"pp:{'i' if d.kind == 'invoice' else 'm'}:{d.ref_id}:{min(amount, d.amount):.2f}{ref}"

    async def _on_payment_proof(self, db: Session, c: Contractor, proof, name_hint: str | None = None) -> None:
        """Match a received payment to what customers owe and offer the confirm buttons: the whole due
        (paid:/msp:) or, when less came in, just that much (pp:). Nothing is recorded here."""
        if not proof.is_payment_received:
            await self.wa.send_text(c.wa_phone, "🤔 Isme payment *aaya* nahi, *bheja* gaya lagta hai (ya yeh payment "
                                                "ka message nahi hai). Customer se aaye payment ka SMS ya screenshot bhejiye.")
            return
        amount = amount_of(proof)
        got = f"💰 ₹{_rupees(amount)} aaya" if amount else "💰 Payment aaya"
        if proof.payer_name:
            got += f" — {proof.payer_name}"
        utr, app_id = split_refs(proof.upi_ref, proof.app_txn_id)
        if utr or app_id:
            got += f" (UPI ref {utr or app_id})"
        if self._known_payment(db, c, utr, app_id) == "recorded":
            await self.wa.send_text(c.wa_phone, f"{got}.\n✅ Yeh payment pehle hi record ho chuka hai.")
            return
        dues = self._payments_due(db, c)
        if not dues:
            await self.wa.send_text(c.wa_phone, f"{got}.\nLekin koi baaki payment nahi mila. (Pehle quote accept ho "
                                                "ya invoice bheja jaye.)")
            return
        ref = utr or app_id

        def full(d: Due) -> str:  # the whole due, carrying the amount and UPI ref when we have them
            return self._part_button(d, d.amount, ref) if amount is not None else d.button_id

        who_hint = proof.payer_name or name_hint
        hits = ledger.match_payment(dues, amount, who_hint, proof.note)
        if name_hint and len(hits) > 1:
            hits = [d for d in hits if names_customer(name_hint, d.who)] or hits
        if len(hits) == 1 and (amount is None or amount >= hits[0].amount - ledger.AMOUNT_SLACK):
            d = hits[0]
            await self.wa.send_buttons(
                c.wa_phone, f"{got}\n\n{d.text()}\n\nYahi payment hai? Paid mark karun? (Iske reminder band ho jayenge.)",
                [(full(d), "✅ Haan, paid"), ("no:0", "❌ Nahi")],
            )
            return
        pool = hits or [d for d in dues if who_hint and names_customer(who_hint, d.who)] or dues
        if amount is not None and len(pool) == 1:
            d = pool[0]
            if amount < d.amount:  # part payment
                await self.wa.send_buttons(
                    c.wa_phone, f"{got}\n\n{d.text()}\n\nThoda payment aaya? ₹{_rupees(amount)} mark karun? "
                                f"Baaki ₹{_rupees(d.amount - amount)} rahega.",
                    [(self._part_button(d, amount, ref), f"✅ ₹{_rupees(amount)} mark karo"[:20]),
                     (full(d), f"Poora ₹{_rupees(d.amount)}"[:20]), ("no:0", "❌ Nahi")],
                )
            else:  # more than is due: settle it; the extra isn't carried to the next stage
                await self.wa.send_buttons(
                    c.wa_phone, f"{got}\n\n{d.text()}\n\nIsme sirf ₹{_rupees(d.amount)} baaki tha. Poora paid mark karun? "
                                f"(Extra ₹{_rupees(amount - d.amount)} agle stage mein nahi judega.)",
                    [(full(d), "✅ Haan, paid"), ("no:0", "❌ Nahi")],
                )
            return
        if hits:
            intro = f"{got}\n\nIs amount ke {len(hits)} baaki payment hain. Kiska hai?"
        elif amount is not None:
            intro = f"{got}\n\nKisi baaki payment se amount match nahi hua. Kiska hai? (Jahan zyada baaki hai, wahan ₹{_rupees(amount)} part payment mark hoga.)"
        else:
            intro = f"{got}\n\nKiska payment hai?"
        lines = [f"{i}. {d.text()}" for i, d in enumerate(pool[:3], 1)]
        more = "\n\nYahan nahi hai? 'Patil ka paisa aa gaya' likhiye." if len(pool) > 3 else ""

        def button(d: Due) -> str:
            return self._part_button(d, amount, ref) if amount is not None else d.button_id

        await self.wa.send_buttons(
            c.wa_phone, intro + "\n" + "\n".join(lines) + more,
            [(button(d), f"{i}. {d.who}"[:20]) for i, d in enumerate(pool[:3], 1)],
        )

    async def _mark_invoice_paid(self, db: Session, c: Contractor, ref: str) -> None:
        await self._record(db, c, "invoice", ref)

    async def _mark_milestone_paid(self, db: Session, c: Contractor, ref: str) -> None:
        await self._record(db, c, "milestone", ref)

    async def _mark_part_paid(self, db: Session, c: Contractor, ref: str) -> None:
        kind, rid, amt, upi_ref = (ref.split(":") + ["", "", "", ""])[:4]
        try:
            amount = Decimal(amt)
        except InvalidOperation:
            amount = None
        if kind not in ("i", "m") or amount is None:
            await self.wa.send_text(c.wa_phone, "Yeh payment ab active nahi hai.")
            return
        if upi_ref and self._known_payment(db, c, upi_ref) == "recorded":  # e.g. recorded since from a customer's proof
            await self.wa.send_text(c.wa_phone, "✅ Yeh payment pehle hi record ho chuka hai. Dobara record nahi kiya.")
            return
        await self._record(db, c, "invoice" if kind == "i" else "milestone", rid, amount, upi_ref or None)

    async def _record(self, db: Session, c: Contractor, kind: str, ref: str, amount: Decimal | None = None,
                      upi_ref: str | None = None, payer: str | None = None,
                      receipt_to_customer: bool = False) -> ledger.Recorded | None:
        """Record a payment the contractor confirmed (the whole due, or `amount` of it), then tell them what's
        left and send the receipt voucher, if one was issued. Returns the result, or None when nothing was
        recorded (already recorded / paid, or no longer due); the contractor has been told either way."""
        try:
            r = ledger.record_payment(db, c, kind, int(ref) if ref.isdigit() else -1, amount, upi_ref=upi_ref,
                                      payer=payer)
        except ledger.DuplicatePayment:
            await self.wa.send_text(c.wa_phone, "✅ Yeh payment pehle hi record ho chuka hai.")
            return None
        except PaymentError as e:
            msg = str(e) if str(e).startswith("Only") else ("Yeh invoice ab active nahi hai." if kind == "invoice"
                                                            else "Yeh stage ab active nahi hai.")
            await self.wa.send_text(c.wa_phone, msg)
            return None
        name = r.invoice.number if kind == "invoice" and r.invoice else (r.milestone.name if r.milestone else "")
        if r.already:
            await self.wa.send_text(c.wa_phone, f"{'Invoice ' if kind == 'invoice' else ''}{name} pehle hi paid hai.")
            return None
        who = ledger.who(r.parent)
        if r.completed:
            text = f"✅ {who} — {r.label} ₹{_rupees(r.amount)} mila. Paid. Reminder band.{self._next_stage_hint(db, r.milestone)}"
        else:
            text = f"✅ {who} — {r.label}: ₹{_rupees(r.amount)} mila. Baaki ₹{_rupees(r.remaining)}."
        if receipt_to_customer:
            text += "\n📤 Customer ko confirm aur baaki amount bhej raha hoon."
        if r.receipt is None:
            await self.wa.send_text(c.wa_phone, text)
            return r
        forward = "customer ko bhi bhej di." if receipt_to_customer else "customer ko forward kar dijiye."
        try:
            doc = Doc(await receipts.load_pdf(self.storage, db, r.receipt), receipts.pdf_filename(r.receipt))
            await self.wa.send_document(c.wa_phone, doc, caption=f"{text}\n🧾 Receipt {r.receipt.number} — {forward}")
        except Exception:  # the payment is recorded; the receipt is also on the dashboard and the pay page
            log.exception("receipt %s not sent", r.receipt.id)
            await self.wa.send_text(c.wa_phone, f"{text}\n🧾 Receipt {r.receipt.number} bana hai (dashboard par).")
        return r

    def _next_stage_hint(self, db: Session, ms: Milestone | None) -> str:
        if ms is None:
            return ""
        quote = db.get(Quote, ms.quote_id)
        rest = [m for m in milestones_of(db, ms.quote_id) if m.status != "paid"]
        if not rest:
            return f"\n\n🎉 Quote {quote.number} ka poora payment aa gaya!"
        nxt = rest[0]
        if nxt.status == "invoiced":
            return f"\n\nAgla: {nxt.name} ₹{_rupees(nxt.amount)} (invoice bhej diya hai)."
        return f"\n\nAgla stage: {nxt.name} {pct_text(nxt.percent)}% ₹{_rupees(nxt.amount)}. Pura ho to bataiye."

    # ---------- quote lifecycle: rejected / expired / renewed ----------
    def _rejectable_quotes(self, db: Session, c: Contractor) -> list[Quote]:
        return list(db.scalars(
            select(Quote).where(Quote.contractor_id == c.id, Quote.kind == "quote",
                                Quote.status.in_(lifecycle.REJECTABLE))
            .order_by(Quote.sent_at.desc())
        ))

    async def _on_reject_text(self, db: Session, c: Contractor, text: str) -> bool:
        """'Patil ne mana kar diya' -> confirm which sent quote is lost. False (not handled) when there
        is no sent quote, so the message goes on to the normal flow."""
        quotes = self._rejectable_quotes(db, c)
        if not quotes:
            return False
        quotes = [q for q in quotes if names_customer(text, q.customer_name)] or quotes

        def label(q: Quote) -> str:
            return f"{q.customer_name or q.number} — quote {q.number} ₹{_rupees(q.grand_total)}"

        if len(quotes) == 1:
            q = quotes[0]
            await self.wa.send_buttons(
                c.wa_phone, f"❌ {label(q)}\n\nCustomer ne mana kar diya? Rejected mark karun? (Reminder band ho "
                            "jayenge. Customer ko kuch nahi bheja jayega.)",
                [(f"rej:{q.id}", "✅ Haan, rejected"), ("no:0", "❌ Nahi")],
            )
            return True
        lines = [f"{i}. {label(q)}" for i, q in enumerate(quotes[:3], 1)]
        more = "\n\nYahan nahi hai? Customer ke naam ke saath likhiye, jaise 'Patil ne mana kar diya'." if len(quotes) > 3 else ""
        await self.wa.send_buttons(
            c.wa_phone, "❌ Kis customer ne mana kiya?\n" + "\n".join(lines) + more,
            [(f"rej:{q.id}", f"{i}. {q.customer_name or q.number}"[:20]) for i, q in enumerate(quotes[:3], 1)],
        )
        return True

    async def _mark_rejected(self, db: Session, c: Contractor, ref: str) -> None:
        q = db.get(Quote, int(ref)) if ref.isdigit() else None
        if q is None or q.contractor_id != c.id:
            await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
            return
        try:
            changed = lifecycle.reject(q, by="contractor")
        except lifecycle.LifecycleError:
            await self.wa.send_text(c.wa_phone, f"Quote {q.number} ab reject nahi ho sakta (status: {q.status}).")
            return
        db.commit()
        if not changed:
            await self.wa.send_text(c.wa_phone, f"Quote {q.number} pehle hi rejected hai.")
            return
        await self.wa.send_text(c.wa_phone, f"❌ {q.customer_name or 'Customer'} — quote {q.number} rejected mark kiya. "
                                            "Reminder band. Customer phir maane to 'Renew' kar sakte ho (dashboard se bhi).")

    async def _renew(self, db: Session, c: Contractor, ref: str) -> None:
        q = db.get(Quote, int(ref)) if ref.isdigit() else None
        if q is None or q.contractor_id != c.id:
            await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
            return
        if q.status in lifecycle.OPEN:
            await self.wa.send_text(c.wa_phone, f"Quote {q.number} pehle se customer ke paas active hai.")
            return
        try:
            lifecycle.renew(db, c, q)
        except lifecycle.LifecycleError:
            await self.wa.send_text(c.wa_phone, f"Quote {q.number} renew nahi ho sakta (status: {q.status}).")
            return
        db.commit()
        await self.wa.send_text(c.wa_phone, f"♻️ Quote {q.number} phir se {settings.quote_valid_days} din ke liye valid. "
                                            f"{q.customer_name or 'Customer'} ab apne purane message se Accept kar sakte hain.")

    async def fill_aliases(self, contractor_id: int) -> None:
        """Job handler: Hinglish/Marathi aliases for the contractor's new rate-card rows (app/aliases.py). Sends
        nothing; raises on an LLM error so the queue retries."""
        with self.session_factory() as db:
            await aliases.fill(self.llm, db, contractor_id)

    async def expire_quote(self, quote_id: int) -> None:
        """Job handler: an unanswered quote reaches its expiry. The contractor is told inside their 24 h
        window only (no paid template for this)."""
        with self.session_factory() as db:
            q = db.get(Quote, quote_id)
            if q is None or not lifecycle.expire_if_due(q):
                return  # answered, renewed (a later expiry) or gone
            db.commit()
            c = db.get(Contractor, q.contractor_id)
            await self._notify(
                c, q, f"⌛ {q.customer_name or 'Customer'} ne quote {q.number} (₹{_rupees(q.grand_total)}) "
                      f"{settings.quote_valid_days} din mein accept nahi kiya, isliye woh expire ho gaya.\n"
                      "Baat chal rahi hai to Renew kijiye.",
                None, buttons=[(f"renew:{q.id}", "♻️ Renew karo"), ("no:0", "👍 Theek hai")],
            )

    async def customer_declined(self, token: str, reason: str | None) -> bool:
        """The customer tapped "Not interested" on the pay page. False if the token is unknown.
        Idempotent: a second submit changes nothing and sends nothing."""
        with self.session_factory() as db:
            q = db.scalar(select(Quote).where(Quote.public_token == token)) if token else None
            if q is None:
                return False
            try:
                changed = lifecycle.reject(q, by="customer", reason=reason)
            except lifecycle.LifecycleError:
                return True  # accepted meanwhile, or an invoice: nothing to do
            db.commit()
            if changed:
                c = db.get(Contractor, q.contractor_id)
                who = q.customer_name or (f"+{q.customer_phone}" if q.customer_phone else "Customer")
                why = f"\nWajah: {q.reject_reason}" if q.reject_reason else ""
                await self._notify(
                    c, q, f"🙁 {who} ne quote {q.number} (₹{_rupees(q.grand_total)}) ke liye mana kar diya.{why}\n"
                          "Reminder band kar diye. Unka mann badle to Renew kar sakte ho.",
                    (tpl.CUSTOMER_MESSAGE, tpl.customer_message_components(who, q.number or "-", q.customer_phone or "-")),
                    buttons=[(f"renew:{q.id}", "♻️ Renew karo"), ("no:0", "👍 Theek hai")],
                )
            return True

    async def _payment_status(self, db: Session, c: Contractor) -> None:
        dues = self._payments_due(db, c)
        upcoming = [f"• {q.customer_name or q.number} — {ms.name} ₹{_rupees(ms.amount)}"
                    for ms, q in ledger.upcoming_stages(db, c, dues)]
        if not dues and not upcoming:
            await self.wa.send_text(c.wa_phone, "✅ Koi baaki payment nahi hai.")
            return
        total = sum((d.amount for d in dues), Decimal("0"))
        out = [f"📒 *Baaki payment: ₹{_rupees(total)}*"] + [f"• {d.text()}" for d in dues]
        if upcoming:
            out += ["", "⏳ *Aage ke stage* (kaam hone par):"] + upcoming[:10]
        out += ["", "Paisa aaye to 'paisa aa gaya' bolo."]
        await self.wa.send_text(c.wa_phone, "\n".join(out))

    # ---------- Phase 4: scheduled reminders to customers (job handlers) ----------
    async def nudge_quote(self, quote_id: int, n: int) -> None:
        """n-th reminder about an unanswered quote. Raises on send failure so the job queue retries;
        the count check makes a retry after a successful send a no-op."""
        with self.session_factory() as db:
            q = db.get(Quote, quote_id)
            if q is None or q.kind != "quote" or q.status not in ("sent", "viewed") or not q.customer_phone:
                return
            if self._templates_sent(db, q.id, tpl.QUOTE_REMINDER) >= n:
                return
            if self._customer_wrote_since(db, q.customer_phone, q.sent_at):
                return  # they asked something: the contractor is talking to them, don't nag
            c = db.get(Contractor, q.contractor_id)
            comps = tpl.quote_reminder_components(q.customer_name or "Sir/Madam", q.number, c.business_name,
                                                  _rupees(q.grand_total), q.public_token)
            wamid = await self.wa.send_template(q.customer_phone, tpl.QUOTE_REMINDER, settings.wa_template_lang, comps)
            db.add(OutboundMessage(wa_message_id=wamid or f"local-{uuid.uuid4().hex}", quote_id=q.id,
                                   to_phone=q.customer_phone, template=tpl.QUOTE_REMINDER))
            db.commit()

    async def remind_payment(self, quote_id: int, n: int) -> None:
        """n-th reminder about an unpaid invoice (stops once it is marked paid)."""
        with self.session_factory() as db:
            inv = db.get(Quote, quote_id)
            if inv is None or inv.kind != "invoice" or inv.status not in ("sent", "viewed") or not inv.customer_phone:
                return
            if self._templates_sent(db, inv.id, tpl.PAYMENT_REMINDER) >= n:
                return
            c = db.get(Contractor, inv.contractor_id)
            left = ledger.invoice_remaining(db, inv)  # part payments come off
            if left <= 0:
                return
            comps = tpl.payment_reminder_components(inv.customer_name or "Sir/Madam", _rupees(left),
                                                    c.business_name, f"invoice {inv.number}", inv.public_token)
            wamid = await self.wa.send_template(inv.customer_phone, tpl.PAYMENT_REMINDER, settings.wa_template_lang, comps)
            db.add(OutboundMessage(wa_message_id=wamid or f"local-{uuid.uuid4().hex}", quote_id=inv.id,
                                   to_phone=inv.customer_phone, template=tpl.PAYMENT_REMINDER))
            db.commit()

    @staticmethod
    def _templates_sent(db: Session, quote_id: int, template: str) -> int:
        return db.scalar(select(func.count()).select_from(OutboundMessage)
                         .where(OutboundMessage.quote_id == quote_id, OutboundMessage.template == template))

    @staticmethod
    def _customer_wrote_since(db: Session, phone: str, since: datetime | None) -> bool:
        last = db.scalar(select(InboundMessage).where(InboundMessage.from_phone == phone)
                         .order_by(InboundMessage.id.desc()).limit(1))
        return last is not None and since is not None and _aware(last.created_at) > _aware(since)

    # ---------- helpers ----------
    @staticmethod
    def _pay_url(quote: Quote) -> str:
        return f"{settings.public_base_url.rstrip('/')}/pay/{quote.public_token}"

    def _open_quote(self, db: Session, c: Contractor) -> Quote | None:
        return db.scalar(
            select(Quote)
            .where(Quote.contractor_id == c.id, Quote.status == "awaiting_confirm")
            .order_by(Quote.id.desc())
            .limit(1)
        )

    def _pending_media(self, db: Session, c: Contractor) -> list[PendingMedia]:
        cutoff = _now() - timedelta(minutes=settings.pending_media_minutes)
        rows = db.scalars(
            select(PendingMedia)
            .where(PendingMedia.contractor_id == c.id, PendingMedia.quote_id.is_(None),
                   PendingMedia.rate_card_draft_id.is_(None))
            .order_by(PendingMedia.id)
        ).all()
        return [m for m in rows if _aware(m.created_at) >= cutoff][:MAX_PAGES]

    def _go_queued(self, db: Session, c: Contractor) -> bool:
        """Is a delayed "bill:go" / "ratecard:go" already waiting for this contractor?"""
        jobs = db.scalars(select(Job).where(Job.kind == WA_INBOUND, Job.key == c.wa_phone, Job.status == "queued"))
        return any(str((j.payload or {}).get("button_id", "")).endswith(":go") for j in jobs)

    async def _save_media(self, c: Contractor, media_id: str | None, mime: str | None) -> tuple[str, bytes, str]:
        """Download from WhatsApp (its URLs expire within minutes) and keep a durable copy.
        Returns (storage key, bytes, mime)."""
        if not media_id:
            raise ValueError("message has no media id")
        data, real_mime = await self.wa.download_media(media_id)
        mime = (mime or real_mime or "").split(";")[0].strip()
        key = f"media/{c.id}/{uuid.uuid4().hex}{EXT.get(mime, '.bin')}"
        await self.storage.put(key, data, mime or "application/octet-stream")
        return key, data, mime

    async def _transcribe_bytes(self, data: bytes, mime: str) -> str:
        """STT (and ffmpeg chunking) works on a file; use a throwaway local copy."""
        with tempfile.TemporaryDirectory(prefix="vq-audio-") as tmp:
            path = Path(tmp) / f"note{EXT.get(mime, '.bin')}"
            path.write_bytes(data)
            return await self.transcribe(path)

    async def _store_pdf(self, c: Contractor, quote: Quote, totals) -> Doc:
        extra = None
        if quote.kind == "invoice" and (db := Session.object_session(quote)) is not None:
            note = receipts.advance_note(db, quote)  # stage paid earlier: tie the invoice to its receipt voucher
            extra = [note] if note else None
        doc = Doc(render_quote_pdf(c, quote, totals, extra), pdf_filename(quote.number, quote.kind))
        quote.pdf_key = f"pdfs/{c.id}/{doc.filename}"
        await self.storage.put(quote.pdf_key, doc.data, doc.mime)
        return doc

    async def _load_pdf(self, c: Contractor, quote: Quote) -> Doc:
        if quote.pdf_key:
            try:
                return Doc(await self.storage.get(quote.pdf_key), pdf_filename(quote.number, quote.kind))
            except FileNotFoundError:
                log.warning("PDF %s missing from storage; re-rendering", quote.pdf_key)
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, _scheme(c, quote))
        return await self._store_pdf(c, quote, totals)


def _page_mime(mime: str | None) -> bool:
    """A document we can read as a bill page: a PDF or an image sent as a file."""
    m = (mime or "").split(";")[0].strip().lower()
    return m == "application/pdf" or m.startswith("image/")
