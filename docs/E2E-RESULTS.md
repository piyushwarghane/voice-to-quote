# End-to-end test results

Real WhatsApp, production (`mannchaha.com`). **C** = contractor phone (contractor 1), **K** = customer phone, **C2** = registered test contractor.
Result: ✅ pass · ❌ fail (bug linked) · ⚠️ known issue accepted · ⏭️ skipped · blank = not run.

How a case is checked: prod log, DB rows, PDFs. Time-based jobs are pulled forward by setting that one job's `run_at = now()`.


### A0. Registration on WhatsApp (C, starting from an empty database)

| ID | Case | Result | Notes |
|---|---|---|---|
| S1 | "Hi" from an unregistered number → register offer with ✅ Register karo / ❌ Nahi | ✅ Pass | 2026-12-04, both numbers; all jobs `done`, no errors |
| S2 | ❌ Nahi → polite reply; "Hi" again → offer again |  |  |
| S3 | Full signup: business name, owner name, state, GST scheme (+ GSTIN), UPI ID → summary (no advance question) → ✅ → account created with no advance, welcome (rate card + optional advance in Settings) + how-to hint | ✅ Pass | Contractor 1 (917778880166): regular, GSTIN 27AASPW3034G1ZB, UPI skipped. Contractor 2 (919503522774): unregistered, UPI set. Advance empty on both |
| S4 | Wrong answers: 1-letter name, unknown state, malformed GSTIN, GSTIN of another state, bad UPI ID → error, same question again | ✅ Pass (partly) | Checked on the phone 2026-12-04: one-letter name, made-up state, UPI without @. Still to check: malformed GSTIN, GSTIN of another state |
| S5 | Voice note / photo during signup → "likhkar jawab dijiye", question repeated |  |  |
| S6 | ✏️ Dobara bharo → starts again; "cancel" mid-way → dropped |  |  |
| S7 | Rate list PDF (`backend/samples/rate_card_home_interiors.pdf`) + "rate card banao" → 33 rows proposed (2 lump-sum skipped) → save | ✅ Pass | 2026-12-04, contractor 2: Claude read the PDF in 19 s; 33 rows saved, names, units and rates all exact; 2 lump-sum rows skipped as designed. Imported rows have no HSN (not printed on the PDF) and no aliases (not read from photos/PDFs): add aliases on the dashboard rate card if Hinglish names don't match |
| S8 | Dashboard login with the new account (`login_otp` or text code) |  |  |
| S9 | After deploy + backfill: dashboard rate card shows "Also:" suggestions on the 33 items (kapat, otta, devghar…); removing one and saving keeps it removed | ✅ Backfill done 2026-12-05 | 33/33 rows have suggestions in the DB; check the "Also:" chips and removal on the dashboard |
| S10 | Voice note with Hinglish names ("do kapat 7 by 8, devghar, khidki 4 by 5") → matched rows or a "sliding ya hinged?" question, never a wrong row | ✅ Pass (2026-12-05, quote 2) | First run (quote 1) asked 7 questions incl. duplicates and the kapat list missed the wardrobe; read-back looked like 2 × 7 × 8. Fixed in 77c01b5. Retest: the first questions were overwritten by the correction, which answered exactly 4 things (kapat → hinged wardrobe, pooja + window in feet, ceiling plain); one voice correction cleared all; read-back "2 nos, har ek 7 × 8 ft / 2 × 56 sqft = 112 sqft"; total ₹2,29,200 |
| S11 | A word not on the card ("chaukat"): answer with the card item → read-back says "📒 Yaad rakh liya"; next quote with that word matches directly |  |  |
| S12 | Customer sends payment proof (PhonePe "Share receipt" screenshot, or pastes their debit SMS) → customer gets "jaankari bhej di"; contractor gets the screenshot + "✅ ₹X mark karo"; tap → customer gets the receipt + "Baaki: ₹…". Customer typing "maine bhej diya" → asked for a screenshot or SMS, nothing to the contractor | ✅ Pass (2026-12-05) | First run: only relayed as "[image bheja hai]"; built in 9d287ca. Retest: Haiku read ₹1, UPI ref 132782322854, payee piyushmwarghane@okaxis (4.5 s); contractor got screenshot + buttons; tap → payment 1 (₹1, payer Virendra Danav), RV/26-27/0001 to contractor and customer; all sends 200. Resending the same receipt (19:18) created a second open proof: the reader returned the PhonePe "T…" ID instead of the UTR. Fixed in 16c0868 (file hash + both refs) + 084952d (re-check at tap). Retest 20:04: matched by UTR, customer told "pehle hi record", nothing to the contractor, no new proof |

### A1. Onboarding and basics (C)

| ID | Case | Result | Notes |
|---|---|---|---|
| A1 | "Hi" with no draft open → greeting hint (voice note / *bill banao* / *hisaab*), no Claude call. |  |  |
| A2 | "namaste ji", "ok thanks", 👍 only → same hint. |  |  |
| A3 | Message from an unknown (non-contractor) number → polite "not registered" reply or ignored, nothing created. |  |  |
| A4 | Unsupported message types (sticker, location, video) → handled without crash; a sensible reply. |  |  |

### A2. Quote creation (C)

| ID | Case | Result | Notes |
|---|---|---|---|
| A5 | Voice note, Hinglish, items on the rate card ("teen sliding window 4 by 5, 200 sqft false ceiling") → transcript, read-back 📋: 60 sqft × ₹450 = ₹27,000; 200 × ₹95 = ₹19,000; total ₹46,000, no GST. |  |  |
| A6 | Voice note in Marathi → same quality. |  |  |
| A7 | Voice note longer than 30 s → chunked STT works (ffmpeg in Docker). |  |  |
| A8 | Unknown item ("granite counter") → ❓ question; confirm blocked until answered. |  |  |
| A9 | Missing size ("2 window") → ❓ size question. |  |  |
| A10 | Near-tie match (item matching two rows) → ❓ which one. |  |  |
| A11 | Spoken price override ("ceiling 110 rupay foot lagana") → that rate used, not the card. |  |  |
| A12 | Units: feet+inches, mm, "rft", points, kW, lumpsum → maths correct (check `units.py` cases). |  |  |
| A13 | Correction by voice/text ("window 4 nahi 5 hai") → re-priced read-back; `Quote.readbacks` increments. |  |  |
| A14 | Photos + voice note together → photos kept as pending media, quote built from the voice note. |  |  |
| A15 | Text-only quote request (typed instead of voice) → same flow. |  |  |
| A16 | Site in another state ("site Goa mein hai") → IGST question/handling (for C2). |  |  |
| A17 | ❌ cancel a draft → cancelled; new message starts fresh. |  |  |
| A18 | Two drafts in a row (new voice note while a draft is open) → treated as a reply to the open draft (documented behaviour), no duplicate. |  |  |

### A3. Confirm and PDF (C)

| ID | Case | Result | Notes |
|---|---|---|---|
| A19 | ✅ Confirm → PDF arrives: number `Q/26-27/000N`, date (IST), lines, total in words (lakh/crore), 15-day validity, payment schedule (40% advance / balance), contractor name; no address while unset. | ✅ Pass (2026-12-05) | Quote 2 → `Q/26-27/0001`; owner checked the PDF: per-piece sizes, total in words, valid 15 days; one full payment (no advance set) |
| A20 | Hindi/Marathi (Devanagari) text in the PDF renders (Noto). |  |  |
| A21 | Big quote (20+ lines, ₹10 lakh+) → PDF paginates, words correct. |  |  |
| A22 | GST quote for C2: CGST/SGST split, GSTIN, HSN/SAC, place of supply; IGST for inter-state; rounding. |  |  |
| A23 | Composition / unregistered → bill of supply, no tax lines. |  |  |

### A4. Send to customer (C → K)

| ID | Case | Result | Notes |
|---|---|---|---|
| A24 | Send K's number as text (with/without +91, spaces) → stored as E.164; shared contact card also works. | ✅ Pass (typed number) | Stored as `919284889572`; contact card not tried yet |
| A25 | 📤 Send tap → K receives `quote_sent` template: PDF header + Accept / Question / Pay via UPI. | ✅ Pass (2026-12-05) | `quote_sent` delivered to K, status `read` 14 s later |
| A26 | Confirm without send → nothing reaches K (rule: only the `send:` tap sends). | ✅ Pass | Confirm (20:01) sent nothing; the only outbound row is the `send:` tap at 20:03 |
| A27 | Send to a number not on WhatsApp → `send_failed` path, C told. |  |  |
| A28 | Delivery statuses stored (sent/delivered/read) in `outbound_messages`. | ✅ Pass | `outbound_messages` 1 → `read` |
| A29 | View ping to C when K opens/reads (inside C's 24 h window only). | ✅ Pass | Quote went `sent` → `viewed`; owner got "customer ne dekha" |

### A5. Customer actions (K)

| ID | Case | Result | Notes |
|---|---|---|---|
| A30 | Question button → K types a question → C gets it (free text inside window, `customer_message` template outside). |  |  |
| A31 | Accept → C gets "accepted"; quote `accepted`; milestones frozen; nudges stop. | ✅ Pass (2026-12-05) | Owner got "customer has accepted" |
| A32 | Accept tapped twice → idempotent. |  |  |
| A33 | Another number tapping a forwarded template's button → rejected (only the sent-to number may act). |  |  |
| A34 | Pay via UPI → `/pay/{token}`: amount = milestone 1 (₹18,400), payee VPA/name, QR, upi:// button opens GPay/PhonePe (stop before paying), light/dark mode. | 🟡 Retest | Fixed in 296d90a. Then PhonePe declined the "Open UPI app" link to a personal UPI ID ("declined for security reasons"); the page now leads with the QR + Download QR + Copy UPI ID. QR cropped: segno SVG had fixed width/height and no viewBox, CSS shrank it to 200 px so only the top-left corner showed (unscannable). Fix: `omitsize=True`. Also ₹2,29,200 is above the usual ₹1 lakh UPI limit per payment |
| A35 | Pay page "Download quotation" `/q/{token}.pdf` works; wrong token → 404. |  |  |
| A36 | "Not interested?" on the pay page with a reason → quote `rejected`, C told, K not messaged again. |  |  |
| A37 | K sends free text later (outside any button) → routed to C. |  |  |

### A6. Follow-ups and lifecycle

| ID | Case | Result | Notes |
|---|---|---|---|
| A38 | Day-2 `quote_reminder` to K (pull job forward) → template arrives; skipped if K already accepted or replied. |  |  |
| A39 | Day-5 reminder → same. |  |  |
| A40 | C says "Patil ne mana kar diya" → pick → `rejected`; K not messaged; reminders stop. |  |  |
| A41 | Expiry at 15 days (pull `quote_expire` forward) → `expired`, C pinged with Renew. |  |  |
| A42 | Late Accept on expired/rejected → K told; C offered `renew:`. |  |  |
| A43 | Renew (WhatsApp and dashboard) → back to sent/viewed for 15 days; old Accept and pay link work again. |  |  |
| A44 | Status check ("Patil ka kya hua?") → status reply. |  |  |

### A7. Payments (C)

| ID | Case | Result | Notes |
|---|---|---|---|
| A45 | "Patil ka 10000 aaya" (part) → "✅ ₹10,000 mark karo" → recorded; receipt voucher `RV/26-27/0001` PDF to C. |  |  |
| A46 | "hisaab" → "₹8,400 baaki (₹10,000 mil chuka)". |  |  |
| A47 | Pay page now shows ₹8,400; `payment_reminder` asks only for the rest. |  |  |
| A48 | Remaining amount → stage paid; second receipt; reminders stop. |  |  |
| A49 | Amount more than due → offer to settle; extra not carried forward. |  |  |
| A50 | Forward a real bank credit SMS → parsed (amount, payer, UPI ref) → matched button. |  |  |
| A51 | Same SMS again → "pehle hi record" (DuplicatePayment). |  |  |
| A52 | Debit SMS → flagged, not offered as income. |  |  |
| A53 | GPay / PhonePe / Paytm screenshot captioned "paisa aa gaya" → `read_payment` (first live run) → match; screenshot not added to any quote. |  |  |
| A54 | Photo then `pay:go` button → same. |  |  |
| A55 | Ordinary chat text never mistaken for an SMS. |  |  |
| A56 | Two customers owing the same amount → list to choose; payer name tie-break. |  |  |
| A57 | `payment_reminder` at +3/+7 days (pull forward) → template; stops after paid. |  |  |

### A8. Milestone invoices

| ID | Case | Result | Notes |
|---|---|---|---|
| A58 | "carcass ho gaya" / "balance ka bill bhejo" → pick stage → invoice draft `INV/26-27/000N` → confirm → send → K gets `invoice_sent`. |  |  |
| A59 | Invoice for a stage that had a receipt → "received against RV/…" note, balance correct, tax same as voucher. |  |  |
| A60 | "Patil ka invoice paid" (`paid:`) → invoice `paid`, no voucher. |  |  |
| A61 | Custom milestones from settings (3 stages) frozen correctly. |  |  |

### A9. Paper bill → invoice ("bill banao")

| ID | Case | Result | Notes |
|---|---|---|---|
| A62 | Photo of a clean printed bill + "bill banao" → lines, totals, GST question (inclusive vs exclusive always asked). |  |  |
| A63 | Multi-page bill (2–3 photos, caption on first) → all pages wait 20 s then one draft. |  |  |
| A64 | PDF of a bill → same. |  |  |
| A65 | Bill with arithmetic error / unclear digit / line sum ≠ total → ❓ questions. |  |  |
| A66 | Handwritten bill → reasonable read or clear questions. |  |  |
| A67 | Customer GSTIN on the bill → checked (valid/invalid checksum). |  |  |

### A10. Rate card

| ID | Case | Result | Notes |
|---|---|---|---|
| A68 | Photos of old quotes + "rate card banao" → draft rows → save; GST-inclusive rates split (`rc_incl:`). |  |  |
| A69 | Cancel rate-card draft. |  |  |
| A70 | Dashboard CSV import with errors → per-row errors; export round-trips. |  |  |
| A71 | Edit a rate on the dashboard → next quote uses it. |  |  |

### A11. Dashboard (app.mannchaha.com)

| ID | Case | Result | Notes |
|---|---|---|---|
| A72 | Login with C's number outside the 24 h window → `login_otp` template code (first live use); inside → text code. | 🟡 Partly (2026-12-05) | Inside the 24 h window: text code → verify → session (contractor 2). The `login_otp` template path (window closed) not tried yet |
| A73 | Wrong code ×N → rate limited; expired code rejected; logout. |  |  |
| A74 | Unregistered number → no code sent, no hint whether the number exists. |  |  |
| A75 | Home: greeting (IST), stats, metrics (time to sent, corrections, accept rate, days to advance). | ✅ Loads (2026-12-05) | /api/me, stats, quotes, payments all 200; visual check by the owner |
| A76 | Quotes list/detail/PDF; payment stages; receipt download; mark received with amount; mark rejected; renew. |  |  |
| A77 | Customers, payments pages match WhatsApp "hisaab". | ✅ Loads (2026-12-05) | /api/customers and /api/payments 200 |
| A78 | Settings: profile, address (appears on next PDF), GST scheme/GSTIN validation, UPI VPA validation, payment schedule. | 🟡 Opened (2026-12-05) | /api/settings 200; no edits tried yet |
| A79 | Theme light/dark/system; phone layout (bottom tabs); PWA install; no clock-related hydration errors. |  |  |
| A80 | Another contractor's quote id in the URL → 404 (scoping). |  |  |
| A81 | Dashboard never messages K (no send buttons that reach customers). |  |  |

### A12. Robustness and edge cases

| ID | Case | Result | Notes |
|---|---|---|---|
| A82 | Same webhook delivered twice → processed once (dedupe). |  |  |
| A83 | Sarvam down / timeout → C gets "dobara bhejiye", no half draft; Claude 5xx/overload → same; nothing duplicated on retry (handle is at-most-once). |  |  |
| A84 | WhatsApp send 5xx/429 → client retries; queue jobs retry with backoff then `dead`. |  |  |
| A85 | App restart mid-conversation (`docker compose up -d app`) → scheduled jobs survive and fire. |  |  |
| A86 | Bad webhook signature → 401/403, nothing queued. |  |  |
| A87 | Very long text, emoji-only, Devanagari typing, voice note with silence/noise. |  |  |
| A88 | Concurrent messages from C (voice + photos quickly) → ordered by job key. |  |  |
| A89 | 24 h window closed for C → contractor templates used (`quote_accepted`, `customer_message`, `send_failed`), view ping skipped. |  |  |

## Production readiness (Part B)

### B1. Must-do before the pilot

| ID | Item | Status | Notes |
|---|---|---|---|
| B1 | **Indian WhatsApp number** (now possible: "Add phone number" unlocked) → register, set display name, switch `WA_PHONE_NUMBER_ID`, re-test A1/A4 smoke. |  |  |
| B2 | **Error monitoring:** `SENTRY_DSN` is empty in prod → create a Sentry project, set it, verify a test error arrives (scrubbing already in `observability.py`). |  |  |
| B3 | **Uptime + alerting:** external monitor on `/health` and the dashboard (UptimeRobot/Better Stack free) → alert to the owner's phone/email; alert on `jobs` stuck in `dead`. |  |  |
| B4 | **Off-site backups + restore drill:** copy nightly `deploy/backup.sh` output off the VM (R2 bucket or laptop pull), and do one restore into a scratch Postgres to prove it works. |  |  |
| B5 | **CA review** of GST rules (`gst-rules` skill marked [CA]): quote/invoice/bill-of-supply/receipt-voucher layouts, inclusive split, rounding, numbering. |  |  |
| B6 | **Customer opt-out:** handle "STOP"/"band karo" from K → stop all reminders to that number (none today); required for Meta quality rating. |  |  |
| B7 | **Legal pages:** Terms of service for contractors; privacy page reviewed for India's DPDP Act (consent, data retention, deletion request path); a data-deletion route/process. |  |  |
| B8 | **Contractor onboarding:** today only `POST /admin/contractors` via curl → a small admin script or page to onboard pilot contractors (name, GST, UPI, rate card CSV) without hand-written JSON; one-page Hinglish how-to for them. |  |  |
| B9 | **Template quality watch:** check template/number quality rating weekly; plan for Meta's per-message pricing (utility templates cost per message in India) in unit economics. |  |  |

### B2. Hardening

| ID | Item | Status | Notes |
|---|---|---|---|
| B10 | Rate limiting on public routes (`/pay/{token}`, `/pay/{token}/decline`, `/auth/*`) at Caddy or app level. |  |  |
| B11 | Security pass: `/security-review` on the repo, dependency audit (`pip-audit`, `npm audit`), secrets only in `.env`, admin token rotation, SSH key-only + fail2ban on the VM, OS auto-updates. |  |  |
| B12 | LLM cost and latency budget per quote from `llm_call` logs; alert if a day's spend exceeds a threshold. |  |  |
| B13 | Load sanity: 20 contractors × a burst of voice notes → worker concurrency and VM CPU/RAM OK. |  |  |
| B14 | Data retention: delete pending media/old voice files after N days; storage growth on the 100 GB disk. |  |  |
| B15 | Staging copy of the stack (same VM, different subdomain and test WABA number) so fixes are tested before prod — optional for a 20-user pilot. |  |  |

## Bugs found

| # | Case | What happened | Fix (commit) | Deployed |
|---|---|---|---|---|
