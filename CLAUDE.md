# Voice-to-Quote

A WhatsApp-only quoting product for small Indian contractors (interiors, modular kitchen, fabrication, solar, electrical).
**Flow:** voice note (Hinglish/Marathi) + photos → line items → priced from the contractor's own rate card → read-back for the contractor to confirm → GST PDF → contractor taps send → customer gets a template with Accept + UPI pay link → (next) follow-ups and milestone invoices.
**Also:** photo/PDF of a paper bill → GST invoice; photos of old quotes → rate card (Phase 3).
**Full plan** (competitors, roadmap, unit economics): `C:\Users\acer\.claude\plans\pasted-content-id-3917-a-small-humming-valley.md`.

## Status
- Phase 1 (core quote loop), Phase 2 (customer sending), hardening, Phase 3, Phase 4, the Phase 5 dashboard, the quote rejected/expired states, receipt vouchers, UPI payment matching, part payments, WhatsApp signup and rate-card aliases are done. 342 backend tests pass.
  - Phase 2 covers: send button → `quote_sent` template → Accept/Question → `/pay/{token}` UPI page, delivery statuses, the 24-hour-window fallback, IGST by site state, and the Noto/Devanagari PDF.
  - Hardening covers: DB job queue (`app/jobs.py`), Alembic migrations, S3/R2 storage, Sentry, per-call LLM usage logs, WhatsApp HTTP retries.
  - Phase 3 covers: photo or PDF of a paper bill → `read_bill` (vision) → `pipeline/bill.py` checks (qty×rate vs amount, line sum vs written total, unclear digits, GST % from paper/rate card/question, inclusive vs exclusive always asked) → invoice draft (`Quote.kind="invoice"`, `INV/{FY}/0001`) → same confirm/send loop with the `invoice_sent` template. Photos of old quotes → `RateCardDraft` → contractor taps save (GST-inclusive rates are split).
  - Phase 4 covers: `quote_reminder` nudges on day 2 and day 5 (skipped once the customer accepts or replies); a view ping to the contractor (inside the 24 h window only); payment schedules (`Contractor.milestones`, else `advance_percent` + balance, else one full payment) frozen into `Milestone` rows when a quote is confirmed; the customer's pay link asks for milestone 1; "carcass ho gaya" / "balance ka bill bhejo" → milestone invoice draft → same confirm/send loop; `payment_reminder` at +3 and +7 days; "paisa aa gaya" → pick → paid (invoice `paid`, milestone `paid`, reminders stop); "hisaab" lists what's owed. Payment is marked by the contractor (payments are UPI-only, see below).
  - Phase 5 covers: `dashboard/` (Next.js), logged in with a 6-digit WhatsApp code (`app/auth.py`: text inside the 24 h window, else the `login_otp` AUTHENTICATION template; hashed codes, rate limit, httpOnly session cookie). `/api` (`app/dashboard_api.py`), scoped to the logged-in contractor: quotes/invoices (list, detail, PDF), customers, payments (`app/ledger.py`, shared with WhatsApp "hisaab" / "paisa aa gaya"; mark received), rate card (save by id, CSV preview/export, per-row errors), settings (profile, GST, UPI, payment schedule). Pilot metrics (`app/metrics.py`: time from voice note to sent, corrections = `Quote.readbacks` - 1, accept rate, days to advance) on the home page and `GET /admin/metrics`. `scripts/seed_demo.py` fills a demo contractor.
  - The dashboard never sends anything to a customer.
  - Rejected / expired (2026-12-04, `app/lifecycle.py`, migration `0005`):
    - Sending a quote sets `expires_at` = sent + `QUOTE_VALID_DAYS` (15, also printed on the PDF) and schedules a `quote_expire` job. An unanswered sent/viewed quote becomes `expired` and the contractor is pinged with a Renew button (inside the 24 h window only). The pay page and an Accept tap also check the date, in case the job hasn't run yet.
    - `rejected`: the contractor says "Patil ne mana kar diya" (`followups.is_rejection`, checked before `is_trigger`, only when a sent quote exists) → pick → `rej:{id}`; or uses the dashboard's "Mark rejected". Or the customer taps "Not interested?" on `/pay/{token}` (`POST /pay/{token}/decline`, optional reason) and the contractor is told (CUSTOMER_MESSAGE template outside the window). The customer is never messaged when the contractor rejects.
    - A late Accept on an expired or rejected quote tells the customer and offers the contractor `renew:{id}`. Renew (WhatsApp or the dashboard `POST /api/quotes/{id}/renew`) reopens it as sent/viewed for 15 more days, so the old Accept button and pay link work again.
    - Reminders stop because nudges re-check the status. The ledger ignores these quotes, and metrics count them as sent (accept-rate denominator).
  - Receipt vouchers (2026-12-04, `app/receipts.py`, migration `0006`, gst-rules rule 8 / CGST Rule 50, **[CA]**):
    - Issued by `ledger.mark_milestone_paid` when a stage is paid before its invoice was sent (WhatsApp "advance aa gaya" → `msp:` tap, or the dashboard's mark received). Payments on a sent invoice (`paid:`) get none.
    - Own series `RV/{FY}/0001`, one per milestone (`ReceiptVoucher`). Lines and tax come from the milestone's frozen lines, so the later invoice charges the same tax. Regular scheme → RECEIPT VOUCHER with CGST/SGST or IGST; composition/unregistered → PAYMENT RECEIPT without tax.
    - The contractor gets the PDF on WhatsApp to forward (nothing goes to the customer automatically). The customer's pay page shows "Download receipt" (`/r/{public_token}.pdf`). On the dashboard it's under the quote's payment stages (`GET /api/receipts/{id}/pdf`). PDFs render on first use (`receipts.load_pdf`).
    - That stage's later invoice says the amount was received against the voucher (`receipts.advance_note` → `render_quote_pdf(extra_terms=...)`).
    - Not built: refund voucher (Rule 51) when a job is cancelled after an advance.
  - **Payments are UPI-only (owner's decision, 2026-12-04): no Razorpay or other gateway.** Customers pay the contractor's own UPI ID from `/pay/{token}`, so our server never sees the money arrive. Instead the contractor forwards proof and confirms with a tap:
    - A forwarded bank SMS is read by `payments/upi_sms.parse_upi_sms`: patterns only, no LLM, checked first in `_on_text` even with a draft open. It returns None for ordinary chat, and debit SMS are flagged.
    - A UPI screenshot is read by `llm.read_payment` (vision, reply model, low effort, `PaymentProof`). Send it captioned "paisa aa gaya", or tap the photo prompt's third button `pay:go` ("💰 Payment aaya"). The image is deleted from pending media so it never joins a quote.
    - `ledger.match_payment` ranks the dues: a quote/invoice number in the payment note wins, then the amount (±₹1), then the payer's name breaks ties. One hit → `paid:` / `msp:` confirm buttons. Several, or none → a list (the "none" text warns that the full amount will be marked).
    - Pay page above ₹1 lakh (`upi.UPI_LIMIT`, 2026-12-05): most UPI apps refuse one payment over ₹1,00,000, so the link and QR leave the amount out and the page asks the customer to pay in parts ("₹1,00,000 + ₹1,00,000 + ₹29,200"); each part is matched like any part payment. The QR SVG has a viewBox (`omitsize=True`) so the CSS size scales it instead of cropping it.
    - QR first (2026-12-05): PhonePe declined a link payment to a personal UPI ID ("declined for security reasons"; first live test), so the pay page leads with the QR: scan it from another phone, or **Download QR** (`GET /pay/{token}/qr.png`, same amount rule) and scan it from the gallery; then the UPI ID with a Copy button (the page's only JS, a one-line clipboard call); "Open UPI app" comes last with a warning. Signup's UPI question and dashboard Settings recommend a free business UPI ID (PhonePe Business, Google Pay for Business, Paytm for Business, BharatPe).
    - Nothing is marked paid without the tap; the tap reuses the existing handlers (reminders stop, receipt voucher). Typing "paisa aa gaya" still works.
  - Part payments (2026-12-04, migration `0007`):
    - Every payment is a `Payment` row (amount, `upi_ref`, payer, source) toward a stage (`milestone_id`) and/or a sent invoice (`invoice_id`). What's due is the amount minus payments (`ledger.milestone_remaining` / `invoice_remaining`). It becomes `paid` once covered to within ₹1 (`AMOUNT_SLACK`). Stages or invoices marked paid with no rows count as fully paid by their status.
    - `ledger.record_payment(kind, id, amount=None)` is the single entry point (`mark_*_paid` wrap it). It raises `DuplicatePayment` for a UPI ref already recorded, and rejects 0 or more than due.
    - One receipt voucher per payment toward a stage whose invoice wasn't sent. A part payment's lines are its GST-inclusive share (`receipts.share_lines`, **[CA]**), and the PDF rounds off to the amount received. The stage's invoice lists every voucher and the balance (`advance_note`).
    - Remaining amounts show in "hisaab" (`Due.text`: "₹2,347 baaki (₹10,000 mil chuka)"), on the pay page (label and UPI amount), in `payment_reminder` (asks only for the rest) and on the dashboard. The dashboard's mark received has an amount field (`POST /api/payments/{kind}/{id}/paid` `{amount}`).
    - WhatsApp: a proof or typed amount ("Patil ka 10000 aaya": `followups.AMOUNT_PAID_RE` + `spoken_amount`) that's less than due offers `pp:{m|i}:{id}:{amount}[:{upi_ref}]` ("✅ ₹10,000 mark karo") or the whole due. More than due offers to settle it; the extra isn't carried to the next stage. Proof-based buttons carry the UPI ref, so the same SMS can't be recorded twice.
- **WhatsApp signup (2026-12-04, `app/signup.py`, migration `0008`), open to anyone (owner's decision):** a number that is neither a contractor nor a recent customer gets "register karna hai?" (✅/❌), then 5 questions: business name → owner name → state → GST scheme (→ GSTIN, shape + state prefix checked) → UPI ID (or *skip*) → summary → ✅ creates the `Contractor`. The advance % is not asked (owner's decision): it is optional, set later in dashboard Settings; until then one full payment. Answers wait in a `Signup` row; "cancel" drops it; buttons `su:yes|no|gst:<scheme>|ok|edit`. The welcome asks for a rate list photo/PDF + *rate card banao* (lump-sum rows are skipped; aliases are not read from photos). `POST /admin/contractors` still works.
- **Rate-card aliases (2026-12-05, `app/aliases.py`, migration `0009`; owner's decision: added silently + learned):** spoken Hinglish/Marathi names (almari, kapat, otta, khidki, devghar) find the right row.
  - `RateItem.auto_aliases` (NULL = not generated yet) is kept apart from `aliases` (the contractor's own, never overwritten). A `rate_aliases` job (Haiku, low effort, `llm.suggest_aliases`) fills NULL rows; `aliases.request_fill` queues it from the WhatsApp rate-card save, the dashboard save (new or renamed rows reset to NULL), and the admin CSV import. `python -m scripts.backfill_aliases` queues older cards.
  - Deterministic filters (`aliases.clean`): no generic words, no other row's name, no other row's contractor alias, max 6.
  - Matching (`pipeline/match.py`): an exact name or contractor alias of exactly one row wins; auto aliases only add fuzzy candidates, so a word shared by two rows (almari, otta, platform) asks. A wrong suggestion can cause a question; it should not silently pick another row's price (residual case seen: a one-word query that is a subset of another row's multi-word suggestion). The read-back confirm is the backstop.
  - The extraction prompt sees "name — also called: …" (`aliases.card_label`).
  - Learning (`aliases.learn`): after a correction, an item that was *not found* (not an ambiguity, no spoken price) and is now matched teaches that row the original word as a contractor alias; the read-back says "📒 Yaad rakh liya: 'kapat' = …".
  - Read-back and questions (2026-12-05): several pieces read "2 nos, har ek 7 × 8 ft / 2 × 56 sqft = 112 sqft × ₹…" (the PDF: "[2 nos, 7 × 8 ft each]"); a size spoken in metres/mm for a per-sqft rate (or feet for per-sqm) shows the conversion "3 × 1.8 sqm = 5.4 sqm = 58.13 sqft". The extraction prompt no longer asks about units/sizes/missing items (pricing asks) or about items it matched; when an item could be two rows it keeps the spoken word and the matcher asks one "which one?" listing up to 4 close rows (exact words first).
  - Dashboard rate card shows suggestions as removable chips ("Also:"); the CSV preview omits them so a merge keeps them.
- **Redesign (2026-12-04, live):** Spotify-inspired look from the getdesign.md "spotify" DESIGN.md, adapted to our brand (no Spotify name/logo/art). Rules and tokens in `DESIGN.md`.
  - Dashboard: dark by default with a light / dark / system switch (`components/theme-toggle.tsx`; default set in `app/layout.tsx`), Figtree font, two-panel shell on desktop and bottom tabs on phones, new home page (IST greeting, shortcut tiles, stat cards, track-list quotes), every page restyled.
  - Public site: landing page (`site.py`, with a WhatsApp phone mock-up), privacy and `/pay/{token}` share `app/web_style.py`; they follow the device light/dark setting, no JS or web fonts. The `<h1>Mannchaha</h1>` and the who-it's-for / how-it-works wording stay for Meta's business checks.
  - Logo and favicon: voice waveform in a green disc. One geometry in `scripts/make_icons.py`, `dashboard/src/components/logo.tsx` and `web_style.LOGO_SVG`; the script writes the dashboard's `favicon.ico`, `icon.svg`, `apple-icon.png`, PWA icons in `public/` (used by `app/manifest.ts`) and the API's copies in `backend/app/static/`.
- **Production is deployed (2026-12-03/04)** on one Oracle Always Free VM, `150.230.238.149`, following `DEPLOY.md` (see "Current deployment" at the top of it). Done: steps 1–9. `https://mannchaha.com` (API, `/health`, `/privacy`) and `https://app.mannchaha.com` (dashboard) are live with Let's Encrypt certificates. Postgres, Docker and the live Claude + Sarvam calls are verified there.
  - SSH from this laptop: `ssh -i ~/.ssh/oracle_vm.key ubuntu@150.230.238.149`, repo at `~/voice-to-quote`. Logs: `docker compose -f docker-compose.prod.yml logs --since 1h app`. DB: `docker compose -f docker-compose.prod.yml exec db psql -U $POSTGRES_USER -d $POSTGRES_DB`.
  - The local `backend/.env` `ADMIN_TOKEN` matches production, so `/admin/*` can be called from here.
  - Contractor id 1 ("Enror", the owner's own number, unregistered, state 27, 40% advance, demo rate card of 11 items) was created with `POST /admin/contractors`.
  - First live test (2026-12-03): webhook → Sarvam transcript → Claude extraction/reply all worked; an open draft (quote 1, customer "Patil", `awaiting_confirm`) is left over. A bare "Hi" started that draft. Since then, small talk with no draft open ("Hi", "namaste ji", "ok thanks", only emoji: `followups.is_greeting`) gets `conversation.greeting_hint` (how to send a voice note / *bill banao* / *hisaab*) instead of going to Claude; with a draft open it is still a reply to that draft.
- **Meta unblocked (2026-12-04).** Business verification passed (Udyam certificate, enterprise "MANNCHAHA", sole proprietorship, `UDYAM-MH-34-0081025`). `health_status` is `AVAILABLE` for the business, WABA (`account_review_status` `APPROVED`), app and number; display name "Mannchaha" `APPROVED`. The only errors left are SIP calling (unused). Check with `GET /{WA_PHONE_NUMBER_ID}?fields=health_status,name_status` (Graph API, `WA_ACCESS_TOKEN`, a permanent System User token).
  - The number is still the Meta-provided +1 555-898-1806 (LIVE). An Indian number is wanted before the pilot ("Add phone number" should now be enabled).
  - Domain `mannchaha.com` is verified in Business Settings → Domains (meta tag on `/` via `META_DOMAIN_VERIFICATION`).
- **Templates: all 8 `APPROVED`** (the 7 UTILITY ones, and `login_otp` after verification via `.venv/Scripts/python -m scripts.create_templates --only login_otp`). Status: `.venv/Scripts/python -m scripts.create_templates --status`.
- Backups verified (2026-12-04): ubuntu crontab `0 21 * * *` UTC (02:30 IST) runs `deploy/backup.sh` (DB dump + files volume, 14 days). The VM's `backend/.env` says `DATA_DIR=./data` (laptop copy); `docker-compose.prod.yml` forces `DATA_DIR=/data` so uploads land on the backed-up `appdata` volume (`test_prod_compose_keeps_uploaded_files_on_the_backed_up_volume`).
- R2 storage not used (pilot runs `STORAGE_BACKEND=local`).
- Pilot (10–20 contractors in Pune) not started: onboard them with `POST /admin/contractors`, watch `/admin/metrics`.
- Not verified against a real S3/R2 bucket.
- Langfuse deferred: the `llm_call` log lines cover cost per quote for now.
- Not built from the plan's 3c: a refund voucher for cancelled jobs. Razorpay webhooks were dropped: payments stay UPI-only.
- **Refund voucher (GST Rule 51), designed 2026-12-04, not built; the owner deferred it.** Design:
  - A new "job cancelled" action for *accepted* quotes (today only sent/viewed/expired can be rejected): WhatsApp "Patil ka kaam cancel ho gaya, advance wapas kar diya" → pick the quote → refund amount, or the same from the dashboard's quote page.
  - The contractor returns the money by UPI themselves; we only record it (optional UPI ref).
  - A refund voucher `RF/{FY}/0001` cites the receipt vouchers it refunds and splits the refund into taxable value + GST the same way. The PDF goes to the contractor to forward.
  - The quote becomes cancelled with its later stages; reminders, dues and stage invoices stop. The pay page says the job was cancelled and links the voucher.
  - Only for advances with no invoice yet (after an invoice it's a credit note under s.34, not built).
  - Open questions for the owner: allow partial refunds? (A kept amount is probably consideration needing a tax invoice: **[CA]**.) A plain refund receipt for unregistered contractors?
- **"Kaccha" (no-GST, off-the-books) bills, discussed 2026-12-04:** the owner asked for a with-GST / without-GST choice per job or payment. **Declined:** a registered contractor owes GST on every taxable job, so this would be tax evasion built into the product (and a risk for Meta verification and the contractors' own records). Legal alternatives were offered and deferred ("later"):
  - unregistered contractors already get plain no-GST bills (`gst_scheme=unregistered`);
  - a "rough estimate" message (rate-card prices, no GST breakdown, marked not-a-bill) before the real quote;
  - a "cash" label on recorded payments ("Patil ne 10000 cash diya");
  - the composition scheme for registered contractors (**[CA]**: works-contractor eligibility).
- Offered and not started: a step-by-step end-to-end test checklist (what to send, what to expect) for when Meta unblocks, and a one-page Hinglish how-to for pilot contractors.
- Delivery confirmed 2026-12-04 (replies `sent` + `read`; leftover quote 1 cancelled). Next: the end-to-end test with a second phone as the customer.
  - Then the end-to-end test on WhatsApp. Main loop: quote → send to a second phone → Accept → pay page → dashboard login.
  - The 2026-12-04 features, none of which has reached a real phone yet:
    - a part advance by UPI → forward the SMS → "✅ ₹X mark karo" → receipt; then the rest → second receipt; the same SMS again → "pehle hi record";
    - a PhonePe/GPay screenshot (the first live run of `read_payment`);
    - "Patil ne mana kar diya", "Not interested?" on the pay page, a late Accept → Renew, and the "Hi" hint.
  - Then: Indian number → CA review → the Pune pilot.
  - Build backlog (none of it blocks the pilot): refund voucher, rough estimate / cash label, Tally export, multi-user, R2 check, Langfuse.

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
- Icons: `.venv/Scripts/python -m scripts.make_icons` (Pillow) after changing the mark.
- See the dashboard locally without WhatsApp: `python -m scripts.seed_demo`, then insert a `DashboardSession` for contractor `919999900001` (hash with `auth._hash("session", token)`) and send the token as the `vq_session` cookie. **Start the API with `RUN_WORKER_IN_APP=false` and `WA_ACCESS_TOKEN=` empty**: the local `backend/.env` holds the production WhatsApp token, and the worker would act on queued jobs. Screenshots: Playwright with `channel="msedge"` (Edge is installed; no Chrome), in a scratch venv.
- Windows machine. ffmpeg is **not** installed locally (the Docker image has it). In Git Bash, prefix commands that take `/path` arguments with `MSYS_NO_PATHCONV=1`.
- Tools: the `tailwind-4-docs` skill (`.claude/skills/`; its docs snapshot `references/docs/` is gitignored for licence reasons, refresh weekly with `python scripts/sync_tailwind_docs.py --accept-docs-license` from the skill folder) and the `getdesign` MCP server (user scope; `get_design` / `export_tokens`).

## Architecture (`backend/app/`)
| File | Role |
|---|---|
| `main.py` | FastAPI webhook: verify, `X-Hub-Signature-256` check, then the dedupe row and a job are written in **one transaction** (no work in the request). Also admin routes (`X-Admin-Token`), `/pay/{token}` (+ `POST /pay/{token}/decline`), `/q/{token}.pdf`, `/r/{token}.pdf` (receipt voucher), and the public pages `/` (`site.py`, home page for Meta's business checks) and `/privacy` (`privacy.py`) |
| `web_style.py` | Shared CSS, logo, nav and footer for the public HTML pages (`site.py`, `privacy.py`, `/pay/{token}`); light/dark via `prefers-color-scheme`, no JS or web fonts. `ICON_FILES` lists the icons `main.py` serves from `app/static/` (`/favicon.ico`, `/icon.svg`, `/apple-touch-icon.png`) |
| `jobs.py`, `worker.py` | Durable DB job queue: at-least-once, retries with backoff then `dead`, `run_at` scheduling (for Phase 4 nudges), jobs with the same `key` (sender phone) run one at a time in order. Kinds: `wa_inbound`, `wa_status`, `quote_nudge`, `payment_reminder`, `quote_expire`, `rate_aliases` (the last three are scheduled with `run_at` and re-check the quote's status when they run). Worker runs in-app by default |
| `db.py`, `../migrations/` | Engine, naming convention, `migrate()` = `alembic upgrade head` (run at startup) |
| `storage.py` | `Storage` Protocol: `LocalStorage` (dev) / `S3Storage` (AWS or R2). Keys `media/{contractor}/…`, `pdfs/{contractor}/…`; DB stores keys, never paths |
| `observability.py` | Optional Sentry; scrubs request bodies and locals (customer data) before sending |
| `conversation.py` | State machine for contractor **and** customer. Photos/PDFs are pending media; `command()` spots whole-message "bill banao" / "rate card banao" (a caption triggers a `bill:go` job delayed 20 s so all pages arrive first). Buttons `bill:go` / `ratecard:go`, `rc_save:` / `rc_incl:` / `rc_cancel:{draft_id}`. `handle(Inbound)`, `handle_status(StatusUpdate)`. Quote status: `awaiting_confirm → confirmed → sent → viewed → accepted`, or `cancelled`; sent/viewed → `rejected` / `expired` (→ renewed back); invoices end at `paid`. Phase 4 phrases (`followups.is_status` / `is_paid` / `is_rejection` / `is_trigger`) and greetings (`is_greeting` → `greeting_hint`) are checked only when no draft is open. Buttons `ms:{milestone_id}` (start a milestone invoice), `paid:{invoice_id}`, `msp:{milestone_id}` (the whole due), `pp:{m|i}:{id}:{amount}[:{upi_ref}]` (record that amount), `rej:` / `renew:{quote_id}`, `pay:go` (read the last photo as a UPI screenshot), `no:0`. A forwarded bank SMS (`parse_upi_sms`) or a screenshot goes to `_on_payment_proof`, which only suggests the `paid:` / `msp:` buttons. `customer_declined(token, reason)` is called by the pay page's decline form. `nudge_quote` / `remind_payment` / `expire_quote` are the job handlers; they raise on a send failure so the queue retries, and a count of `OutboundMessage` rows makes a retry after a successful send a no-op. Contractor button ids: `confirm:` / `cancel:` / `send:` / `keep:{quote_id}`. Customer template payloads: `accept:` / `ask:{public_token}`; only the number the quote was sent to may act. A bare phone or shared contact sets the customer number. `_notify` switches to a fixed-wording contractor template (`quote_accepted` / `customer_message` / `send_failed`, no free-form variable) outside the contractor's 24 h window; the view ping is skipped there |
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
| `payments/upi_sms.py` | Forwarded bank SMS → `PaymentProof` (amount, payer, UPI ref; credit vs debit), plus `amount_of`. Pattern matching only |
| `payments/upi.py` | VPA check, advance amount, `upi://pay` URI, QR SVG (segno). Served by `GET /pay/{token}`; the PDF is at `GET /q/{token}.pdf` |
| `auth.py`, `dashboard_api.py` | Dashboard login (WhatsApp code → `vq_session` cookie; `LoginCode` / `DashboardSession`, hashes only) and the `/api` router. `check_profile` validates contractor settings for both the dashboard and `/admin/contractors` |
| `lifecycle.py` | Quote states after sending: `expire_if_due`, `reject(by=contractor/customer)`, `renew`, `start_validity` (sets `expires_at`, enqueues `quote_expire`). Shared by `conversation.py`, the pay page and `dashboard_api.py`; sends nothing itself |
| `receipts.py` | Receipt vouchers for stages paid before their invoice: `issue` (called by `ledger.mark_milestone_paid`), `load_pdf` (render + store on first use), `advance_note` for the stage's later invoice. PDF in `pdf/render.render_receipt_pdf` |
| `signup.py` | Contractor registration over WhatsApp for unknown numbers (`Signup` row per half-finished registration); called from `Conversation.handle` after the customer-relay check |
| `aliases.py` | Hinglish/Marathi aliases for rate-card rows: LLM suggestions (`rate_aliases` job), filters, extraction labels, learning from the contractor's corrections |
| `ledger.py` | What customers owe and payments received (`Payment` rows, part payments, `record_payment`, `match_payment`). Used by both `conversation.py` and the dashboard |
| `metrics.py` | Pilot metrics per contractor and across the pilot (`/api/stats`, `/admin/metrics`) |
| `pipeline/states.py`, `pipeline/phone.py` | GST state codes from a state name (place of supply); Indian mobile → E.164 digits |

Dashboard (`../dashboard/`): Next.js 16 + Tailwind 4 + shadcn/ui (Base UI) + SWR. Client-side pages that use `src/lib/api.ts`. Components that read the URL must sit inside `<Suspense>` (Cache Components), and nothing may read the clock (`new Date()`) during render: read it on the client (`useSyncExternalStore` with a `null` server snapshot, see the home-page greeting). `src/proxy.ts` sends visitors without a session to `/login`; its matcher must skip public files (icons, `manifest.webmanifest`). See `dashboard/README.md`.

**Design:** follow `DESIGN.md` (repo root) for all UI work, dashboard and public pages alike: dark-first with light mode, one green accent, pill controls, bold compact type, mobile-first. Use the theme tokens (Tailwind classes such as `bg-card`, `bg-surface-hover`, `text-brand-ink`, or the CSS variables in `app/web_style.py`), not new hex values. Load the `tailwind-4-docs` skill before Tailwind changes.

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
- **Commits and PRs are attributed only to the owner:** no `Co-Authored-By: Claude` line or other Claude attribution in commit messages or PR descriptions (`.claude/settings.json` `attribution` is empty).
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
