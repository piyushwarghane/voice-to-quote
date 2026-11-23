"""UPI deep link + QR for paying the contractor's own VPA directly (zero fees, no KYC on our side).

WhatsApp URL buttons can't open `upi://`, so the template button points at our https /pay/{token}
page, which shows an "open UPI app" link and a QR (whatsapp-cloud-api skill).
"""

import re
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

import segno

_VPA = re.compile(r"^[\w.\-]{2,256}@[a-zA-Z][a-zA-Z0-9.\-]{1,64}$")


def valid_vpa(vpa: str | None) -> bool:
    return bool(vpa and _VPA.match(vpa))


def payable_amount(grand_total: Decimal, advance_percent: Decimal | None) -> Decimal:
    """Advance asked for on the quote: a % of the grand total, rounded to the rupee. No % -> full amount."""
    if not advance_percent or advance_percent <= 0 or advance_percent >= 100:
        return grand_total
    return (grand_total * advance_percent / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def upi_uri(vpa: str, payee_name: str, amount: Decimal, note: str) -> str:
    """NPCI UPI linking spec: upi://pay?pa=&pn=&am=&cu=INR&tn="""
    params = {
        "pa": vpa,
        "pn": payee_name[:50],
        "am": f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
        "cu": "INR",
        "tn": note[:50],
    }
    return "upi://pay?" + "&".join(f"{k}={quote(v, safe='@.-_')}" for k, v in params.items())


def qr_svg(data: str) -> str:
    """Inline SVG (no XML declaration) so the pay page has no external image dependency."""
    return segno.make(data, error="m").svg_inline(scale=6, border=2)
