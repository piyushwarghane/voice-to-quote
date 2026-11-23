# Voice-to-Quote

A contractor sends a Hinglish or Marathi voice note and site photos on WhatsApp and gets back a priced GST quotation built from their own rate card.

**Phase 1 (this code):** WhatsApp in → speech-to-text → Claude pulls out the line items → items matched to the rate card → read-back for the contractor to confirm or correct → numbered GST PDF sent back to the contractor.

Coming next (see the plan): sending to the customer through templates with a UPI link, paper bill → invoice, follow-ups and milestone invoices, and a dashboard.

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
4. Send a voice note to the test number.

Install **ffmpeg** for voice notes longer than about 25 seconds. The Docker image already includes it.

## Deploy
`docker compose up --build` runs the app with Postgres. For production, use Railway, Render or Fly.io in an Indian region, or AWS `ap-south-1`. Set `WA_APP_SECRET` so webhook signatures are checked, and use a permanent System User token for WhatsApp.

## Known limits of Phase 1
- The PDF uses Helvetica: `₹` is printed as `Rs.` and Devanagari text is not rendered yet (fix: Noto font + text shaping).
- Background work runs in FastAPI `BackgroundTasks` and is lost if the server restarts mid-job. Move it to a job queue before going live.
- Tables are created with `create_all`. Add Alembic migrations before the schema changes in production.
- GST rules need review by a chartered accountant. Each rate-card row carries its own GST rate.
