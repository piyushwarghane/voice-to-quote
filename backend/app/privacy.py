"""Public privacy policy page (`GET /privacy`). Meta needs its URL before the app can be published.

Keep it true to what the code does: if a new processor or data type is added, update this page.
"""

import html

from .config import settings
from .web_style import dashboard_url, document, footer, top_nav

UPDATED = "3 December 2026"

_CSS = """
.doc{max-width:760px;margin:0 auto;padding:40px 20px 24px}
.doc header{padding:32px 0 28px}
.doc h1{font-size:clamp(40px,7vw,64px);font-weight:900;letter-spacing:-.04em}
.doc .card{padding:clamp(22px,4vw,40px);font-size:16px;line-height:1.65}
.doc h2{font-size:22px;font-weight:800;margin:34px 0 8px}
.doc .card>h2:first-child{margin-top:0}
.doc ul{padding-left:22px}.doc li{margin:6px 0}
.doc a{color:var(--ink);font-weight:700}
.hero-wash{position:absolute;inset:0 0 auto 0;height:360px;pointer-events:none;z-index:-1;
background:linear-gradient(180deg,rgba(30,215,96,.22),transparent)}
"""

_PAGE = """{nav}<div class="hero-wash"></div><main class="doc">
<header><p class="eyebrow">Mannchaha</p>
<h1>Privacy policy</h1>
<p class="muted">Mannchaha · last updated {updated}</p></header>
<div class="card">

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
</div></main>{footer}"""


def privacy_page() -> str:
    email = settings.privacy_contact_email.strip()
    if email:
        e = html.escape(email)
        contact = f'email <a href="mailto:{e}">{e}</a>'
    else:
        contact = "send a message to the Mannchaha WhatsApp number"
    dash = dashboard_url(settings.public_base_url)
    body = _PAGE.format(updated=UPDATED, contact=contact, nav=top_nav(dash), footer=footer(dash))
    return document(title="Privacy policy · Mannchaha", body=body, extra_css=_CSS)
