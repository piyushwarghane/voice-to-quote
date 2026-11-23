# Voice-to-Quote

A WhatsApp-only quoting product for small Indian contractors (interiors, modular kitchen, fabrication, solar, electrical).
**Flow:** voice note (Hinglish/Marathi) + photos → line items → priced from the contractor's own rate card → read-back for the contractor to confirm → GST PDF → contractor taps send → customer gets a template with Accept + UPI pay link → (next) follow-ups and milestone invoices.
**Planned feature:** photo of a paper bill or quotation → GST invoice.
**Full plan** (competitors, roadmap, unit economics): `C:\Users\acer\.claude\plans\pasted-content-id-3917-a-small-humming-valley.md`.

## Status
- Phase 1 (core quote loop) and Phase 2 (customer sending) are done. 83 tests pass.
  - Phase 2 covers: send button → `quote_sent` template → Accept/Question → `/pay/{token}` UPI page, delivery statuses, the 24-hour-window fallback, IGST by site state, and the Noto/Devanagari PDF.
- Not yet verified against the live Claude, Sarvam or WhatsApp services, or in Docker. **Templates have not been submitted to Meta yet** (`scripts/create_templates.py`).
- Next: hardening: job queue, Alembic, R2/S3, Sentry/Langfuse.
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
| `conversation.py` | State machine for contractor **and** customer. `handle(Inbound)`, `handle_status(StatusUpdate)`. Quote status: `awaiting_confirm → confirmed → sent → viewed → accepted`, or `cancelled`. Contractor button ids: `confirm:` / `cancel:` / `send:` / `keep:{quote_id}`. Customer template payloads: `accept:` / `ask:{public_token}`; only the number the quote was sent to may act. A bare phone or shared contact sets the customer number. `_notify` switches to the `quote_update` template outside the contractor's 24 h window |
| `pipeline/schemas.py` | Pydantic models that double as Claude output formats (`Extraction`, `ExtractedItem`, `ReplyDecision`) |
| `pipeline/llm.py` | `ClaudeLLM` using `AsyncAnthropic().beta.messages.parse(output_format=...)` |
| `pipeline/units.py` | Units and quantity maths |
| `pipeline/match.py` | rapidfuzz matching to the rate card |
| `pipeline/pricing.py` | Builds priced lines and questions |
| `pipeline/gst.py` | Totals, CGST/SGST/IGST, bill of supply, FY label |
| `pipeline/words.py` | Amount in words (lakh/crore) and `inr()` formatting |
| `pipeline/stt.py` | Sarvam speech-to-text with ffmpeg chunking |
| `readback.py`, `pdf/render.py` | WhatsApp read-back text; fpdf2 quotation PDF (vendored Noto fonts in `pdf/fonts/`, HarfBuzz shaping via `uharfbuzz`) |
| `whatsapp/client.py` | `Messenger` Protocol + `WhatsAppCloud` (text, buttons with optional PDF header, document, `upload_media`, `send_template` → wamid) |
| `whatsapp/templates.py` | Template definitions (submitted by `scripts/create_templates.py`) **and** their send-time components, kept in one file so the order of variables and buttons can't drift |
| `payments/upi.py` | VPA check, advance amount, `upi://pay` URI, QR SVG (segno). Served by `GET /pay/{token}`; the PDF is at `GET /q/{token}.pdf` |
| `pipeline/states.py`, `pipeline/phone.py` | GST state codes from a state name (place of supply); Indian mobile → E.164 digits |

Dependencies are injected through Protocols. Tests use the fakes in `tests/test_flow.py`; keep new external services behind a Protocol the same way.

## Rules that must not break
- **The LLM never sets a price.** A rate comes from the rate card, or from `rate_override` when the contractor said the price out loud.
- **Unknown items, near-tie matches and missing sizes become questions.** A quote cannot be confirmed while questions are open.
- **All maths is deterministic Python with `Decimal`**: units, area, GST, rounding. The LLM only reports what was said. Amounts are stored as decimal strings in the `lines` JSON.
- **Nothing reaches an end customer without the contractor's explicit ✅.** Confirming a draft does not send it; only the `send:{id}` tap does.
- **First contact with a customer is always an approved template**, never free-form text.
- GST rates live on rate-card rows (config), never hard-coded. See the `gst-rules` skill; it is unreviewed until a CA signs off.
- Never commit `.env` or real customer data.

## Conventions
- **Claude models are set in `.env`.** Defaults: `claude-opus-5-5` for extraction (effort medium) and `claude-haiku-5-5` for replies (effort low).
  - Send the server-side refusal fallback (`betas=["server-side-fallback-2026-07-01"], fallbacks="default"`) only for non-Haiku models.
  - Don't use `thinking: disabled`, `budget_tokens`, assistant prefill or forced `tool_choice`. They return 400 on these models.
  - Load the `claude-api` skill before changing LLM code.
- **Conversation language:** user-facing WhatsApp text is short Hinglish with emoji markers (📋 ❓ ✅ ❌ ⏳).
- **Phone numbers:** E.164 digits without `+` (e.g. `919876543210`).
- **Quote numbers:** `Q/{FY}/{seq:04d}`, at most 16 characters (GST rule). FY and document dates use IST (`gst.IST`).
- **Customer links** use `Quote.public_token`, never the sequential id.
- Add a test with every behaviour change. Pure functions (units, GST, words) get table-style tests in `tests/test_pure.py`.
- Before touching WhatsApp, Sarvam or GST logic, load the matching project skill: `whatsapp-cloud-api`, `sarvam-stt`, `gst-rules`.
