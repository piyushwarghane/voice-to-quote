"""Conversation state machine for one contractor on WhatsApp.

    photo(s)  -> stored as pending media
    voice/text (no open draft) -> extract -> price -> read-back   [quote: awaiting_confirm]
    reply (open draft) -> confirm | edit (re-price, read-back again) | cancel | new quote
    confirm (and no open questions) -> number + PDF -> sent to the contractor   [quote: confirmed]
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import Contractor, PendingMedia, Quote
from app.pdf.render import render_quote_pdf
from app.pipeline.gst import compute_totals, financial_year
from app.pipeline.llm import LLM
from app.pipeline.pricing import price_extraction
from app.pipeline.schemas import Extraction
from app.readback import build_readback, lines_summary
from app.whatsapp.client import Messenger

log = logging.getLogger(__name__)

NEW_QUOTE_RE = re.compile(r"^\s*(naya|new|nava|navin)\s+quote\b", re.I)
EXT = {"audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac",
       "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


@dataclass
class Inbound:
    wa_message_id: str
    from_phone: str
    kind: str  # text | audio | image | button | other
    text: str | None = None
    media_id: str | None = None
    mime: str | None = None
    button_id: str | None = None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Conversation:
    def __init__(
        self,
        messenger: Messenger,
        llm: LLM,
        transcribe: Callable[[Path], Awaitable[str]],
        session_factory=SessionLocal,
    ) -> None:
        self.wa = messenger
        self.llm = llm
        self.transcribe = transcribe
        self.session_factory = session_factory

    # ---------- entry point ----------
    async def handle(self, msg: Inbound) -> None:
        with self.session_factory() as db:
            contractor = db.scalar(select(Contractor).where(Contractor.wa_phone == msg.from_phone))
            if contractor is None:
                await self.wa.send_text(msg.from_phone, "Namaste! Yeh number abhi registered nahi hai. Signup ke liye humse sampark karein.")
                return
            try:
                await self._dispatch(db, contractor, msg)
            except Exception:
                log.exception("Failed handling message %s", msg.wa_message_id)
                db.rollback()
                await self.wa.send_text(contractor.wa_phone, "⚠️ Kuch gadbad ho gayi. Kripya dobara bhejiye.")

    async def _dispatch(self, db: Session, c: Contractor, msg: Inbound) -> None:
        if msg.kind == "image":
            await self._on_image(db, c, msg)
        elif msg.kind == "button":
            await self._on_button(db, c, msg.button_id or "")
        elif msg.kind == "audio":
            path = await self._save_media(msg.media_id, msg.mime)
            text = await self.transcribe(path)
            if not text:
                await self.wa.send_text(c.wa_phone, "🎙️ Voice note samajh nahi aaya. Thoda saaf bolkar dobara bhejiye.")
                return
            await self.wa.send_text(c.wa_phone, f"🎙️ Suna: _{text}_")
            await self._on_text(db, c, text)
        elif msg.kind == "text" and msg.text:
            await self._on_text(db, c, msg.text)
        else:
            await self.wa.send_text(c.wa_phone, "Voice note, text ya photo bhejiye.")

    # ---------- handlers ----------
    async def _on_image(self, db: Session, c: Contractor, msg: Inbound) -> None:
        path = await self._save_media(msg.media_id, msg.mime)
        already = self._pending_media(db, c)
        db.add(PendingMedia(contractor_id=c.id, path=str(path), mime=msg.mime or "image/jpeg"))
        db.commit()
        if not already:
            await self.wa.send_text(c.wa_phone, "📷 Photo mil gayi. Ab site ka voice note bhejiye.")

    async def _on_text(self, db: Session, c: Contractor, text: str) -> None:
        open_quote = self._open_quote(db, c)
        if open_quote and not NEW_QUOTE_RE.match(text):
            await self._on_reply(db, c, open_quote, text)
        else:
            if open_quote:
                open_quote.status = "cancelled"
                db.commit()
            await self._new_quote(db, c, text)

    async def _new_quote(self, db: Session, c: Contractor, text: str) -> None:
        await self.wa.send_text(c.wa_phone, "⏳ Quote bana raha hoon...")
        media = self._pending_media(db, c)
        extraction = await self.llm.extract(text, [Path(m.path) for m in media], [r.name for r in c.rate_items])
        quote = Quote(contractor_id=c.id, status="awaiting_confirm", transcript=text)
        db.add(quote)
        db.flush()
        for m in media:
            m.quote_id = quote.id
        await self._reprice_and_readback(db, c, quote, extraction)

    async def _on_reply(self, db: Session, c: Contractor, quote: Quote, text: str) -> None:
        decision = await self.llm.interpret_reply(quote.extraction, lines_summary(quote.lines), quote.questions, text)
        if decision.intent == "confirm":
            await self._confirm(db, c, quote)
        elif decision.intent == "cancel":
            quote.status = "cancelled"
            db.commit()
            await self.wa.send_text(c.wa_phone, "❌ Quote cancel kar diya.")
        elif decision.intent == "edit" and decision.updated is not None:
            quote.transcript = f"{quote.transcript}\n[correction] {text}"
            await self._reprice_and_readback(db, c, quote, decision.updated)
        elif decision.intent == "new_quote":
            quote.status = "cancelled"
            db.commit()
            await self._new_quote(db, c, text)
        else:
            await self.wa.send_text(
                c.wa_phone, decision.reply_text or "Samjha nahi. Quote sahi hai to 'haan' likhiye, ya badlaav batayein."
            )

    async def _on_button(self, db: Session, c: Contractor, button_id: str) -> None:
        action, _, qid = button_id.partition(":")
        quote = db.get(Quote, int(qid)) if qid.isdigit() else None
        if quote is None or quote.contractor_id != c.id or quote.status != "awaiting_confirm":
            await self.wa.send_text(c.wa_phone, "Yeh quote ab active nahi hai.")
            return
        if action == "confirm":
            await self._confirm(db, c, quote)
        elif action == "cancel":
            quote.status = "cancelled"
            db.commit()
            await self.wa.send_text(c.wa_phone, "❌ Quote cancel kar diya.")

    # ---------- core steps ----------
    async def _reprice_and_readback(self, db: Session, c: Contractor, quote: Quote, extraction: Extraction) -> None:
        lines, questions = price_extraction(extraction, list(c.rate_items), settings.match_threshold)
        quote.extraction = extraction.model_dump()
        quote.lines = lines
        quote.questions = questions
        quote.customer_name = extraction.customer_name
        quote.customer_phone = extraction.customer_phone
        quote.site_address = extraction.site_address
        db.commit()

        totals = compute_totals(lines, c.state_code, quote.site_state_code, c.gst_scheme)
        body = build_readback(quote.customer_name, lines, questions, totals)
        if questions:
            await self.wa.send_text(c.wa_phone, body)
        else:
            await self.wa.send_buttons(
                c.wa_phone, body, [(f"confirm:{quote.id}", "✅ Sahi hai"), (f"cancel:{quote.id}", "❌ Cancel")]
            )

    async def _confirm(self, db: Session, c: Contractor, quote: Quote) -> None:
        if quote.questions:
            qs = "\n".join(f"• {q}" for q in quote.questions)
            await self.wa.send_text(c.wa_phone, f"Pehle in sawalon ka jawab dijiye:\n{qs}")
            return
        if not any(ln.get("amount") is not None for ln in quote.lines):
            await self.wa.send_text(c.wa_phone, "Quote mein koi priced item nahi hai.")
            return

        now = datetime.now(timezone.utc)
        fy = financial_year(now)
        prefix = f"Q/{fy}/"
        seq = db.scalar(
            select(func.count()).select_from(Quote).where(Quote.contractor_id == c.id, Quote.number.like(f"{prefix}%"))
        )
        quote.number = f"{prefix}{seq + 1:04d}"
        quote.status = "confirmed"
        totals = compute_totals(quote.lines, c.state_code, quote.site_state_code, c.gst_scheme)
        path = render_quote_pdf(c, quote, totals, settings.pdf_dir / str(c.id))
        quote.pdf_path = str(path)
        db.commit()
        await self.wa.send_document(
            c.wa_phone, path, caption=f"✅ Quote {quote.number} taiyaar. Customer ko forward kar dijiye."
        )

    # ---------- helpers ----------
    def _open_quote(self, db: Session, c: Contractor) -> Quote | None:
        return db.scalar(
            select(Quote)
            .where(Quote.contractor_id == c.id, Quote.status == "awaiting_confirm")
            .order_by(Quote.id.desc())
            .limit(1)
        )

    def _pending_media(self, db: Session, c: Contractor) -> list[PendingMedia]:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.pending_media_minutes)
        rows = db.scalars(
            select(PendingMedia).where(PendingMedia.contractor_id == c.id, PendingMedia.quote_id.is_(None))
        ).all()
        return [m for m in rows if _aware(m.created_at) >= cutoff][:5]

    async def _save_media(self, media_id: str | None, mime: str | None) -> Path:
        if not media_id:
            raise ValueError("message has no media id")
        data, real_mime = await self.wa.download_media(media_id)
        mime = (mime or real_mime or "").split(";")[0]
        settings.media_dir.mkdir(parents=True, exist_ok=True)
        path = settings.media_dir / f"{uuid.uuid4().hex}{EXT.get(mime, '.bin')}"
        path.write_bytes(data)
        return path
