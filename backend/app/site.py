"""Public home page (`GET /` on the bare domain). Meta's display-name review and business verification
check that the website names the business and says what it does, so keep this page true to the product.
"""

import html

from .config import settings

_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mannchaha · quotations and GST invoices on WhatsApp</title>
<meta name="description" content="Mannchaha turns a contractor's voice note into a priced quotation and GST invoice on WhatsApp.">
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f4f6f9;color:#1c2430;line-height:1.55}}
main{{max-width:720px;margin:0 auto;padding:24px 16px 48px}}
.card{{background:#fff;border-radius:14px;padding:22px;box-shadow:0 1px 4px rgba(0,0,0,.08);margin-bottom:16px}}
h1{{font-size:28px;margin:0 0 6px}} h2{{font-size:18px;margin:0 0 8px}}
.lead{{font-size:17px;margin:0}} .muted{{color:#5b6675;font-size:14px}}
ol,ul{{padding-left:20px;margin:0}} li{{margin:6px 0}}
.btn{{display:inline-block;background:#128c4a;color:#fff;text-decoration:none;padding:10px 16px;border-radius:10px;font-weight:600;margin:12px 8px 0 0}}
.btn.alt{{background:#e8edf3;color:#1c2430}}
footer{{text-align:center}} footer a{{color:#5b6675}}
</style></head><body><main>

<div class="card">
<h1>Mannchaha</h1>
<p class="lead">Quotations and GST invoices for contractors, made on WhatsApp from a voice note.</p>
<a class="btn" href="https://app.{domain}/">Contractor login</a>
</div>

<div class="card">
<h2>Who it is for</h2>
<p>Small contractors in India (interiors, modular kitchens, fabrication, windows, solar and
electrical work) who visit sites during the day and type quotations late at night.</p>
</div>

<div class="card">
<h2>How it works</h2>
<ol>
<li>At the site, the contractor sends a voice note (Hindi, Hinglish or Marathi) and photos to the
Mannchaha WhatsApp number.</li>
<li>Mannchaha lists the items and sizes and prices them from the contractor's own rate card. Anything
unclear comes back as a question.</li>
<li>The contractor checks the read-back and confirms. A quotation PDF with GST is made.</li>
<li>Only when the contractor taps send does the customer receive it on WhatsApp, with an Accept
button and a UPI payment link for the advance.</li>
<li>Reminders, stage-wise invoices and a list of what each customer owes follow on WhatsApp and in
the dashboard.</li>
</ol>
<p class="muted">A photo of a handwritten bill can also be turned into a GST invoice.</p>
</div>

<div class="card">
<h2>Contact</h2>
<p>{contact}</p>
</div>

<footer class="muted"><a href="/privacy">Privacy policy</a> · <a href="https://app.{domain}/">Dashboard</a></footer>
</main></body></html>"""


def home_page() -> str:
    email = settings.privacy_contact_email.strip()
    if email:
        e = html.escape(email)
        contact = f'Email <a href="mailto:{e}">{e}</a>, or message the Mannchaha WhatsApp number.'
    else:
        contact = "Message the Mannchaha WhatsApp number."
    domain = settings.public_base_url.split("://", 1)[-1].strip("/") or "mannchaha.com"
    return _PAGE.format(contact=contact, domain=html.escape(domain))
