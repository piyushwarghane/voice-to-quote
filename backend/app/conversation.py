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
    template read receipt -> [quote: viewed]
    Accept tap -> [quote: accepted], contractor pinged, customer gets the pay link
    Question tap / free text -> relayed to the contractor

Nothing reaches a customer without the contractor's explicit tap on the send button.
"""

import logging
import re
import secrets
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.jobs import WA_INBOUND, enqueue
from app.models import Contractor, Job, OutboundMessage, PendingMedia, Quote, RateCardDraft, RateItem
from app.payments.upi import payable_amount, valid_vpa
from app.pdf.render import pdf_filename, render_quote_pdf
from app.pipeline.bill import clean_gstin, invoice_field_questions, price_bill, valid_gstin
from app.pipeline.gst import compute_totals, financial_year
from app.pipeline.llm import LLM
from app.pipeline.phone import looks_like_phone_only, normalize_in_phone
from app.pipeline.pricing import price_extraction
from app.pipeline.schemas import Extraction, PaperBill
from app.pipeline.states import state_code, state_name
from app.pipeline.words import inr
from app.ratecard import proposal_values, rate_card_proposals
from app.readback import build_readback, lines_summary, rate_card_readback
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
CUSTOMER_RELAY_DAYS = 30  # customer messages are relayed to the contractor this long after a quote was sent
STATUS_RANK = {"accepted": 0, "sent": 1, "delivered": 2, "read": 3}
CUSTOMER_ACTIONS = {tpl.ACCEPT, tpl.ASK}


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
    return inr(amount).removesuffix(".00")


def _noun(quote: Quote) -> str:
    return "Invoice" if quote.kind == "invoice" else "Quote"


def command(text: str | None) -> str | None:
    """'bill' / 'ratecard' when the whole message (or photo caption) asks for one, else None."""
    if not text:
        return None
    if BILL_RE.match(text):
        return "bill"
    if RATECARD_RE.match(text):
        return "ratecard"
    return None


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
                    if not await self._on_customer_message(db, msg):
                        await self.wa.send_text(
                            msg.from_phone, "Namaste! Yeh number abhi registered nahi hai. Signup ke liye humse sampark karein."
                        )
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
                if quote and quote.status == "sent":
                    quote.status = "confirmed"  # lets the contractor fix the number and tap send again
                db.commit()
                if quote:
                    c = db.get(Contractor, quote.contractor_id)
                    await self._notify(
                        c, quote,
                        f"⚠️ Quote {quote.number} customer (+{om.to_phone}) tak nahi pahuncha. "
                        "Sahi WhatsApp number bhejiye, ya PDF khud forward kar dijiye.",
                        f"could not be delivered to +{om.to_phone}; please check the number",
                    )
                return
            if STATUS_RANK.get(st.status, -1) <= STATUS_RANK.get(om.status, -1):
                return  # statuses can arrive out of order; only move forward
            om.status = st.status
            if st.status == "read" and quote and quote.status == "sent" and om.template in (tpl.QUOTE_SENT, tpl.INVOICE_SENT):
                quote.status, quote.viewed_at = "viewed", _now()
            db.commit()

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
                "📒 Purane quotes se rate card banana hai? *Rate card* dabaiye.",
                [("bill:go", "📄 Bill banao"), ("ratecard:go", "📒 Rate card banao")],
            )

    async def _on_text(self, db: Session, c: Contractor, text: str) -> None:
        if action := command(text):
            await (self._new_bill if action == "bill" else self._new_rate_card)(db, c)
            return
        open_quote = self._open_quote(db, c)
        if open_quote is None and (phone := looks_like_phone_only(text)):
            await self._on_phone(db, c, phone)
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
            select(Quote).where(Quote.contractor_id == c.id, Quote.status == "confirmed").order_by(Quote.id.desc()).limit(1)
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
        extraction = await self.llm.extract(text, images, [r.name for r in c.rate_items])
        quote = Quote(contractor_id=c.id, status="awaiting_confirm", transcript=text)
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
        if action in ("rc_save", "rc_incl", "rc_cancel"):
            await self._on_rate_card_button(db, c, action, qid)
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
            if quote.status == "confirmed":
                await self._send_to_customer(db, c, quote)
            elif quote.status in ("sent", "viewed", "accepted"):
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
                               f"{who} has a question (+{msg.from_phone})")
            return

        if quote.status == "accepted":
            await self.wa.send_text(msg.from_phone, "✅ Yeh quote pehle hi accept ho chuka hai.")
            return
        if quote.status not in ("sent", "viewed"):
            await self.wa.send_text(msg.from_phone, "Yeh quote ab active nahi hai.")
            return
        now = _now()
        quote.status, quote.accepted_at = "accepted", now
        quote.viewed_at = quote.viewed_at or now
        db.commit()

        reply = f"✅ Dhanyavaad! {c.business_name} ko bata diya gaya hai."
        if valid_vpa(c.upi_vpa) and quote.grand_total:
            amount = payable_amount(quote.grand_total, c.advance_percent)
            label = "Advance" if amount != quote.grand_total else "Payment"
            reply += f"\n\n💳 {label} ₹{_rupees(amount)} UPI se: {self._pay_url(quote)}"
        await self.wa.send_text(msg.from_phone, reply)
        await self._notify(c, quote, f"🎉 {who} ne quote {quote.number} (₹{_rupees(quote.grand_total)}) accept kar liya!",
                           f"{who} accepted the quotation")

    async def _on_customer_message(self, db: Session, msg: Inbound) -> bool:
        """Free text/media from a customer we've sent a quote to: relay to the contractor."""
        since = _now() - timedelta(days=CUSTOMER_RELAY_DAYS)
        quote = db.scalar(
            select(Quote)
            .where(Quote.customer_phone == msg.from_phone, Quote.status.in_(("sent", "viewed", "accepted")))
            .order_by(Quote.sent_at.desc())
            .limit(1)
        )
        if quote is None or quote.sent_at is None or _aware(quote.sent_at) < since:
            return False
        c = db.get(Contractor, quote.contractor_id)
        who = quote.customer_name or f"+{msg.from_phone}"
        body = msg.text if msg.kind == "text" and msg.text else f"[{msg.kind} bheja hai, seedha unse dekh lijiye]"
        await self._notify(c, quote, f"💬 {who} (quote {quote.number}):\n{body}\n\nJawab: https://wa.me/{msg.from_phone}",
                           f"{who} sent a message: {body}")
        await self.wa.send_text(msg.from_phone, f"👍 {c.business_name} tak pahuncha diya. Woh jaldi jawab denge.")
        return True

    # ---------- core steps ----------
    async def _reprice_and_readback(self, db: Session, c: Contractor, quote: Quote, extraction: Extraction) -> None:
        lines, questions = price_extraction(extraction, list(c.rate_items), settings.match_threshold)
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
        db.commit()

        totals = compute_totals(lines, c.state_code, quote.site_state_code, c.gst_scheme)
        body = build_readback(quote.customer_name, lines, questions, totals, state_name(quote.site_state_code))
        await self._send_readback(c, quote, body)

    async def _send_readback(self, c: Contractor, quote: Quote, body: str) -> None:
        """Open questions: plain text (nothing to confirm yet). Otherwise ✅ / ❌ buttons."""
        if quote.questions:
            await self.wa.send_text(c.wa_phone, body)
        else:
            await self.wa.send_buttons(
                c.wa_phone, body, [(f"confirm:{quote.id}", "✅ Sahi hai"), (f"cancel:{quote.id}", "❌ Cancel")]
            )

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
        db.commit()

        notes = []
        if c.gst_scheme == "regular" and bill.prices_include_gst:
            notes.append("Bill ke rate GST ke saath the; GST alag karke dikhaya hai.")
        if quote.customer_gstin:
            notes.append(f"Customer GSTIN: {quote.customer_gstin}")
        body = build_readback(quote.customer_name, lines, questions, totals, state_name(site_code),
                              title="🧾 *Invoice draft*", notes=notes)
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
        db.commit()
        await self.wa.send_text(c.wa_phone, f"✅ Rate card save ho gaya: {added} naye, {updated} update. "
                                            "Ab site ka voice note bhejiye, quote isi rate se banega.")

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
        prefix = f"{'INV' if quote.kind == 'invoice' else 'Q'}/{fy}/"
        seq = db.scalar(
            select(func.count()).select_from(Quote).where(Quote.contractor_id == c.id, Quote.number.like(f"{prefix}%"))
        )
        quote.number = f"{prefix}{seq + 1:04d}"
        quote.status = "confirmed"
        quote.public_token = quote.public_token or secrets.token_urlsafe(9)
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, c.gst_scheme)
        quote.grand_total = totals.grand_total
        doc = await self._store_pdf(c, quote, totals)
        db.commit()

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
        quote.customer_phone = phone
        quote.status, quote.sent_at = "sent", _now()
        db.commit()
        after = "Payment link bhi saath gaya hai." if quote.kind == "invoice" else "Accept hote hi bataunga."
        await self.wa.send_text(c.wa_phone, f"📤 {_noun(quote)} {quote.number} {quote.customer_name or 'customer'} "
                                            f"ko bhej diya. {after}")

    async def _notify(self, c: Contractor, quote: Quote, text: str, short: str) -> None:
        """Message the contractor: free-form inside their 24 h window, else the quote_update template."""
        try:
            if c.last_inbound_at and _now() - _aware(c.last_inbound_at) < CSW:
                await self.wa.send_text(c.wa_phone, text)
            else:
                await self.wa.send_template(c.wa_phone, tpl.QUOTE_UPDATE, settings.wa_template_lang,
                                            tpl.quote_update_components(quote.number or "-", short))
        except Exception:
            log.exception("could not notify contractor %s", c.id)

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
        doc = Doc(render_quote_pdf(c, quote, totals), pdf_filename(quote.number, quote.kind))
        quote.pdf_key = f"pdfs/{c.id}/{doc.filename}"
        await self.storage.put(quote.pdf_key, doc.data, doc.mime)
        return doc

    async def _load_pdf(self, c: Contractor, quote: Quote) -> Doc:
        if quote.pdf_key:
            try:
                return Doc(await self.storage.get(quote.pdf_key), pdf_filename(quote.number, quote.kind))
            except FileNotFoundError:
                log.warning("PDF %s missing from storage; re-rendering", quote.pdf_key)
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, c.gst_scheme)
        return await self._store_pdf(c, quote, totals)


def _page_mime(mime: str | None) -> bool:
    """A document we can read as a bill page: a PDF or an image sent as a file."""
    m = (mime or "").split(";")[0].strip().lower()
    return m == "application/pdf" or m.startswith("image/")
