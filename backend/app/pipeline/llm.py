"""Claude calls: extract line items from a note (+ photos), and interpret the contractor's reply."""

import base64
import json
import logging
from pathlib import Path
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
    async def extract(self, transcript: str, image_paths: list[Path], rate_card_names: list[str]) -> Extraction: ...

    async def interpret_reply(self, extraction: dict, lines_summary: str, questions: list[str], reply: str) -> ReplyDecision: ...


def _image_block(path: Path) -> dict:
    media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    data = base64.standard_b64encode(path.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


class ClaudeLLM:
    def __init__(self) -> None:
        self.client = anthropic.AsyncAnthropic()

    async def _parse(self, *, model: str, system: str, content: list[dict], fmt, effort: str):
        extra = {}
        if "haiku" not in model:
            # On a safety decline, the API re-runs the request on a fallback model in the same call.
            # (Haiku has no server-side fallback.)
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        response = await self.client.beta.messages.parse(
            model=model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_format=fmt,
            output_config={"effort": effort},
            **extra,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"Claude returned no structured output (stop_reason={response.stop_reason})")
        return response.parsed_output

    async def extract(self, transcript: str, image_paths: list[Path], rate_card_names: list[str]) -> Extraction:
        content: list[dict] = [_image_block(p) for p in image_paths]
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
