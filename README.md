# Voice-to-Quote

A contractor sends a Hinglish or Marathi voice note and site photos on WhatsApp and gets back a priced GST quotation built from their own rate card.

**Phase 1:** WhatsApp in → speech-to-text → Claude pulls out the line items → items matched to the rate card → read-back for the contractor to confirm or correct → numbered GST PDF sent back to the contractor.

**Phase 2:** the contractor taps **📤 Customer ko bhejo** → the customer gets the PDF as a `quote_sent` template with **Accept** / **Question** buttons and a **Pay via UPI** link (`/pay/{token}`: UPI deep link + QR to the contractor's own VPA, optional advance %) → delivery/read statuses tracked → the contractor is pinged on accept, and customer questions are relayed. Place of supply follows the site's state (IGST when it differs). PDF uses Noto Sans + Noto Sans Devanagari with the ₹ sign.

**Phase 3–4:** paper bill → GST invoice, rate card from old quotes, day-2/day-5 nudges, payment schedules with milestone invoices and payment reminders.

**Phase 5:** a web dashboard (`dashboard/`, Next.js). The contractor logs in with a code on WhatsApp. They can see quotes, customers and what's owed, mark payments received, bulk-edit the rate card (CSV too) and set their GST/UPI/payment schedule. Pilot metrics are at `GET /admin/metrics`. See `dashboard/README.md`; `python -m scripts.seed_demo` gives you demo data.

## How it works

```
voice/text ─► stt.py (Sarvam) ─► llm.py (Claude structured output) ─► units.py + match.py + pricing.py
                                                                              │
             PDF ◄─ pdf/render.py ◄─ confirm ◄─ contractor reply ◄─ readback.py (WhatsApp)
```

| File | What it does |
|---|---|
| `app/main.py` | Webhook (verify, signature check, de-duplication, background processing), admin API |
| `app/conversation.py` | State machine: photos → draft → read-back → edit / confirm / cancel → PDF |
| `app/pipeline/llm.py` | Claude calls: `extract` (note + photos) and `interpret_reply` |
| `app/pipeline/units.py` | Dimension and unit maths (ft/m/mm → sqft, sqm, rft, rmt; kW; nos). Pure and tested |
| `app/pipeline/match.py` | Fuzzy rate-card matching. Below the threshold, or a near tie, it asks a question instead of guessing |
| `app/pipeline/gst.py` | CGST+SGST vs IGST, bill of supply for composition/unregistered contractors, round-off, financial year |
| `app/pdf/render.py` | Quotation PDF (fpdf2) |

**Safety rules built into the code:**
- The model never sets a price. A rate comes from the rate card or from a price the contractor states explicitly.
- Unknown items and missing sizes become questions.
- A quote cannot be confirmed while questions are still open.

## Run locally

```bash
cd backend
python -m venv .venv && .venv/Scripts/activate      # Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                                  # then fill in the keys
pytest                                                # 24 tests, no network needed
```

**Try it in the terminal without WhatsApp.** This needs `ANTHROPIC_API_KEY`:
```bash
python -m scripts.simulate
👷 > Patil ji, Baner site. teen khidki dedh by sava meter aluminium sliding, 12 light point, kitchen base 10 running feet
👷 > window 4 hai
👷 > /confirm
```

**Run the server:**
```bash
uvicorn app.main:app --reload
```

## Connect WhatsApp (Meta Cloud API)
1. Go to developers.facebook.com → create an app (Business) → add the **WhatsApp** product. You get a test number, `WA_PHONE_NUMBER_ID` and a temporary `WA_ACCESS_TOKEN`.
2. Expose your local server, for example with `ngrok http 8000`. Set the webhook URL to `https://<ngrok>/webhook` and the verify token to `WA_VERIFY_TOKEN`. Subscribe to `messages`.
3. Add your own phone as a test recipient. Register yourself as a contractor and upload a rate card:
   ```bash
   curl -X POST localhost:8000/admin/contractors -H "X-Admin-Token: change-me-admin" -H "Content-Type: application/json" \
     -d '{"wa_phone":"91XXXXXXXXXX","business_name":"My Interiors","gstin":"27ABCDE1234F1Z5","state_code":"27","upi_vpa":"me@upi"}'
   curl -X PUT localhost:8000/admin/contractors/91XXXXXXXXXX/rate-card -H "X-Admin-Token: change-me-admin" \
     -F file=@samples/rate_card_demo.csv
   ```
   Optional: `"advance_percent": 40` makes the customer's pay page ask for 40% of the total.
4. Send a voice note to the test number.
5. **Customer sending (Phase 2):** subscribe the webhook to `messages` (statuses arrive on the same field). Set `PUBLIC_BASE_URL` to your public https URL, plus `WA_WABA_ID` and `WA_APP_ID`, then submit the templates. Approval takes hours to days, so do this early:
   ```bash
   python -m scripts.create_templates --dry-run   # review the payloads
   python -m scripts.create_templates             # submit
   python -m scripts.create_templates --status    # check approval
   ```
   The pay-button URL is baked into the approved template. If `PUBLIC_BASE_URL` changes, the templates must be resubmitted.

Install **ffmpeg** for voice notes longer than about 25 seconds. The Docker image already includes it.

## Deploy
`docker compose up --build` runs the app with Postgres. Database migrations run on startup, and the job worker runs inside the app process (set `RUN_WORKER_IN_APP=false` and run `python -m app.worker` to split it out). Set `STORAGE_BACKEND=s3` with a **private** S3 or Cloudflare R2 bucket so voice notes and PDFs don't live on the container's disk, and `SENTRY_DSN` for error reports. For production, use Railway, Render or Fly.io in an Indian region, or AWS `ap-south-1`. Set `WA_APP_SECRET` so webhook signatures are checked, and use a permanent System User token for WhatsApp.

## Known limits
- The UPI link pays the contractor's VPA directly. Payment is not confirmed automatically; that needs Razorpay/Cashfree payment links (plan v2). Some UPI apps warn on, or cap, P2P intents with a pre-filled amount.
- Customer-facing templates are in English (`WA_TEMPLATE_LANG=en`). Add `hi`/`mr` variants once the English ones are approved.
- GST rules need review by a chartered accountant. Each rate-card row carries its own GST rate.
