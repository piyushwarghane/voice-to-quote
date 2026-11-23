"""Claude calls: extract line items from a note (+ photos), and interpret the contractor's reply."""

import base64
import json
import logging
import time
from typing import Protocol

import anthropic

from app.config import settings
from app.pipeline.schemas import Extraction, ReplyDecision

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
- If something is unclear (which material, how many, which room), add a short Hinglish question
  to `ambiguities` instead of guessing.
- When an item clearly is one of the contractor's rate-card items, use that exact name as `description`.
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


class LLM(Protocol):
    async def extract(self, transcript: str, images: list[tuple[bytes, str]], rate_card_names: list[str]) -> Extraction:
        """`images` are (bytes, mime) pairs."""
        ...

    async def interpret_reply(self, extraction: dict, lines_summary: str, questions: list[str], reply: str) -> ReplyDecision: ...


IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


def _image_block(data: bytes, mime: str) -> dict:
    media_type = mime if mime in IMAGE_TYPES else "image/jpeg"
    return {"type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": base64.standard_b64encode(data).decode()}}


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
