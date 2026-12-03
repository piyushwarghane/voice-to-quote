"""Public privacy policy page (`GET /privacy`). Meta needs its URL before the app can be published.

Keep it true to what the code does: if a new processor or data type is added, update this page.
"""

import html

from .config import settings

UPDATED = "3 December 2026"

_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Privacy policy · Mannchaha</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f4f6f9;color:#1c2430;line-height:1.55}}
main{{max-width:720px;margin:0 auto;padding:24px 16px 48px}}
.card{{background:#fff;border-radius:14px;padding:20px 22px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
h1{{font-size:24px;margin:0 0 4px}} h2{{font-size:17px;margin:26px 0 6px}}
.muted{{color:#5b6675;font-size:14px}} ul{{padding-left:20px}} li{{margin:4px 0}}
</style></head><body><main><div class="card">
<h1>Privacy policy</h1>
<p class="muted">Mannchaha · last updated {updated}</p>

<p>Mannchaha is a WhatsApp service that helps contractors turn voice notes and photos into quotations
and GST invoices, send them to their customers, and keep track of payments. This page explains what
we store, why, who processes it, and how to have it deleted.</p>

<h2>Who this covers</h2>
<ul>
<li><b>Contractors</b> who use Mannchaha on WhatsApp or through the dashboard at app.mannchaha.com.</li>
<li><b>Their customers</b>, who receive a quotation or invoice from a contractor through Mannchaha.</li>
</ul>

<h2>What we collect</h2>
<ul>
<li><b>From contractors:</b> WhatsApp number and profile name; business details you give us (business
name, address, GSTIN, UPI ID, payment schedule); your rate card; the voice notes, photos, paper bills
and PDFs you send; and your messages to the Mannchaha number.</li>
<li><b>About customers:</b> the name, phone number, site address and GST details a contractor enters,
the quotations and invoices made for them, their replies and button taps (such as Accept), message
delivery and read status, and the payment status the contractor records.</li>
<li><b>Dashboard login:</b> one-time login codes and session tokens, stored only as hashes.</li>
</ul>
<p>We do not collect card or bank details. Payments go directly from the customer's UPI app to the
contractor; we only record what the contractor marks as received.</p>

<h2>Why we use it</h2>
<ul>
<li>To transcribe voice notes, read photos and bills, price items from the contractor's own rate card,
and produce quotations and invoices.</li>
<li>To send those documents, reminders and replies on WhatsApp, only after the contractor confirms.</li>
<li>To show contractors what is owed and paid, and to measure how well the service works
(for example, time from voice note to sent quote).</li>
</ul>
<p>We do not sell personal data, use it for advertising, or send marketing messages to customers.</p>

<h2>Who processes it for us</h2>
<ul>
<li><b>Meta (WhatsApp Business Platform)</b>: delivers messages to and from WhatsApp.</li>
<li><b>Sarvam AI</b>: converts voice notes to text.</li>
<li><b>Anthropic (Claude)</b>: reads transcripts, photos and bills to list the items and quantities.
Prices are never set by the AI; they come from the contractor's rate card.</li>
<li><b>Oracle Cloud (India)</b>: hosts our servers and database.</li>
</ul>
<p>These providers process data only to provide their service to us. Some of them may process data
outside India.</p>

<h2>How long we keep it</h2>
<p>We keep a contractor's data, and the quotations and invoices they made, while their account is
active, because invoices are business records. Backups are kept for 14 days and then deleted.</p>

<h2 id="delete">Deleting your data</h2>
<p>A contractor can ask us to delete their account and everything in it. A customer can ask us to
delete their details; we will also let the contractor know, since the invoice is their record too.
To ask, {contact}. We act on requests within 30 days, and copies in backups expire within 14 days
after that.</p>

<h2>Security</h2>
<p>Data is sent over HTTPS, stored files are private, customer links use random tokens, dashboard
codes are hashed, and error reports never include message contents.</p>

<h2>Changes</h2>
<p>If we change this policy we will update the date at the top of this page.</p>
</div></main></body></html>"""


def privacy_page() -> str:
    email = settings.privacy_contact_email.strip()
    if email:
        e = html.escape(email)
        contact = f'email <a href="mailto:{e}">{e}</a>'
    else:
        contact = "send a message to the Mannchaha WhatsApp number"
    return _PAGE.format(updated=UPDATED, contact=contact)
