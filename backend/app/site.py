"""Public home page (`GET /` on the bare domain). Meta's display-name review and business verification
check that the website names the business and says what it does, so keep this page true to the product.
"""

import html

from .config import settings
from .web_style import LOGO_SVG, dashboard_url, document, footer, top_nav

_CSS = """
.hero{position:relative;overflow:hidden}
.hero:before{content:"";position:absolute;inset:0 0 auto 0;height:520px;pointer-events:none;
background:linear-gradient(180deg,rgba(30,215,96,.28),rgba(30,215,96,.06) 55%,transparent)}
.hero .wrap{position:relative;display:grid;gap:40px;padding-top:48px;padding-bottom:56px;align-items:center}
@media (min-width:900px){.hero .wrap{grid-template-columns:1.1fr .9fr;padding-top:72px;padding-bottom:80px}}
.hero h1{font-size:clamp(52px,10vw,104px);font-weight:900;letter-spacing:-.045em}
.hero .lead{font-size:clamp(19px,2.4vw,24px);font-weight:700;line-height:1.3;margin:18px 0 0;max-width:560px}
.hero .lead-sub{font-size:16px;color:var(--muted);margin:14px 0 0;max-width:520px}
.cta{display:flex;flex-wrap:wrap;gap:12px;margin-top:30px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:28px;padding:0;list-style:none}
.chips li{background:var(--surface-2);border-radius:999px;padding:6px 14px;font-size:13px;font-weight:700}

/* phone mock-up of the WhatsApp conversation */
.phone{max-width:380px;width:100%;margin:0 auto;background:var(--frame);border-radius:36px;padding:10px;box-shadow:var(--shadow)}
.screen{background:var(--bg);border-radius:28px;overflow:hidden}
.chat-top{display:flex;align-items:center;gap:10px;padding:14px 16px;background:var(--surface)}
.chat-top svg{width:34px;height:34px}
.chat-top b{display:block;font-size:15px}
.chat-top small{color:var(--muted);font-size:12px}
.chat{display:flex;flex-direction:column;gap:10px;padding:16px 14px 18px}
.bub{max-width:86%;border-radius:16px;padding:10px 12px;font-size:13.5px;line-height:1.45;box-shadow:var(--lift)}
.bub.me{align-self:flex-end;background:#1ed760;color:#000;border-bottom-right-radius:4px}
.bub.bot{align-self:flex-start;background:var(--surface-2);border-bottom-left-radius:4px}
.voice{display:flex;align-items:center;gap:10px;min-width:210px}
.play{width:30px;height:30px;border-radius:50%;background:#000;flex:none;position:relative}
.play:after{content:"";position:absolute;left:12px;top:9px;border-left:9px solid #1ed760;border-top:6px solid transparent;border-bottom:6px solid transparent}
.wave{display:flex;align-items:center;gap:2px;height:24px;flex:1}
.wave i{display:block;width:3px;border-radius:2px;background:rgba(0,0,0,.55)}
.bub .t{font-size:11px;opacity:.7;margin-top:4px;text-align:right}
.bub table{border-collapse:collapse;width:100%;margin:6px 0;font-size:12.5px}
.bub td{padding:2px 0}.bub td+td{text-align:right;font-variant-numeric:tabular-nums;padding-left:10px}
.bub .tot td{border-top:1px solid var(--line);padding-top:5px;font-weight:800}
.btns{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:8px}
.btns span{background:var(--bg);border-radius:999px;text-align:center;padding:7px 4px;font-weight:700;font-size:12.5px;color:var(--ink)}

/* steps */
.steps{counter-reset:s;list-style:none;padding:0;margin:32px 0 0}
.steps li{counter-increment:s;position:relative;padding-top:64px}
.steps li:before{content:counter(s);position:absolute;top:22px;left:24px;font-size:15px;font-weight:800;width:32px;height:32px;
border-radius:50%;background:var(--green);color:#000;display:flex;align-items:center;justify-content:center}
.steps h3,.feat h3{font-size:19px;font-weight:800;letter-spacing:-.02em}
.steps p,.feat p{color:var(--muted);margin:8px 0 0;font-size:15px}
.feat .ic{width:44px;height:44px;border-radius:10px;display:flex;align-items:center;justify-content:center;font-size:22px;margin-bottom:18px;box-shadow:var(--lift)}
.c1{background:linear-gradient(135deg,#1ed760,#127a38)}.c2{background:linear-gradient(135deg,#539df5,#2a5ea8)}
.c3{background:linear-gradient(135deg,#ffa42b,#c2560c)}.c4{background:linear-gradient(135deg,#f3727f,#a3243a)}
.c5{background:linear-gradient(135deg,#b58cf5,#5b33a8)}.c6{background:linear-gradient(135deg,#5ee0d0,#14786c)}

.band{border-radius:16px;padding:40px 28px;background:linear-gradient(135deg,#1ed760,#0f7a37);color:#000;
display:flex;flex-wrap:wrap;gap:24px;align-items:center;justify-content:space-between}
.band h2{font-size:clamp(26px,4vw,38px);font-weight:900;color:#000}
.band p{margin:10px 0 0;font-size:16px;max-width:520px;color:rgba(0,0,0,.75)}
.band .btn{background:#000;color:#fff}
@media (min-width:900px){.band{padding:56px}}
.contact{font-size:17px}
.contact a{color:var(--ink);font-weight:700}
"""

_WAVE = "".join(f'<i style="height:{h}px"></i>' for h in (6, 12, 18, 9, 22, 14, 8, 16, 20, 11, 6, 15, 19, 10, 7, 13, 17, 9, 5, 11))

_BODY = """{nav}
<main>
<section class="hero"><div class="wrap">
<div>
<p class="eyebrow">For contractors in India</p>
<h1>Mannchaha</h1>
<p class="lead">Quotations and GST invoices for contractors, made on WhatsApp from a voice note.</p>
<p class="lead-sub">Speak the items and sizes at the site. Get a priced quotation from your own rate card,
check it, and send it to your customer with a UPI payment link. No app to install.</p>
<div class="cta"><a class="btn green big" href="/register">Register on WhatsApp</a>
<a class="btn line" href="{dash}">Contractor login</a></div>
<ul class="chips"><li>Interiors</li><li>Modular kitchens</li><li>Fabrication</li><li>Windows</li><li>Solar</li><li>Electrical</li></ul>
</div>

<div class="phone" role="img" aria-label="Example WhatsApp conversation: a voice note becomes a priced quotation">
<div class="screen">
<div class="chat-top">{logo}<div><b>Mannchaha</b><small>WhatsApp</small></div></div>
<div class="chat">
<div class="bub me"><div class="voice"><span class="play"></span><span class="wave">{wave}</span></div><div class="t">0:42</div></div>
<div class="bub bot">📋 <b>Patil, Kothrud</b><table>
<tr><td>Kitchen carcass, 42 sq ft</td><td>₹60,900</td></tr>
<tr><td>Shutters, laminate, 38 sq ft</td><td>₹34,200</td></tr>
<tr><td>Loft, 2 nos</td><td>₹9,000</td></tr>
<tr><td>GST 18%</td><td>₹18,738</td></tr>
<tr class="tot"><td>Total</td><td>₹1,22,838</td></tr></table>
Sab sahi hai?<div class="btns"><span>✅ Confirm</span><span>✏️ Change</span></div></div>
<div class="bub me">✅<div class="t">Confirmed · PDF ready</div></div>
</div></div></div>
</div></section>

<section class="sec" id="who"><div class="wrap">
<p class="eyebrow">Who it is for</p>
<h2>Built for the site, not the office.</h2>
<p class="sub">Small contractors in India (interiors, modular kitchens, fabrication, windows, solar and
electrical work) who visit sites during the day and type quotations late at night.</p>
</div></section>

<section class="sec" id="how" style="padding-top:8px"><div class="wrap">
<p class="eyebrow">How it works</p>
<h2>From voice note to paid, on WhatsApp.</h2>
<ol class="steps grid three">
<li class="card"><h3>Send a voice note</h3><p>At the site, the contractor sends a voice note (Hindi, Hinglish or Marathi) and
photos to the Mannchaha WhatsApp number.</p></li>
<li class="card"><h3>Priced from your rate card</h3><p>Mannchaha lists the items and sizes and prices them from the
contractor's own rate card. Anything unclear comes back as a question.</p></li>
<li class="card"><h3>Check and confirm</h3><p>The contractor checks the read-back and confirms. A quotation PDF with GST
is made.</p></li>
<li class="card"><h3>You tap send</h3><p>Only when the contractor taps send does the customer receive it on WhatsApp,
with an Accept button and a UPI payment link for the advance.</p></li>
<li class="card"><h3>Follow-ups for you</h3><p>Reminders, stage-wise invoices and a list of what each customer owes follow
on WhatsApp and in the dashboard.</p></li>
<li class="card"><h3>Paper bills too</h3><p>A photo of a handwritten bill can also be turned into a GST invoice.</p></li>
</ol>
</div></section>

<section class="sec" style="padding-top:8px"><div class="wrap">
<p class="eyebrow">Why contractors use it</p>
<h2>Your rates. Your call.</h2>
<div class="grid three" style="margin-top:32px">
<div class="card hover feat"><div class="ic c1">₹</div><h3>Never a guessed price</h3><p>Every rate comes from your rate card, or a price you say out loud. The AI only writes down what you said.</p></div>
<div class="card hover feat"><div class="ic c2">🧾</div><h3>GST worked out</h3><p>CGST and SGST, or IGST for a site in another state, with HSN/SAC codes and amounts in words.</p></div>
<div class="card hover feat"><div class="ic c3">✋</div><h3>Nothing goes without you</h3><p>Your customer sees nothing until you tap send. You stay in charge of every message.</p></div>
<div class="card hover feat"><div class="ic c4">📲</div><h3>Paid on UPI</h3><p>Customers pay straight to your own UPI ID from the link. No payment gateway fees.</p></div>
<div class="card hover feat"><div class="ic c5">🗣️</div><h3>Speak your language</h3><p>Hindi, Hinglish and Marathi voice notes, with the words you use at the site.</p></div>
<div class="card hover feat"><div class="ic c6">📊</div><h3>A dashboard for the evening</h3><p>See quotes, who owes what, and your rate card on any phone or computer.</p></div>
</div>
</div></section>

<section class="sec" style="padding-top:8px"><div class="wrap">
<div class="band"><div><h2>New to Mannchaha?</h2>
<p>Register from WhatsApp in about 2 minutes: five short questions, then send your rate list.</p></div>
<a class="btn big" href="/register">Register on WhatsApp</a></div>
</div></section>

<section class="sec" style="padding-top:8px"><div class="wrap">
<div class="band"><div><h2>Already on Mannchaha?</h2>
<p>Log in with your WhatsApp number to see your quotes, payments and rate card.</p></div>
<a class="btn big" href="{dash}">Contractor login</a></div>
</div></section>

<section class="sec" id="contact" style="padding-top:8px"><div class="wrap">
<p class="eyebrow">Contact</p>
<div class="card contact"><p style="margin:0">{contact}</p></div>
</div></section>
</main>
{footer}"""


def home_page() -> str:
    email = settings.privacy_contact_email.strip()
    if email:
        e = html.escape(email)
        contact = f'Email <a href="mailto:{e}">{e}</a>, or message the Mannchaha WhatsApp number.'
    else:
        contact = "Message the Mannchaha WhatsApp number."
    dash = dashboard_url(settings.public_base_url)
    body = _BODY.format(
        nav=top_nav(dash), footer=footer(dash), dash=html.escape(dash), contact=contact, logo=LOGO_SVG, wave=_WAVE,
    )
    return document(
        title="Mannchaha · quotations and GST invoices on WhatsApp",
        description="Mannchaha turns a contractor's voice note into a priced quotation and GST invoice on WhatsApp.",
        body=body,
        extra_css=_CSS,
        meta={"facebook-domain-verification": settings.meta_domain_verification.strip()},
    )
