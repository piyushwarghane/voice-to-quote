import asyncio
import hashlib
import hmac
import html
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import aliases
from app.config import settings
from app.dashboard_api import check_profile
from app.dashboard_api import router as dashboard_router
from app.privacy import privacy_page
from app.register import register_page
from app.site import home_page
from app.web_style import ICON_FILES, document
from app import lifecycle, receipts
from app.conversation import Conversation, Inbound, StatusUpdate, amount_due
from app.db import SessionLocal, init_db
from app.jobs import enqueue
from app.metrics import pilot_metrics
from app.models import Contractor, InboundMessage, Milestone, Quote, RateItem, ReceiptVoucher
from app.observability import init_observability
from app.pdf.render import pdf_filename
from app.payments.upi import UPI_LIMIT, over_upi_limit, qr_png, qr_svg, upi_uri, valid_vpa
from app.pipeline.words import inr
from app.ratecard import RateCardError, parse_rate_card_csv
from app.storage import get_storage
from app.worker import WA_INBOUND, WA_STATUS, build_worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
init_observability("web")


def build_conversation() -> Conversation:
    from app.pipeline.llm import ClaudeLLM
    from app.pipeline.stt import transcribe
    from app.whatsapp.client import WhatsAppCloud

    return Conversation(WhatsAppCloud(), ClaudeLLM(), transcribe)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if not hasattr(app.state, "conversation"):
        app.state.conversation = build_conversation()
    app.state.worker = build_worker(app.state.conversation)
    task = asyncio.create_task(app.state.worker.run_forever()) if settings.run_worker_in_app else None
    yield
    if task:
        app.state.worker.stop()
        try:
            await asyncio.wait_for(task, timeout=20)  # let in-flight jobs finish; the rest stay queued
        except asyncio.TimeoutError:
            log.warning("worker still busy at shutdown; unfinished jobs will be re-queued after the lease")


app = FastAPI(title="Voice-to-Quote", lifespan=lifespan)
app.include_router(dashboard_router)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def home():
    return home_page()


@app.get("/privacy", response_class=HTMLResponse)
def privacy():
    return privacy_page()


@app.get("/register", response_class=HTMLResponse)
def register():
    return register_page()


_STATIC = Path(__file__).resolve().parent / "static"


def _icon_route(name: str, media_type: str):
    data = (_STATIC / name).read_bytes()  # tiny; read once at import

    def icon():
        return Response(data, media_type=media_type, headers={"Cache-Control": "public, max-age=604800"})

    app.add_api_route(f"/{name}", icon, methods=["GET"], include_in_schema=False, name=f"icon_{name}")


for _name, _type in ICON_FILES.items():
    _icon_route(_name, _type)


# ---------------- WhatsApp webhook ----------------
@app.get("/webhook", response_class=PlainTextResponse)
def verify_webhook(
    mode: str = Query(alias="hub.mode"),
    token: str = Query(alias="hub.verify_token"),
    challenge: str = Query(alias="hub.challenge"),
):
    if mode == "subscribe" and hmac.compare_digest(token, settings.wa_verify_token):
        return challenge
    raise HTTPException(403, "verification failed")


def _check_signature(body: bytes, signature: str | None) -> None:
    if not settings.wa_app_secret:
        return  # local dev only
    expected = "sha256=" + hmac.new(settings.wa_app_secret.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "bad signature")


def parse_messages(payload: dict) -> list[Inbound]:
    out: list[Inbound] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for m in change.get("value", {}).get("messages", []) or []:
                t = m.get("type")
                base = {"wa_message_id": m["id"], "from_phone": m["from"]}
                if t == "text":
                    out.append(Inbound(kind="text", text=m["text"]["body"], **base))
                elif t in ("audio", "voice"):
                    a = m.get(t, {})
                    out.append(Inbound(kind="audio", media_id=a.get("id"), mime=a.get("mime_type"), **base))
                elif t == "image":
                    i = m["image"]
                    out.append(Inbound(kind="image", media_id=i.get("id"), mime=i.get("mime_type"), text=i.get("caption"), **base))
                elif t == "document":  # paper bills often arrive as PDFs
                    d = m["document"]
                    out.append(Inbound(kind="document", media_id=d.get("id"), mime=d.get("mime_type"),
                                       text=d.get("caption"), **base))
                elif t == "interactive" and m["interactive"].get("type") == "button_reply":
                    out.append(Inbound(kind="button", button_id=m["interactive"]["button_reply"]["id"], **base))
                elif t == "button":
                    out.append(Inbound(kind="button", button_id=m["button"].get("payload"), **base))
                elif t == "contacts":
                    phones = [p for ct in m.get("contacts", []) for p in ct.get("phones", [])]
                    first = next((p.get("wa_id") or p.get("phone") for p in phones if p.get("wa_id") or p.get("phone")), None)
                    out.append(Inbound(kind="contact", text=first, **base))
                else:
                    out.append(Inbound(kind="other", **base))
    return out


def parse_statuses(payload: dict) -> list[StatusUpdate]:
    out: list[StatusUpdate] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for st in change.get("value", {}).get("statuses", []) or []:
                errs = st.get("errors") or []
                err = "; ".join(f"{e.get('code')}: {e.get('title') or e.get('message')}" for e in errs) or None
                out.append(StatusUpdate(st["id"], st.get("status", ""), st.get("recipient_id", ""), err))
    return out


def _accept_message(msg: Inbound) -> bool:
    """Record the message id and queue its job in ONE transaction: a Meta retry hits the unique
    constraint and is dropped, and a crash can't leave a message marked seen but never processed."""
    with SessionLocal() as db:
        db.add(InboundMessage(wa_message_id=msg.wa_message_id, from_phone=msg.from_phone, kind=msg.kind))
        enqueue(db, WA_INBOUND, asdict(msg), key=msg.from_phone)
        try:
            db.commit()
            return True
        except IntegrityError:
            return False


def _accept_status(st: StatusUpdate) -> None:
    with SessionLocal() as db:  # idempotent handler (statuses only move forward), so no de-dupe row
        enqueue(db, WA_STATUS, asdict(st), key=f"st:{st.wa_message_id}"[:64])
        db.commit()


@app.post("/webhook")
async def receive_webhook(request: Request, x_hub_signature_256: str | None = Header(default=None)):
    body = await request.body()
    _check_signature(body, x_hub_signature_256)
    payload = json.loads(body or b"{}")
    queued = 0
    for msg in parse_messages(payload):
        queued += await asyncio.to_thread(_accept_message, msg)
    for st in parse_statuses(payload):
        await asyncio.to_thread(_accept_status, st)
        queued += 1
    if queued and hasattr(request.app.state, "worker"):
        request.app.state.worker.wake()
    return {"ok": True}  # must answer fast; the work runs in the job worker


# ---------------- Customer-facing pages (linked from the quote_sent template) ----------------
def _quote_by_token(db, token: str) -> tuple[Quote, Contractor]:
    q = db.scalar(select(Quote).where(Quote.public_token == token)) if token else None
    if q is None or q.status in ("cancelled", "awaiting_confirm", "draft"):
        raise HTTPException(404, "not found")
    return q, db.get(Contractor, q.contractor_id)


PAY_CSS = """
body{background:var(--frame)}
.pay{max-width:440px;margin:0 auto;padding:20px 16px 40px;text-align:center}
.pay .card{background:var(--bg);border-radius:16px;padding:32px 24px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.pay .card:before{content:"";position:absolute;inset:0 0 auto 0;height:180px;pointer-events:none;
background:linear-gradient(180deg,rgba(30,215,96,.25),transparent)}
.pay .card>*{position:relative}
.pay h1{font-size:26px;font-weight:800}
.amt{font-size:48px;font-weight:900;letter-spacing:-.03em;margin:18px 0 2px;font-variant-numeric:tabular-nums}
.paid{font-size:20px;font-weight:800;color:var(--ink);margin:20px 0 6px}
.pay a.btn{display:flex;width:100%;margin:22px 0 14px;padding:16px;font-size:15px}
.pay a.btn.line{margin:12px 0 6px;padding:13px}
.step{font-size:14px;margin:20px 0 14px}
.vpa{margin:6px 0 4px}
.copy{font:inherit;font-size:13px;font-weight:700;padding:4px 12px;border-radius:999px;border:1px solid var(--muted);background:transparent;color:var(--fg);cursor:pointer}
.small{font-size:12px}
.qr{display:inline-block;background:#fff;border-radius:12px;padding:10px;line-height:0}
.qr svg{width:200px;height:200px}
code{background:var(--surface-2);padding:2px 8px;border-radius:999px;font-size:13px}
.pay .pdf{color:var(--ink);font-weight:700}
.closed{font-size:18px;font-weight:800;margin:22px 0 6px}
.limit{background:var(--warn-bg);color:var(--warn);border-radius:12px;padding:12px 14px;margin:20px 0 0;font-size:14px;font-weight:600;text-align:left}
details.decline{margin-top:22px;text-align:left;border-top:1px solid var(--line);padding-top:14px}
details.decline summary{cursor:pointer;text-align:center;color:var(--muted);font-size:14px;font-weight:700;list-style:none}
details.decline summary::-webkit-details-marker{display:none}
details.decline form{display:grid;gap:10px;margin-top:14px}
details.decline select{font:inherit;padding:12px 14px;border-radius:999px;border:1px solid var(--line);background:var(--surface-2);color:var(--fg)}
details.decline button{font:inherit;font-weight:700;padding:12px;border-radius:999px;border:1px solid var(--muted);background:transparent;color:var(--fg);cursor:pointer}
.by{margin-top:18px;font-size:12px}
.by a{color:var(--muted);text-decoration:none;font-weight:700}
"""

PAY_BODY = """<main class="pay"><div class="card">
<h1>{biz}</h1><div class="muted">{noun} {number}</div>
<div class="amt">₹{amount}</div><div class="muted">{label}</div>
{pay}
<p class="muted"><a class="pdf" href="{pdf}">Download {noun_lower} PDF</a></p>
</div><p class="by"><a href="/">Sent with Mannchaha</a></p></main>"""


DECLINE_FORM = """<details class="decline"><summary>Not interested?</summary>
<form method="post" action="/pay/{token}/decline">
<select name="reason" aria-label="Reason (optional)">
<option value="">Reason (optional)</option><option>Price is too high</option><option>Chose another contractor</option>
<option>Work postponed</option><option>Other</option></select>
<button type="submit">Tell {biz} I'm not interested</button></form></details>"""


@app.post("/pay/{token}/decline")
async def pay_decline(request: Request, token: str, reason: str = Form("")):
    """The customer declines from the pay page: the quote becomes rejected and the contractor is told."""
    if not await request.app.state.conversation.customer_declined(token, reason):
        raise HTTPException(404, "not found")
    return RedirectResponse(f"/pay/{token}", status_code=303)


@app.get("/pay/{token}", response_class=HTMLResponse)
def pay_page(token: str):
    with SessionLocal() as db:
        q, c = _quote_by_token(db, token)
        if lifecycle.expire_if_due(q):  # past its date, though the expiry job hasn't run yet
            db.commit()
        invoice = q.kind == "invoice"
        noun = "Invoice" if invoice else "Quotation"
        # An invoice is paid in full; a quotation asks for its first milestone (the advance).
        amount, label, paid = amount_due(db, q, c)
        biz = html.escape(c.business_name)
        if q.status == "rejected":
            label = "Closed"
            note = "You told us you are not interested." if q.rejected_by == "customer" else "This quotation has been closed."
            pay = (f'<p class="closed">{note}</p><p class="muted">Changed your mind? Message {biz} on WhatsApp at '
                   f'+{c.wa_phone}.</p>')
        elif q.status == "expired":
            label = "Expired"
            pay = (f'<p class="closed">⌛ This quotation has expired.</p><p class="muted">It was valid for '
                   f'{settings.quote_valid_days} days. Message {biz} on WhatsApp at +{c.wa_phone} for a fresh one.</p>')
        elif paid:
            label = "Paid"
            pay = '<p class="paid">✅ Payment received. Thank you!</p>'
            pay += _receipt_links(db, q)
        elif valid_vpa(c.upi_vpa):
            pay_note = _receipt_links(db, q)  # part payments already received
            big = over_upi_limit(amount)  # a fixed amount above the UPI limit is refused by the apps
            uri = _pay_uri(q, c, amount)
            split = (f'<p class="limit">₹{inr(amount).removesuffix(".00")} is more than the ₹{inr(UPI_LIMIT).removesuffix(".00")} UPI limit for one '
                     f'payment. Please pay in parts (for example {_parts(amount)}): type each amount in your UPI app. '
                     f'Every part is counted towards this {noun.lower()}.</p>') if big else ""
            # Many UPI apps decline a payment opened from a web link to a personal UPI ID ("declined for security
            # reasons"), so the QR leads: scan it from another phone, or save it and scan it from the gallery.
            vpa = html.escape(c.upi_vpa)
            pay = (split + '<p class="step">Scan this QR from another phone, or download it and open it in your '
                   'UPI app: <b>Scan → Gallery</b>.</p>'
                   f'<div class="qr">{qr_svg(uri)}</div>'
                   f'<a class="btn green" href="/pay/{html.escape(token)}/qr.png" download="UPI-QR-{html.escape(q.number or "").replace("/", "-")}.png">'
                   'Download QR</a>'
                   '<p class="muted">Or pay to this UPI ID in any app:</p>'
                   f'<p class="vpa"><code>{vpa}</code> <button type="button" class="copy" data-v="{vpa}" '
                   'onclick="navigator.clipboard.writeText(this.dataset.v).then(()=>{this.textContent=\'Copied ✓\'})">'
                   'Copy</button></p>'
                   f'<a class="btn line" href="{html.escape(uri)}">Open UPI app</a>'
                   '<p class="muted small">Some apps block this button for personal UPI IDs. If yours does, use the QR.</p>'
                   + pay_note)
        else:
            pay = f'<p class="muted">Please contact {html.escape(c.business_name)} at +{c.wa_phone} for payment details.</p>'
        if q.kind == "quote" and q.status in lifecycle.OPEN:
            pay += DECLINE_FORM.format(token=html.escape(token), biz=biz)
        body = PAY_BODY.format(
            biz=html.escape(c.business_name), noun=noun, noun_lower=noun.lower(), number=html.escape(q.number or ""), amount=inr(amount).removesuffix(".00"),
            label=html.escape(label), pay=pay, pdf=f"/q/{html.escape(token)}.pdf",
        )
        return document(title=f"Pay {c.business_name}", body=body, extra_css=PAY_CSS)


@app.get("/pay/{token}/qr.png")
def pay_qr_png(token: str):
    """The pay page's QR as a picture to save and scan from the gallery (same link and amount rule as the page)."""
    with SessionLocal() as db:
        q, c = _quote_by_token(db, token)
        amount, _, paid = amount_due(db, q, c)
        if paid or q.status in ("rejected", "expired") or not valid_vpa(c.upi_vpa):
            raise HTTPException(404, "not found")
        uri = _pay_uri(q, c, amount)
    return Response(qr_png(uri), media_type="image/png", headers={"Cache-Control": "no-store"})


def _pay_uri(q: Quote, c: Contractor, amount: Decimal) -> str:
    """UPI link for the amount due; above the UPI limit without an amount (paid in parts)."""
    return upi_uri(c.upi_vpa, c.business_name, None if over_upi_limit(amount) else amount,
                   f"{'Invoice' if q.kind == 'invoice' else 'Quote'} {q.number}")


def _parts(amount: Decimal) -> str:
    """'₹1,00,000 + ₹1,00,000 + ₹29,200': whole ₹1 lakh parts, then the rest."""
    full, rest = divmod(amount, UPI_LIMIT)
    parts = [UPI_LIMIT] * int(full) + ([rest] if rest else [])
    return " + ".join(f"₹{inr(p).removesuffix('.00')}" for p in parts)


def _receipt_links(db, q: Quote) -> str:
    """Download links for the receipt vouchers of what the pay page asks: the quote's first stage, or the
    invoice's stage (one per payment, so a part-paid advance has several)."""
    if q.kind == "invoice":
        ms = db.scalar(select(Milestone).where(Milestone.invoice_id == q.id))
    else:
        ms = db.scalar(select(Milestone).where(Milestone.quote_id == q.id).order_by(Milestone.seq).limit(1))
    return "".join(f'<a class="btn" href="/r/{html.escape(rv.public_token)}.pdf">Download receipt {html.escape(rv.number)}</a>'
                   for rv in (receipts.for_milestone(db, ms.id) if ms else []))


@app.get("/r/{token}.pdf")
async def receipt_pdf(token: str):
    with SessionLocal() as db:
        rv = db.scalar(select(ReceiptVoucher).where(ReceiptVoucher.public_token == token)) if token else None
        if rv is None:
            raise HTTPException(404, "not found")
        data = await receipts.load_pdf(get_storage(), db, rv)
        filename = receipts.pdf_filename(rv)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "private"})


@app.get("/q/{token}.pdf")
async def quote_pdf(token: str):
    with SessionLocal() as db:
        q, _ = _quote_by_token(db, token)
        key, filename = q.pdf_key, pdf_filename(q.number or "quote", q.kind)
    try:
        data = await get_storage().get(key) if key else None
    except FileNotFoundError:
        data = None
    if data is None:
        raise HTTPException(404, "not found")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "private"})


# ---------------- Admin (onboarding pilot contractors, pilot metrics) ----------------
def require_admin(x_admin_token: str = Header()):
    if not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(401, "bad admin token")


class ContractorIn(BaseModel):
    wa_phone: str
    business_name: str
    owner_name: str = ""
    address: str = ""
    gstin: str | None = None
    state_code: str = "27"
    gst_scheme: str = "regular"
    upi_vpa: str | None = None
    language: str = "hinglish"
    advance_percent: Decimal | None = None  # e.g. 40 -> the pay page asks for 40% of the total
    # Payment schedule, e.g. [{"name": "Advance", "percent": 40}, {"name": "Carcass", "percent": 40,
    # "aliases": ["material"]}, {"name": "Handover", "percent": 20}]. Null = advance_percent + balance.
    milestones: list[dict] | None = None


@app.post("/admin/contractors", dependencies=[Depends(require_admin)])
def upsert_contractor(body: ContractorIn):
    data = check_profile(body, require_gstin=False)
    phone = body.wa_phone.lstrip("+").replace(" ", "")
    with SessionLocal() as db:
        c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone)) or Contractor(wa_phone=phone)
        for k, v in data.items():
            if k != "wa_phone":
                setattr(c, k, v)
        db.add(c)
        db.commit()
        return {"id": c.id, "wa_phone": c.wa_phone}


@app.put("/admin/contractors/{phone}/rate-card", dependencies=[Depends(require_admin)])
async def replace_rate_card(phone: str, file: UploadFile):
    text = (await file.read()).decode("utf-8")
    with SessionLocal() as db:
        c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone.lstrip("+")))
        if c is None:
            raise HTTPException(404, "contractor not found")
        try:
            items = parse_rate_card_csv(text, c.id)
        except RateCardError as e:
            raise HTTPException(422, str(e)) from None
        c.rate_items.clear()
        c.rate_items.extend(items)
        db.flush()
        aliases.request_fill(db, c.id)
        db.commit()
        return {"items": len(items)}


@app.get("/admin/contractors/{phone}/rate-card", dependencies=[Depends(require_admin)])
def get_rate_card(phone: str):
    with SessionLocal() as db:
        c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone.lstrip("+")))
        if c is None:
            raise HTTPException(404, "contractor not found")
        rows = db.scalars(select(RateItem).where(RateItem.contractor_id == c.id)).all()
        return [
            {"name": r.name, "aliases": r.alias_list(), "auto_aliases": r.auto_alias_list(), "uom": r.uom, "rate": str(r.rate),
             "hsn_sac": r.hsn_sac, "gst_rate": str(r.gst_rate)}
            for r in rows
        ]


@app.get("/admin/metrics", dependencies=[Depends(require_admin)])
def admin_metrics():
    """Pilot metrics for every contractor (plan §9): time to send, corrections, accept rate, days to advance."""
    with SessionLocal() as db:
        return pilot_metrics(db)
