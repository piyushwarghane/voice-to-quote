"""Claude calls: extract line items from a note (+ photos), read a paper bill / old quotation (photos or PDF),
and interpret the contractor's reply to a draft."""

import base64
import json
import logging
import time
from typing import Protocol

import anthropic

from app.config import settings
from app.pipeline.schemas import (AliasSuggestions, BillReplyDecision, Extraction, PaperBill, PaymentProof, ReplyDecision,
                                  SentPayment)

log = logging.getLogger(__name__)

EXTRACT_SYSTEM = """You turn an Indian contractor's site note into structured quote line items.
Contractors do interiors, modular kitchens, fabrication, solar and electrical work. Notes are spoken
Hinglish, Marathi or English, transcribed by speech-to-text, so expect transcription noise.

Spoken number words: aadha=0.5, paav=0.25, sava X = X+0.25, saadhe X = X+0.5, paune X = X-0.25,
dedh=1.5, dhai/adhai=2.5, ek=1, do=2, teen=3, chaar=4, paanch=5, chhe=6, saat=7, aath=8, nau=9, das=10,
"by" or "into" between two numbers means a size (L x W). Marathi: ek, don, teen, chaar, paach, saha...

Rules:
- Report only what was said. Never invent sizes, quantities or prices.
- `rate_override` only when the contractor explicitly says a price for that item; otherwise null.
- Keep dimensions in the unit spoken; if no unit was said, leave dims.unit null.
- Photos are context (count items, read tape measurements). If a photo conflicts with what was said,
  keep the spoken value and add a question to `ambiguities`.
- If something is unclear (how many, which room, a conflicting photo), add a short Hinglish question
  to `ambiguities` instead of guessing. Ask each thing once, and only what the steps below won't ask:
  - Never ask about a missing size unit (ft or metre), a missing size, or an item missing from the rate
    card: the pricing step asks those itself.
  - Never ask about an item you matched to a rate-card name: choosing it means you are sure.
- When an item clearly is one of the contractor's rate-card items, use that exact name as `description`.
  When it could be two or more rate-card items (e.g. "kapat" = hinged or sliding wardrobe, "false ceiling" =
  plain or cove), write the spoken words as `description` instead of picking one, and add no question:
  the pricing step asks "which one?" with both prices.
- `site_state`: the Indian state the site is in, only if said or obvious from the place named; else null.
"""

REPLY_SYSTEM = """A contractor is reviewing a draft quote on WhatsApp and has replied. Decide what the reply means.
Replies are short Hinglish/Marathi/English, e.g. "haan sahi hai", "ok", "2nd item 1800 karo",
"window 4 nahi 3 hai", "cancel", "kitchen ka bhi naya quote banao".

- confirm: they agree the quote is correct.
- cancel: drop this quote.
- edit: they change something or answer an open question. Return the FULL updated extraction with
  only that change applied; keep everything else identical. A price they state goes in `rate_override`.
- new_quote: the message describes a different job, not a change to this one.
- other: anything else; put a short Hinglish reply in `reply_text`.
Never invent values that were not said.
"""


BILL_SYSTEM = """You read photos or PDFs of Indian contractors' paper bills and quotations (printed or
handwritten; English, Hindi or Marathi) and report exactly what is written, as structured data.
Contractors do interiors, modular kitchens, fabrication, solar and electrical work.

Rules:
- Report only what is written. Never compute, correct or fill in a quantity, rate, amount or total:
  if the paper's arithmetic looks wrong, still report the numbers as written (our code checks them).
- One entry in `lines` per item row. Skip tax rows (CGST/SGST/IGST), round-off and total rows: they are
  not items. A discount row is not an item either; mention it in `ambiguities`.
- Several pages or photos may be one bill; read them together. Do not repeat a row seen twice.
- `unclear`: true when any number on that row is hard to read. Do not guess a smudged digit.
- `prices_include_gst`: true only if the paper says rates include GST/tax ("incl. GST", "inclusive");
  false if GST is added separately or the paper says "+ GST"/"GST extra"; null if it does not say.
- `written_items_total`: the total of item amounts before tax as written; if the paper shows no tax,
  its total. Null if no total is written.
- `customer_*` fields are about the buyer (the party billed), never the contractor who issued it.
- Translate descriptions to short English item names; keep brand/material words.
- If something is unclear, add a short Hinglish question to `ambiguities` instead of guessing.
"""

BILL_REPLY_SYSTEM = """A contractor is reviewing a draft invoice on WhatsApp. It was read from a photo of
their paper bill. They have replied; decide what the reply means.
Replies are short Hinglish/Marathi/English, e.g. "haan sahi hai", "rate GST ke saath hain", "line 3 ka
amount 5400 hai", "18% GST", "customer ka naam Patil hai", "cancel".

- confirm: they agree the invoice is correct.
- cancel: drop this invoice.
- edit: they change something or answer an open question. Return the FULL updated bill with only that
  change applied; keep everything else identical. Specifically:
  - "rates include GST" -> prices_include_gst true; "GST alag/extra" -> false.
  - A GST % they state goes in that line's gst_rate (or every line's, if they say it for all).
  - A line whose numbers they confirm or correct gets unclear=false.
  - A mismatch (qty x rate vs amount): if they say the written amount is right, set that line's rate
    to null and keep quantity and amount; if they say the rate is right, set amount to null.
  - Total mismatch: if they say the lines are right, set written_items_total to null; otherwise
    change the line they name.
- new_quote: the message describes a different, new job (a voice quote), not a change to this bill.
- other: anything else; put a short Hinglish reply in `reply_text`.
Never invent values that were not said.
"""


PAYMENT_SYSTEM = """You read a screenshot that an Indian contractor forwarded to show a customer's payment:
a UPI app (PhonePe, Google Pay, Paytm, BHIM, a bank app) or a bank SMS. Report what it shows.

- is_payment_received: true only if money came IN to the phone owner (e.g. "Received from", "Credited",
  "Money received", "+ ₹"). "Paid to", "Sent to", "Debited", a failed or pending payment, or anything that
  is not a payment confirmation: false.
- Copy the amount, payer and note exactly as shown. Never guess a value that isn't visible; use null.
- upi_ref is the bank's UPI reference (UTR / UPI Ref No / RRN / "UPI transaction ID", usually 12 digits);
  app_txn_id is the app's own transaction ID when shown separately (PhonePe "T…", a Paytm order ID). Fill both
  when both are visible; never put one in the other's place.
"""

SENT_PAYMENT_SYSTEM = """A customer of an Indian contractor sent this to show that they paid the contractor:
usually a UPI app receipt (PhonePe, Google Pay, Paytm, BHIM, a bank app) or a photo of a bank SMS. Report what it shows.

- is_successful_payment: true only if it confirms a completed payment made by the phone owner ("Paid to",
  "Sent to", "Debited", "Payment successful", "Transaction successful"). A failed, pending or cancelled payment,
  or anything that is not a payment confirmation (a site photo, a drawing, a chat, a quotation): false.
- Copy the amount, the payee's name and UPI ID and the note exactly as shown. Never guess a value that isn't
  visible; use null.
- upi_ref is the bank's UPI reference (UTR / UPI Ref No / RRN / "UPI transaction ID", usually 12 digits);
  app_txn_id is the app's own transaction ID when shown separately (PhonePe "T…", a Paytm order ID). Fill both
  when both are visible; never put one in the other's place.
"""

ALIAS_SYSTEM = """You help match an Indian contractor's spoken site notes to their rate card. For each rate-card
item, list the other names that contractors, site workers and customers in India (mostly Maharashtra) actually
say for it, so a voice note saying "almari" or "kapat" can be matched to "Hinged wardrobe".

Rules:
- Hindi, Marathi and Hinglish words written in Roman letters the way people type or speech-to-text writes them
  (almari, kapat, otta, khidki, darwaza, jaali, devghar), plus the same word in Devanagari when common
  (अलमारी, कपाट). Common English trade names and short forms too (POP, carcass, platform).
- At most 6 per item. Only names that mean this item; leave the list empty if there are none.
- Never repeat the item's own name, never add sizes, prices, units, brands or materials alone, and never
  generic words (kaam, work, fitting, item, material, labour, set).
- Only names that mean THIS item, not another item in the list: in Maharashtra "platform" / "otta" is the
  kitchen countertop, not the base cabinet; a "light point" is an electrical point, not a light fixture.
- Skip one-word names that are just a part of other items' names in the list ("tiles" when there are floor
  and bathroom tile items, "paint", "point", "loft"), and never use one item's name for another.
- If a name fits two items equally (e.g. "almari" for sliding and hinged wardrobes), give it to both.
- Return every id you were given, unchanged.
"""


class LLM(Protocol):
    async def extract(self, transcript: str, images: list[tuple[bytes, str]], rate_card_names: list[str]) -> Extraction:
        """`images` are (bytes, mime) pairs."""
        ...

    async def interpret_reply(self, extraction: dict, lines_summary: str, questions: list[str], reply: str) -> ReplyDecision: ...

    async def read_bill(self, files: list[tuple[bytes, str]], note: str) -> PaperBill:
        """`files` are (bytes, mime) pairs: images or PDFs. `note` says what the pages are."""
        ...

    async def interpret_bill_reply(self, bill: dict, lines_summary: str, questions: list[str], reply: str) -> BillReplyDecision: ...

    async def read_payment(self, images: list[tuple[bytes, str]]) -> PaymentProof:
        """A UPI payment screenshot: (bytes, mime) pairs."""
        ...

    async def read_sent_payment(self, images: list[tuple[bytes, str]]) -> SentPayment:
        """A payment screenshot or PDF receipt sent by the customer (the payer): (bytes, mime) pairs."""
        ...

    async def suggest_aliases(self, items: list[dict]) -> AliasSuggestions:
        """`items`: [{"id", "name", "uom", "category"}]. Other names people say for each item."""
        ...


NL = "\n"
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _image_block(data: bytes, mime: str) -> dict:
    media_type = mime if mime in IMAGE_TYPES else "image/jpeg"
    return {"type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": base64.standard_b64encode(data).decode()}}


def _file_block(data: bytes, mime: str) -> dict:
    if mime == "application/pdf":
        return {"type": "document",
                "source": {"type": "base64", "media_type": "application/pdf",
                           "data": base64.standard_b64encode(data).decode()}}
    return _image_block(data, mime)


def _log_usage(response, requested_model: str, purpose: str, seconds: float) -> None:
    """One structured line per call: the raw material for cost-per-quote (unit economics) and for
    spotting fallbacks/refusals. Contains no message content."""
    u = response.usage
    log.info(
        "llm_call purpose=%s model=%s served_by=%s stop=%s in=%s out=%s cache_read=%s cache_write=%s secs=%.2f req=%s",
        purpose, requested_model, getattr(response, "model", "?"), response.stop_reason,
        getattr(u, "input_tokens", None), getattr(u, "output_tokens", None),
        getattr(u, "cache_read_input_tokens", None), getattr(u, "cache_creation_input_tokens", None),
        seconds, getattr(response, "_request_id", None),
    )


class ClaudeLLM:
    def __init__(self) -> None:
        self.client = anthropic.AsyncAnthropic()

    async def _parse(self, *, model: str, system: str, content: list[dict], fmt, effort: str):
        extra = {}
        if "haiku" not in model:
            # On a safety decline, the API re-runs the request on a fallback model in the same call.
            # (Haiku has no server-side fallback.)
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        started = time.monotonic()
        response = await self.client.beta.messages.parse(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_format=fmt,
            output_config={"effort": effort},
            **extra,
        )
        _log_usage(response, model, fmt.__name__, time.monotonic() - started)
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"Claude returned no structured output (stop_reason={response.stop_reason})")
        return response.parsed_output

    async def extract(self, transcript: str, images: list[tuple[bytes, str]], rate_card_names: list[str]) -> Extraction:
        content: list[dict] = [_image_block(data, mime) for data, mime in images]
        content.append(
            {
                "type": "text",
                "text": "Contractor's rate-card item names:\n"
                + "\n".join(f"- {n}" for n in rate_card_names)
                + f"\n\nSite note (transcript):\n{transcript}",
            }
        )
        return await self._parse(
            model=settings.anthropic_model, system=EXTRACT_SYSTEM, content=content, fmt=Extraction, effort="medium"
        )

    async def interpret_reply(self, extraction: dict, lines_summary: str, questions: list[str], reply: str) -> ReplyDecision:
        text = (
            f"Current extraction (JSON):\n{json.dumps(extraction, ensure_ascii=False)}\n\n"
            f"Draft quote as shown to the contractor:\n{lines_summary}\n\n"
            f"Open questions:\n" + ("\n".join(f"- {q}" for q in questions) or "(none)")
            + f"\n\nContractor's reply:\n{reply}"
        )
        return await self._parse(
            model=settings.anthropic_reply_model,
            system=REPLY_SYSTEM,
            content=[{"type": "text", "text": text}],
            fmt=ReplyDecision,
            effort="low",
        )

    async def read_bill(self, files: list[tuple[bytes, str]], note: str) -> PaperBill:
        content: list[dict] = [_file_block(data, mime) for data, mime in files]
        content.append({"type": "text", "text": note})
        return await self._parse(
            model=settings.anthropic_model, system=BILL_SYSTEM, content=content, fmt=PaperBill, effort="medium"
        )

    async def interpret_bill_reply(self, bill: dict, lines_summary: str, questions: list[str], reply: str) -> BillReplyDecision:
        text = (
            f"Current bill (JSON):{NL}{json.dumps(bill, ensure_ascii=False)}{NL}{NL}"
            f"Draft invoice as shown to the contractor:{NL}{lines_summary}{NL}{NL}"
            f"Open questions:{NL}" + (NL.join(f"- {q}" for q in questions) or "(none)")
            + f"{NL}{NL}Contractor's reply:{NL}{reply}"
        )
        return await self._parse(
            model=settings.anthropic_reply_model,
            system=BILL_REPLY_SYSTEM,
            content=[{"type": "text", "text": text}],
            fmt=BillReplyDecision,
            effort="low",
        )

    async def read_payment(self, images: list[tuple[bytes, str]]) -> PaymentProof:
        content: list[dict] = [_image_block(data, mime) for data, mime in images]
        content.append({"type": "text", "text": "The contractor says this shows a customer's payment."})
        return await self._parse(
            model=settings.anthropic_reply_model, system=PAYMENT_SYSTEM, content=content, fmt=PaymentProof,
            effort="low",
        )

    async def read_sent_payment(self, images: list[tuple[bytes, str]]) -> SentPayment:
        content: list[dict] = [_image_block(data, mime) for data, mime in images]
        content.append({"type": "text", "text": "The customer sent this to the contractor's WhatsApp."})
        return await self._parse(
            model=settings.anthropic_reply_model, system=SENT_PAYMENT_SYSTEM, content=content, fmt=SentPayment,
            effort="low",
        )

    async def suggest_aliases(self, items: list[dict]) -> AliasSuggestions:
        listing = NL.join(f"{i['id']}: {i['name']} (unit {i['uom']}{', ' + i['category'] if i.get('category') else ''})"
                          for i in items)
        return await self._parse(
            model=settings.anthropic_reply_model, system=ALIAS_SYSTEM,
            content=[{"type": "text", "text": f"Rate-card items (id: name):{NL}{listing}"}],
            fmt=AliasSuggestions, effort="low",
        )
