"""Public "Register as a contractor" page: sends the visitor to the Mannchaha WhatsApp number with a
pre-filled message, where `signup.py` asks the registration questions. No form on the website: registration
stays on WhatsApp, so the number that registers is the number that will send voice notes."""

import html
import re
from urllib.parse import quote

from app.config import settings
from app.payments.upi import qr_svg
from app.web_style import document, dashboard_url, footer, top_nav

# The message WhatsApp pre-fills when the visitor taps the button (they can still edit it before sending).
REGISTER_TEXT = "Namaste! Mujhe Mannchaha par contractor ke roop mein register karna hai."

_WORD = re.compile(r"[a-z]+")


def is_register_text(text: str | None) -> bool:
    """The pre-filled message, or a short typed 'register karna hai' / 'register'. Long messages that merely
    mention the word (e.g. a job description) are not."""
    words = _WORD.findall((text or "").lower())
    if "register" not in words or len(words) > 14:
        return False
    return len(words) <= 2 or "karna" in words or "mannchaha" in words


def display_number() -> str:
    return re.sub(r"\D", "", settings.wa_display_number)


def wa_link() -> str | None:
    n = display_number()
    return f"https://wa.me/{n}?text={quote(REGISTER_TEXT)}" if n else None


def pretty_number(n: str) -> str:
    if len(n) == 12 and n.startswith("91"):
        return f"+91 {n[2:7]} {n[7:]}"
    if len(n) == 11 and n.startswith("1"):
        return f"+1 {n[1:4]}-{n[4:7]}-{n[7:]}"
    return f"+{n}"


_CSS = """
.reg{display:grid;gap:32px;align-items:start;padding:48px 0 24px}
@media (min-width:900px){.reg{grid-template-columns:1.2fr 1fr;gap:56px;padding-top:72px}}
.reg h1{font-size:clamp(36px,6vw,60px);font-weight:900}
.reg .lead{font-size:18px;color:var(--muted);margin:16px 0 0;max-width:560px}
.reg .cta{margin-top:28px;display:flex;flex-wrap:wrap;gap:12px}
.reg .num{margin-top:14px;font-size:14px;color:var(--muted)}
.reg .num b{color:var(--fg)}
.steps{list-style:none;padding:0;margin:32px 0 0;display:grid;gap:10px;counter-reset:s}
.steps li{counter-increment:s;display:flex;gap:14px;align-items:flex-start}
.steps li:before{content:counter(s);flex:none;width:28px;height:28px;border-radius:999px;background:var(--green);
color:var(--on-green);font-weight:800;display:flex;align-items:center;justify-content:center;font-size:14px}
.steps b{display:block}
.steps span{color:var(--muted);font-size:15px}
.qr{text-align:center}
.qr .code{background:#fff;border-radius:12px;padding:14px;width:220px;margin:0 auto}
.qr .code svg{width:100%;height:auto;display:block}
.qr p{color:var(--muted);font-size:14px;margin:14px 0 0}
@media (max-width:899px){.qr{display:none}}
"""

_BODY = """{nav}
<main><div class="wrap">
<section class="reg">
<div>
<p class="eyebrow">For contractors</p>
<h1>Register on WhatsApp</h1>
<p class="lead">Registration happens on WhatsApp, from the number you will send voice notes from.
It takes about 2 minutes.</p>
{cta}
<ol class="steps">
<li><div><b>Open WhatsApp</b><span>Tap the button. A message is ready to send to Mannchaha.</span></div></li>
<li><div><b>Answer 5 short questions</b><span>Business name, your name, state, GST status and UPI ID
(the UPI ID can be skipped).</span></div></li>
<li><div><b>Send your rate list</b><span>A photo or PDF of your rates, or old quotations, becomes your rate card.
Then send your first voice note from a site.</span></div></li>
</ol>
<p class="num">Already registered? <a href="{dash}">Log in to the dashboard</a>.</p>
</div>
{qr}
</section>
</div></main>
{footer}"""


def register_page() -> str:
    dash = dashboard_url(settings.public_base_url)
    link, n = wa_link(), display_number()
    if link:
        cta = (f'<div class="cta"><a class="btn green big" href="{html.escape(link)}">Open WhatsApp</a></div>'
               f'<p class="num">Or message <b>{pretty_number(n)}</b> on WhatsApp and say '
               f'<b>&ldquo;register karna hai&rdquo;</b>.</p>')
        qr = (f'<aside class="card qr"><div class="code">{qr_svg(link)}</div>'
              "<p>On a computer? Scan this with your phone&rsquo;s camera to open WhatsApp.</p></aside>")
    else:
        cta = '<p class="num">Registration on WhatsApp opens soon.</p>'
        qr = ""
    body = _BODY.format(nav=top_nav(dash), footer=footer(dash), dash=html.escape(dash), cta=cta, qr=qr)
    return document(
        title="Register as a contractor · Mannchaha",
        description="Register your contracting business on Mannchaha from WhatsApp in about 2 minutes.",
        body=body,
        extra_css=_CSS,
    )
