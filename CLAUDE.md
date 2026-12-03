# Voice-to-Quote

A WhatsApp-only quoting product for small Indian contractors (interiors, modular kitchen, fabrication, solar, electrical).
**Flow:** voice note (Hinglish/Marathi) + photos → line items → priced from the contractor's own rate card → read-back for the contractor to confirm → GST PDF → contractor taps send → customer gets a template with Accept + UPI pay link → (next) follow-ups and milestone invoices.
**Also:** photo/PDF of a paper bill → GST invoice; photos of old quotes → rate card (Phase 3).
**Full plan** (competitors, roadmap, unit economics): `C:\Users\acer\.claude\plans\pasted-content-id-3917-a-small-humming-valley.md`.

## Status
- Phase 1 (core quote loop), Phase 2 (customer sending), hardening, Phase 3, Phase 4 and the Phase 5 dashboard are done. 205 backend tests pass.
  - Phase 2 covers: send button → `quote_sent` template → Accept/Question → `/pay/{token}` UPI page, delivery statuses, the 24-hour-window fallback, IGST by site state, and the Noto/Devanagari PDF.
  - Hardening covers: DB job queue (`app/jobs.py`), Alembic migrations, S3/R2 storage, Sentry, per-call LLM usage logs, WhatsApp HTTP retries.
  - Phase 3 covers: photo or PDF of a paper bill → `read_bill` (vision) → `pipeline/bill.py` checks (qty×rate vs amount, line sum vs written total, unclear digits, GST % from paper/rate card/question, inclusive vs exclusive always asked) → invoice draft (`Quote.kind="invoice"`, `INV/{FY}/0001`) → same confirm/send loop with the `invoice_sent` template. Photos of old quotes → `RateCardDraft` → contractor taps save (GST-inclusive rates are split).
  - Phase 4 covers: `quote_reminder` nudges on day 2 and day 5 (skipped once the customer accepts or replies); a view ping to the contractor (inside the 24 h window only); payment schedules (`Contractor.milestones`, else `advance_percent` + balance, else one full payment) frozen into `Milestone` rows when a quote is confirmed; the customer's pay link asks for milestone 1; "carcass ho gaya" / "balance ka bill bhejo" → milestone invoice draft → same confirm/send loop; `payment_reminder` at +3 and +7 days; "paisa aa gaya" → pick → paid (invoice `paid`, milestone `paid`, reminders stop); "hisaab" lists what's owed. Payment is marked by the contractor (no Razorpay webhook yet).
  - Phase 5 covers: `dashboard/` (Next.js), logged in with a 6-digit WhatsApp code (`app/auth.py`: text inside the 24 h window, else the `login_otp` AUTHENTICATION template; hashed codes, rate limit, httpOnly session cookie). `/api` (`app/dashboard_api.py`), scoped to the logged-in contractor: quotes/invoices (list, detail, PDF), customers, payments (`app/ledger.py`, shared with WhatsApp "hisaab" / "paisa aa gaya"; mark received), rate card (save by id, CSV preview/export, per-row errors), settings (profile, GST, UPI, payment schedule). Pilot metrics (`app/metrics.py`: time from voice note to sent, corrections = `Quote.readbacks` - 1, accept rate, days to advance) on the home page and `GET /admin/metrics`. `scripts/seed_demo.py` fills a demo contractor.
  - The dashboard never sends anything to a customer.
- Pilot (10–20 contractors in Pune) not started: onboard them with `POST /admin/contractors`, watch `/admin/metrics`.
- Not yet verified against the live Claude, Sarvam or WhatsApp services, in Docker, on Postgres (the suite supports `TEST_DATABASE_URL`, see `tests/conftest.py`), or against a real S3/R2 bucket. **Templates have not been submitted to Meta yet** (`scripts/create_templates.py`), including `login_otp`.
- Langfuse deferred: the `llm_call` log lines cover cost per quote for now.
- Not built from the plan's 3c: quote `rejected` / `expired` states, a receipt voucher for advances, and Razorpay payment webhooks.
- Next: the Pune pilot, then Phase 6 (Razorpay webhooks, Tally export, multi-user).

## Commands (run from `backend/`)
- Tests: `.venv/Scripts/python -m pytest -q` (no network; fakes for WhatsApp, LLM and STT; `moto` for S3)
- Schema change: edit `models.py`, then `.venv/Scripts/alembic revision --autogenerate -m "..."` and review the file. `test_migrations_match_models` fails if you forget. Never use `create_all`.
- Separate worker process (optional): `.venv/Scripts/python -m app.worker` with `RUN_WORKER_IN_APP=false` on the web app
- Terminal simulator, no WhatsApp needed (needs `ANTHROPIC_API_KEY` in `.env`): `.venv/Scripts/python -m scripts.simulate`
- Server: `.venv/Scripts/uvicorn app.main:app --reload`
- Demo data for the dashboard: `.venv/Scripts/python -m scripts.seed_demo`. Log in as 99999 00001; with `ENVIRONMENT=dev` and no `WA_ACCESS_TOKEN`, the code is printed in the server log.
- Dashboard (from `dashboard/`): `npm run dev` (port 3000, proxies `/api` to `BACKEND_URL`, default :8000). Checks: `npm run lint`, `npx tsc --noEmit`, `npm run build`. Next 16: read `node_modules/next/dist/docs/` before changing Next code (see `dashboard/AGENTS.md`).
- Production-like: `docker compose up --build` (app + Postgres)
- Production (one VM, Oracle Always Free ARM in Mumbai/Hyderabad): `docker compose -f docker-compose.prod.yml up -d --build` from the repo root: Postgres + app + dashboard + Caddy (HTTPS for `DOMAIN` → API, `app.DOMAIN` → dashboard). Step-by-step in `DEPLOY.md`; nightly `deploy/backup.sh`.
- Windows machine. ffmpeg is **not** installed locally (the Docker image has it).

## Architecture (`backend/app/`)
| File | Role |
|---|---|
| `main.py` | FastAPI webhook: verify, `X-Hub-Signature-256` check, then the dedupe row and a job are written in **one transaction** (no work in the request). Also admin routes (`X-Admin-Token`), `/pay/{token}`, `/q/{token}.pdf` |
| `jobs.py`, `worker.py` | Durable DB job queue: at-least-once, retries with backoff then `dead`, `run_at` scheduling (for Phase 4 nudges), jobs with the same `key` (sender phone) run one at a time in order. Kinds: `wa_inbound`, `wa_status`, `quote_nudge`, `payment_reminder` (the last two are scheduled with `run_at` and re-check the quote's status when they run). Worker runs in-app by default |
| `db.py`, `../migrations/` | Engine, naming convention, `migrate()` = `alembic upgrade head` (run at startup) |
| `storage.py` | `Storage` Protocol: `LocalStorage` (dev) / `S3Storage` (AWS or R2). Keys `media/{contractor}/…`, `pdfs/{contractor}/…`; DB stores keys, never paths |
| `observability.py` | Optional Sentry; scrubs request bodies and locals (customer data) before sending |
| `conversation.py` | State machine for contractor **and** customer. Photos/PDFs are pending media; `command()` spots whole-message "bill banao" / "rate card banao" (a caption triggers a `bill:go` job delayed 20 s so all pages arrive first). Buttons `bill:go` / `ratecard:go`, `rc_save:` / `rc_incl:` / `rc_cancel:{draft_id}`. `handle(Inbound)`, `handle_status(StatusUpdate)`. Quote status: `awaiting_confirm → confirmed → sent → viewed → accepted`, or `cancelled`; invoices end at `paid`. Phase 4 phrases (`followups.is_status` / `is_paid` / `is_trigger`) are checked only when no draft is open. Buttons `ms:{milestone_id}` (start a milestone invoice), `paid:{invoice_id}`, `msp:{milestone_id}`, `no:0`. `nudge_quote` / `remind_payment` are the job handlers; they raise on a send failure so the queue retries, and a count of `OutboundMessage` rows makes a retry after a successful send a no-op. Contractor button ids: `confirm:` / `cancel:` / `send:` / `keep:{quote_id}`. Customer template payloads: `accept:` / `ask:{public_token}`; only the number the quote was sent to may act. A bare phone or shared contact sets the customer number. `_notify` switches to a fixed-wording contractor template (`quote_accepted` / `customer_message` / `send_failed`, no free-form variable) outside the contractor's 24 h window; the view ping is skipped there |
| `pipeline/schemas.py` | Pydantic models that double as Claude output formats (`Extraction`, `ExtractedItem`, `ReplyDecision`, `PaperBill`, `BillLine`, `BillReplyDecision`) |
| `pipeline/bill.py` | Paper bill → invoice lines + questions (arithmetic checks, GST %, inclusive split), GSTIN check, recipient-field questions |
| `ratecard.py` | CSV import, and `rate_card_proposals` (old quotes → rows merged with the existing card) |
| `pipeline/llm.py` | `ClaudeLLM` using `AsyncAnthropic().beta.messages.parse(output_format=...)` (the SDK helper maps this to `output_config.format`; correct as is). Logs one `llm_call` line per call (tokens, served-by model, latency, request id) |
| `pipeline/followups.py` | Phase 4 pure helpers: schedule parse/default, `split_schedule` (stage % per HSN/GST group, last takes remainder), `business_hours` (10:00–19:00 IST), contractor phrase regexes, rapidfuzz `milestone_score` |
| `pipeline/units.py` | Units and quantity maths |
| `pipeline/match.py` | rapidfuzz matching to the rate card |
| `pipeline/pricing.py` | Builds priced lines and questions |
| `pipeline/gst.py` | Totals, CGST/SGST/IGST, bill of supply, FY label |
| `pipeline/words.py` | Amount in words (lakh/crore) and `inr()` formatting |
| `pipeline/stt.py` | Sarvam speech-to-text with ffmpeg chunking |
| `readback.py`, `pdf/render.py` | WhatsApp read-back text; fpdf2 quotation PDF (vendored Noto fonts in `pdf/fonts/`, HarfBuzz shaping via `uharfbuzz`) |
| `whatsapp/client.py` | `Messenger` Protocol + `WhatsAppCloud` (text, buttons with optional PDF header, document, `upload_media`, `send_template` → wamid). Files are `Doc(bytes, filename)`. Retries 429/5xx/network per request |
| `whatsapp/templates.py` | `quote_sent`, `invoice_sent`, `quote_reminder`, `payment_reminder` (customer); `quote_accepted`, `customer_message`, `send_failed`, `login_otp` (contractor). `test_template_bodies_follow_meta_rules` checks Meta's body rules. Template definitions (submitted by `scripts/create_templates.py`) **and** their send-time components, kept in one file so the order of variables and buttons can't drift |
| `payments/upi.py` | VPA check, advance amount, `upi://pay` URI, QR SVG (segno). Served by `GET /pay/{token}`; the PDF is at `GET /q/{token}.pdf` |
| `auth.py`, `dashboard_api.py` | Dashboard login (WhatsApp code → `vq_session` cookie; `LoginCode` / `DashboardSession`, hashes only) and the `/api` router. `check_profile` validates contractor settings for both the dashboard and `/admin/contractors` |
| `ledger.py` | What customers owe (`payments_due`, `upcoming_stages`) and `mark_invoice_paid` / `mark_milestone_paid`. Used by both `conversation.py` and the dashboard |
| `metrics.py` | Pilot metrics per contractor and across the pilot (`/api/stats`, `/admin/metrics`) |
| `pipeline/states.py`, `pipeline/phone.py` | GST state codes from a state name (place of supply); Indian mobile → E.164 digits |

Dashboard (`../dashboard/`): Next.js 16 + Tailwind 4 + shadcn/ui (Base UI) + SWR. Client-side pages that use `src/lib/api.ts`. Components that read the URL must sit inside `<Suspense>` (Cache Components). See `dashboard/README.md`.

Dependencies are injected through Protocols. Tests use the fakes in `tests/test_flow.py`; keep new external services behind a Protocol the same way.

## Rules that must not break
- **The LLM never sets a price.** A rate comes from the rate card, or from `rate_override` when the contractor said the price out loud.
- **Unknown items, near-tie matches and missing sizes become questions.** A quote cannot be confirmed while questions are open.
- **All maths is deterministic Python with `Decimal`**: units, area, GST, rounding. The LLM only reports what was said. Amounts are stored as decimal strings in the `lines` JSON.
- **Nothing reaches an end customer without the contractor's explicit ✅.** Confirming a draft does not send it; only the `send:{id}` tap does.
- **First contact with a customer is always an approved template**, never free-form text.
- GST rates live on rate-card rows (config), never hard-coded. See the `gst-rules` skill; it is unreviewed until a CA signs off.
- Never commit `.env` or real customer data. Storage buckets stay private; Sentry never receives request bodies.
- **The dashboard never messages a customer.** Sending stays a WhatsApp ✅ tap. Every `/api` route except login is scoped to the session's contractor (another contractor's id returns 404).
- **`Conversation.handle` is at-most-once:** it must never raise into the job queue (a retry would re-run Claude and create duplicate drafts). Transient WhatsApp errors are retried per request in the client instead.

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
