"""UPI deep link + QR for paying the contractor's own VPA directly (zero fees, no KYC on our side).

WhatsApp URL buttons can't open `upi://`, so the template button points at our https /pay/{token}
page, which shows an "open UPI app" link and a QR (whatsapp-cloud-api skill).
"""

import io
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


# Most banks and UPI apps cap an ordinary UPI payment at ₹1 lakh. Above it a fixed-amount link or QR is
# refused, so the pay page leaves the amount out and the customer pays in parts (part payments are matched).
UPI_LIMIT = Decimal("100000")


def over_upi_limit(amount: Decimal) -> bool:
    return amount > UPI_LIMIT


def upi_uri(vpa: str, payee_name: str, amount: Decimal | None, note: str) -> str:
    """NPCI UPI linking spec: upi://pay?pa=&pn=&am=&cu=INR&tn=. amount=None leaves it for the payer to type."""
    params = {"pa": vpa, "pn": payee_name[:50]}
    if amount is not None:
        params["am"] = f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
    params |= {"cu": "INR", "tn": note[:50]}
    return "upi://pay?" + "&".join(f"{k}={quote(v, safe='@.-_')}" for k, v in params.items())


def qr_png(data: str) -> bytes:
    """The same QR as a PNG (segno writes PNG itself), for customers who save it and scan it from the gallery."""
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="png", scale=12, border=4)
    return buf.getvalue()


def qr_svg(data: str) -> str:
    """Inline SVG (no XML declaration) so the pay page has no external image dependency."""
    return segno.make(data, error="m").svg_inline(scale=6, border=2, omitsize=True)  # viewBox: the CSS size scales it, never crops
