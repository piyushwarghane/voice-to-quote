# Voice-to-Quote

A WhatsApp-only quoting product for small Indian contractors (interiors, modular kitchen, fabrication, solar, electrical).
**Flow:** voice note (Hinglish/Marathi) + photos → line items → priced from the contractor's own rate card → read-back for the contractor to confirm → GST PDF → (next) sent to the customer with a UPI link → follow-ups and milestone invoices.
**Planned feature:** photo of a paper bill or quotation → GST invoice.
**Full plan** (competitors, roadmap, unit economics): `C:\Users\acer\.claude\plans\pasted-content-id-3917-a-small-humming-valley.md`.

## Status
- Phase 1 (core quote loop) is done. 24 tests pass.
- Not yet verified against the live Claude, Sarvam or WhatsApp services, or in Docker.
- Next: Phase 2, sending to the customer via approved utility templates with an Accept button and a UPI deep link/QR. Also a Noto Devanagari font and ₹ glyph in the PDF, and IGST when the site is in another state.
- Then hardening: job queue, Alembic, R2/S3, Sentry/Langfuse.
- Then Phase 3 (paper bill → invoice, rate card from old quotes), Phase 4 (follow-ups and milestones), Phase 5 (Next.js dashboard, Pune pilot).

## Commands (run from `backend/`)
- Tests: `.venv/Scripts/python -m pytest -q` (no network; fakes for WhatsApp, LLM and STT)
- Terminal simulator, no WhatsApp needed (needs `ANTHROPIC_API_KEY` in `.env`): `.venv/Scripts/python -m scripts.simulate`
- Server: `.venv/Scripts/uvicorn app.main:app --reload`
- Production-like: `docker compose up --build` (app + Postgres)
- Windows machine. ffmpeg is **not** installed locally (the Docker image has it).

## Architecture (`backend/app/`)
| File | Role |
|---|---|
| `main.py` | FastAPI webhook: verify, `X-Hub-Signature-256` check, dedupe by `wa_message_id`, `BackgroundTasks`. Also admin routes (`X-Admin-Token`) for contractor upsert and rate-card CSV |
| `conversation.py` | State machine; `Conversation(messenger, llm, transcribe).handle(Inbound)`. Quote status: `awaiting_confirm → confirmed / cancelled`. Button ids `confirm:{id}` / `cancel:{id}`. "naya quote …" forces a new draft |
| `pipeline/schemas.py` | Pydantic models that double as Claude output formats (`Extraction`, `ExtractedItem`, `ReplyDecision`) |
| `pipeline/llm.py` | `ClaudeLLM` using `AsyncAnthropic().beta.messages.parse(output_format=...)` |
| `pipeline/units.py` | Units and quantity maths |
| `pipeline/match.py` | rapidfuzz matching to the rate card |
| `pipeline/pricing.py` | Builds priced lines and questions |
| `pipeline/gst.py` | Totals, CGST/SGST/IGST, bill of supply, FY label |
| `pipeline/words.py` | Amount in words (lakh/crore) and `inr()` formatting |
| `pipeline/stt.py` | Sarvam speech-to-text with ffmpeg chunking |
| `readback.py`, `pdf/render.py` | WhatsApp read-back text; fpdf2 quotation PDF |
| `whatsapp/client.py` | `Messenger` Protocol + `WhatsAppCloud` |

Dependencies are injected through Protocols. Tests use the fakes in `tests/test_flow.py`; keep new external services behind a Protocol the same way.

## Rules that must not break
- **The LLM never sets a price.** A rate comes from the rate card, or from `rate_override` when the contractor said the price out loud.
- **Unknown items, near-tie matches and missing sizes become questions.** A quote cannot be confirmed while questions are open.
- **All maths is deterministic Python with `Decimal`**: units, area, GST, rounding. The LLM only reports what was said. Amounts are stored as decimal strings in the `lines` JSON.
- **Nothing reaches an end customer without the contractor's explicit ✅.**
- GST rates live on rate-card rows (config), never hard-coded. See the `gst-rules` skill; it is unreviewed until a CA signs off.
- Never commit `.env` or real customer data.

## Conventions
- **Claude models are set in `.env`.** Defaults: `claude-opus-5-5` for extraction (effort medium) and `claude-haiku-5-5` for replies (effort low).
  - Send the server-side refusal fallback (`betas=["server-side-fallback-2026-07-01"], fallbacks="default"`) only for non-Haiku models.
  - Don't use `thinking: disabled`, `budget_tokens`, assistant prefill or forced `tool_choice`. They return 400 on these models.
  - Load the `claude-api` skill before changing LLM code.
- **Conversation language:** user-facing WhatsApp text is short Hinglish with emoji markers (📋 ❓ ✅ ❌ ⏳).
- **Phone numbers:** E.164 digits without `+` (e.g. `919876543210`).
- **Quote numbers:** `Q/{FY}/{seq:04d}`, at most 16 characters (GST rule).
- Add a test with every behaviour change. Pure functions (units, GST, words) get table-style tests in `tests/test_pure.py`.
- Before touching WhatsApp, Sarvam or GST logic, load the matching project skill: `whatsapp-cloud-api`, `sarvam-stt`, `gst-rules`.
