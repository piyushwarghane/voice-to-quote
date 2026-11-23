---
name: whatsapp-cloud-api
description: Meta WhatsApp Cloud API facts for this project — webhook payloads, sending text/buttons/documents/templates, media download, the 24-hour customer service window, template categories and per-message pricing (incl. the Oct 2026 changes). Load before writing or changing anything in backend/app/whatsapp/, the webhook in main.py, or any code that messages end customers.
---

# WhatsApp Cloud API: project reference

Our client is `backend/app/whatsapp/client.py` (`WhatsAppCloud`, httpx, Graph version from `WA_API_VERSION`, default `v23.0`). Everything goes through the `Messenger` Protocol so tests can fake it.

**Source docs.** Re-check them when in doubt, because Meta changes these often:
- API: https://developers.facebook.com/docs/whatsapp/cloud-api
- Templates: https://developers.facebook.com/docs/whatsapp/business-management-api/message-templates
- Pricing: https://developers.facebook.com/docs/whatsapp/pricing

Pricing facts below were checked on 2026-11-24.

## Endpoints we use
- **Send:** `POST https://graph.facebook.com/{ver}/{PHONE_NUMBER_ID}/messages` with `Authorization: Bearer {token}` and a body of `{"messaging_product":"whatsapp","to":"<E.164 digits>", "type": ...}`.
- **Upload media:** `POST /{ver}/{PHONE_NUMBER_ID}/media`, multipart: `file`, `type`, `messaging_product=whatsapp`. Returns `{"id": ...}`.
- **Download media:** `GET /{ver}/{MEDIA_ID}` returns `{url, mime_type, ...}`. Then `GET url` with the **same Bearer header**. The URL is short-lived, so download immediately.
- **Webhook verify:** `GET /webhook?hub.mode=subscribe&hub.verify_token=..&hub.challenge=..`. Echo the challenge as plain text.
- **Webhook events:** `POST` with header `X-Hub-Signature-256: sha256=<HMAC-SHA256(app_secret, raw_body)>`.
  - Respond 200 fast; Meta retries on failure, so de-duplicate by message `id`.
  - The same webhook also carries `statuses` (sent/delivered/read/failed) for messages we sent. Phase 2 should store these, e.g. to know when a customer has read the quote.

## Inbound message shapes (`entry[].changes[].value.messages[]`)
- `text` → `m.text.body`
- `audio` → `m.audio.id`, `m.audio.mime_type`. Voice notes are `audio/ogg; codecs=opus`.
- `image` → `m.image.id`, `m.image.mime_type`, optional `m.image.caption`
- `document` → `m.document.id`, `filename`, `mime_type`. Paper bills may arrive as PDF documents; **Phase 3 must handle this type**.
- `interactive` → `m.interactive.button_reply.id` (reply buttons) or `list_reply.id`
- `button` → `m.button.payload` (quick-reply button on a **template**)
- `m.from` is the sender phone (digits). `value.contacts[0].profile.name` holds the sender's WhatsApp name.

## Outbound message limits
| Message type | Limits |
|---|---|
| Text | Body ≤ 4096 chars |
| Interactive reply buttons | ≤ 3 buttons, title ≤ 20 chars, id ≤ 256 chars, body ≤ 1024 chars |
| Interactive list | Up to 10 rows |
| Document | `{"document": {"id" or "link", "filename", "caption"}}` |

## 24-hour customer service window (CSW)
- The window opens or resets each time the **user** messages us and lasts 24 hours.
- Inside it we may send free-form (non-template) messages. **Outside it, only approved templates.**
- Only message users who have opted in.
- **For us:**
  - The contractor is almost always inside a window, because they just messaged us. Read-backs are free-form.
  - The **end customer** has never messaged us. The first message (the quote PDF) **must be an approved template**, and so must the day-2/day-5 nudges, milestone invoices and payment reminders, unless the customer replied within the last 24 hours.

## Templates
- **Categories:** `MARKETING`, `UTILITY` (transactional: quotes, invoices, payment reminders), `AUTHENTICATION`.
  - Keep ours strictly transactional so they are approved as UTILITY. Promotional wording gets them re-categorised as marketing, which costs more.
- **Approval:** created per WhatsApp Business Account and approved asynchronously, which can take hours to days. **Submit early.**
- **Components:** header (text/image/**document**), body with `{{1}}` variables, footer, and buttons (quick reply, URL, phone). Quick-reply taps come back as `type: "button"` with `payload`.
- **Send shape:** `{"type":"template","template":{"name":..,"language":{"code":"hi" | "en" | "mr"},"components":[...]}}`
- **Templates Phase 2 needs:**
  - `quote_sent`: document header; body naming the contractor and amount; Accept / Question buttons.
  - `quote_reminder`
  - `invoice_milestone`: document header plus a UPI URL button.
  - `payment_reminder`
- WhatsApp cannot open `upi://` deep links from a URL button. Use an https page that redirects or shows a QR, or a Razorpay payment link.

## Pricing (per message, since 2025-07-01)
- Charged per **delivered** business-to-user message, by category and recipient market. India has its own rates (see the INR rate card).
- User-to-business messages are free.
- **Changes from 2026-10-01:**
  - Service (free-form) messages are free only for the first **1,000 per phone number per month**, then charged.
  - Utility templates sent inside an open CSW are **no longer free**.
- India accounts must move billing to **INR by 2026-12-31**. Non-INR accounts stop delivering from 2027-01-01.
- **Effect on unit economics:** each quote now costs a few charged service messages (read-backs and corrections) beyond the free tier, plus the customer templates. Keep read-backs to 1–2 messages per round and avoid chatty acknowledgements once volume grows.

## Gotchas
- Business verification and a display-name review are needed before going beyond the test number. The test number can only message up to 5 verified recipients.
- Temporary access tokens expire in about 24 hours. Production needs a **System User** permanent token.
- Phone numbers are sent as digits without `+`.
- Rate and quality limits apply. A low quality rating (users blocking or reporting) reduces sending limits.
