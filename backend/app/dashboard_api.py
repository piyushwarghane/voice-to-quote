"""JSON API for the contractor dashboard (Phase 5, `dashboard/` Next.js app). Mounted at /api.

Every route except login is scoped to the logged-in contractor (session cookie, app.auth). The dashboard
is for looking things up and for bulk edits (rate card, settings, marking payments received). It never
sends anything to a customer: confirming and sending stay on WhatsApp behind the contractor's ✅ tap.
"""

import csv
import io
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import aliases as alias_gen, auth, ledger, lifecycle, receipts
from app.config import settings
from app.db import SessionLocal
from app.metrics import contractor_metrics
from app.models import Contractor, Milestone, OutboundMessage, Payment, Quote, RateItem, ReceiptVoucher
from app.payments.upi import valid_vpa
from app.pdf.render import pdf_filename
from app.pipeline.bill import clean_gstin, valid_gstin
from app.pipeline.followups import ScheduleError, parse_schedule
from app.pipeline.gst import compute_totals
from app.pipeline.phone import normalize_in_phone
from app.pipeline.states import STATES, state_name
from app.ratecard import RateCardError, parse_rate_card_csv
from app.storage import get_storage

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

UOMS = ("sqft", "sqm", "rft", "rmt", "nos", "point", "kw", "kg", "lumpsum")
SCHEMES = ("regular", "composition", "unregistered")
MAX_RATE_ROWS = 2000


def _iso(dt: datetime | None) -> str | None:
    """Always with an offset: SQLite hands back naive datetimes (stored as UTC), and a browser would
    read a bare timestamp as local time."""
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def _money(x) -> str | None:
    return None if x is None else str(Decimal(str(x)).quantize(Decimal("0.01")))


def _db_contractor(db: Session, cid: int) -> Contractor:
    c = db.get(Contractor, cid)
    if c is None:
        raise HTTPException(401, "not logged in")
    return c


# ---------------- login ----------------
class CodeRequest(BaseModel):
    phone: str


class CodeVerify(BaseModel):
    phone: str
    code: str = Field(min_length=4, max_length=10)


def _phone(raw: str) -> str:
    phone = normalize_in_phone(raw)
    if phone is None:
        raise HTTPException(422, "Enter a 10-digit Indian mobile number.")
    return phone


@router.post("/auth/request-code")
async def request_code(body: CodeRequest, request: Request):
    phone = _phone(body.phone)
    wa = request.app.state.conversation.wa
    with SessionLocal() as db:
        try:
            await auth.request_code(db, wa, phone)
        except auth.AuthError as e:
            raise HTTPException(e.status, e.detail) from None
        except Exception:
            log.exception("could not send login code")
            raise HTTPException(502, "Could not send the code on WhatsApp. Try again in a minute.") from None
    # Same answer whether or not the number is registered
    return {"ok": True, "phone": phone, "message": "If this number is registered, a code was sent on WhatsApp."}


@router.post("/auth/verify")
def verify(body: CodeVerify, response: Response):
    phone = _phone(body.phone)
    with SessionLocal() as db:
        try:
            token = auth.verify_code(db, phone, body.code)
        except auth.AuthError as e:
            raise HTTPException(e.status, e.detail) from None
    response.set_cookie(auth.COOKIE, token, max_age=settings.session_days * 86400, httponly=True,
                        secure=auth.cookie_secure(), samesite="lax", path="/")
    return {"ok": True}


@router.post("/auth/logout")
def logout(response: Response, vq_session: str | None = Cookie(default=None)):
    with SessionLocal() as db:
        auth.logout(db, vq_session)
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        return {"id": c.id, "wa_phone": c.wa_phone, "business_name": c.business_name, "owner_name": c.owner_name,
                "rate_items": len(c.rate_items), "has_upi": bool(c.upi_vpa)}


# ---------------- settings ----------------
class ProfileIn(BaseModel):
    business_name: str = Field(min_length=1, max_length=200)
    owner_name: str = ""
    address: str = ""
    gstin: str | None = None
    state_code: str = "27"
    gst_scheme: str = "regular"
    upi_vpa: str | None = None
    language: str = "hinglish"
    advance_percent: Decimal | None = None
    milestones: list[dict] | None = None


def check_profile(body, require_gstin: bool = True) -> dict:
    """Shared by the dashboard and the admin API (which may onboard a regular-scheme contractor before
    their GSTIN is known: require_gstin=False). Returns cleaned fields or raises HTTPException(422)."""
    data = body.model_dump()
    if data["gst_scheme"] not in SCHEMES:
        raise HTTPException(422, "gst_scheme must be regular | composition | unregistered")
    if data["state_code"] not in STATES:
        raise HTTPException(422, "state_code must be a GST state code, e.g. 27 for Maharashtra")
    data["upi_vpa"] = (data["upi_vpa"] or "").strip() or None
    if data["upi_vpa"] and not valid_vpa(data["upi_vpa"]):
        raise HTTPException(422, "upi_vpa looks invalid (expected name@bank)")
    if data["gstin"] is not None:
        data["gstin"] = clean_gstin(data["gstin"]) or None
        if data["gstin"] and not valid_gstin(data["gstin"]):
            raise HTTPException(422, "GSTIN looks invalid (15 characters, e.g. 27ABCDE1234F1Z5)")
        if data["gstin"] and data["gstin"][:2] != data["state_code"]:
            raise HTTPException(422, "GSTIN's first two digits must match the state code")
    if require_gstin and data["gst_scheme"] == "regular" and not data["gstin"]:
        raise HTTPException(422, "A regular GST scheme needs a GSTIN (or pick composition / unregistered)")
    if data["advance_percent"] is not None and not (0 < data["advance_percent"] < 100):
        raise HTTPException(422, "advance_percent must be between 0 and 100")
    if data["milestones"] is not None:
        try:
            data["milestones"] = parse_schedule(data["milestones"]) if data["milestones"] else None
        except ScheduleError as e:
            raise HTTPException(422, f"milestones: {e}") from None
    return data


def _profile(c: Contractor) -> dict:
    return {
        "wa_phone": c.wa_phone, "business_name": c.business_name, "owner_name": c.owner_name, "address": c.address,
        "gstin": c.gstin, "state_code": c.state_code, "state_name": state_name(c.state_code), "gst_scheme": c.gst_scheme,
        "upi_vpa": c.upi_vpa, "language": c.language,
        "advance_percent": None if c.advance_percent is None else f"{c.advance_percent.normalize():f}",
        "milestones": c.milestones,
    }


@router.get("/settings")
def get_settings(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        return {**_profile(_db_contractor(db, cid)),
                "states": [{"code": k, "name": v} for k, v in sorted(STATES.items(), key=lambda kv: kv[1])]}


@router.put("/settings")
def put_settings(body: ProfileIn, cid: int = Depends(auth.current_contractor_id)):
    data = check_profile(body)
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        for k, v in data.items():
            setattr(c, k, v)
        db.commit()
        return _profile(c)


# ---------------- rate card ----------------
class RateRowIn(BaseModel):
    id: int | None = None
    name: str = ""
    aliases: list[str] = []
    # The suggested aliases the contractor kept (a subset of what GET returned); None = leave them as they are.
    auto_aliases: list[str] | None = None
    category: str = ""
    uom: str = ""
    rate: str = ""
    hsn_sac: str = ""
    gst_rate: str = ""


class RateCardIn(BaseModel):
    items: list[RateRowIn]


def _row_out(r: RateItem) -> dict:
    return {"id": r.id, "name": r.name, "aliases": r.alias_list(), "auto_aliases": r.auto_alias_list(),
            "category": r.category, "uom": r.uom,
            "rate": _money(r.rate), "hsn_sac": r.hsn_sac, "gst_rate": f"{Decimal(r.gst_rate).normalize():f}"}


def _num(raw: str) -> Decimal | None:
    try:
        d = Decimal(str(raw).replace(",", "").strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def validate_rows(rows: list[RateRowIn]) -> tuple[list[dict], list[dict]]:
    """Returns (clean rows, errors). Errors are {row, field, message} with 0-based row numbers."""
    clean, errors = [], []
    seen: dict[tuple[str, str], int] = {}
    for i, r in enumerate(rows):
        def err(field: str, msg: str):
            errors.append({"row": i, "field": field, "message": msg})
        name = r.name.strip()
        uom = r.uom.strip().lower()
        rate, gst = _num(r.rate), _num(r.gst_rate if r.gst_rate != "" else "18")
        if not name:
            err("name", "Name is required")
        elif len(name) > 200:
            err("name", "At most 200 characters")
        if uom not in UOMS:
            err("uom", f"Unit must be one of: {', '.join(UOMS)}")
        if rate is None or rate < 0:
            err("rate", "Rate must be a number (before GST)")
        elif rate != rate.quantize(Decimal("0.01")) or rate >= Decimal("1e10"):
            err("rate", "At most 2 decimals")
        if gst is None or not (0 <= gst <= 100):
            err("gst_rate", "GST % must be between 0 and 100")
        if len(r.hsn_sac.strip()) > 10:
            err("hsn_sac", "At most 10 characters")
        key = (name.lower(), uom)
        if name and key in seen:
            err("name", f"Same item and unit as row {seen[key] + 1}")
        seen.setdefault(key, i)
        aliases = [a.strip() for a in r.aliases if a.strip() and "|" not in a]
        if any("|" in a for a in r.aliases):
            err("aliases", "Aliases can't contain '|'")
        clean.append({"id": r.id, "name": name, "aliases": "|".join(aliases), "auto_aliases": r.auto_aliases,
                      "category": r.category.strip()[:100],
                      "uom": uom, "rate": rate, "hsn_sac": r.hsn_sac.strip(), "gst_rate": gst})
    return clean, errors


@router.get("/rate-card")
def get_rate_card(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        rows = db.scalars(select(RateItem).where(RateItem.contractor_id == cid).order_by(RateItem.category, RateItem.name))
        return {"items": [_row_out(r) for r in rows], "uoms": list(UOMS)}


@router.put("/rate-card")
def put_rate_card(body: RateCardIn, cid: int = Depends(auth.current_contractor_id)):
    """Save the whole card. Rows with an id are updated in place (drafts keep pointing at them), rows
    without one are added, and the contractor's rows missing from the list are deleted."""
    if len(body.items) > MAX_RATE_ROWS:
        raise HTTPException(422, f"At most {MAX_RATE_ROWS} rows")
    clean, errors = validate_rows(body.items)
    if errors:
        return JSONResponse({"detail": "Fix the highlighted rows", "errors": errors}, status_code=422)
    with SessionLocal() as db:
        existing = {r.id: r for r in db.scalars(select(RateItem).where(RateItem.contractor_id == cid))}
        keep: set[int] = set()
        for row in clean:
            rid = row.pop("id")
            kept_auto = row.pop("auto_aliases")
            r = existing.get(rid) if rid is not None else None
            if r is None:
                r = RateItem(contractor_id=cid)
                db.add(r)
            else:
                keep.add(rid)
            renamed = r.name != row["name"]
            for k, v in row.items():
                setattr(r, k, v)
            if r.id is None or renamed:
                r.auto_aliases = None  # new or renamed: suggest names again
            elif kept_auto is not None and r.auto_aliases is not None:
                # Only removal is possible: keep the suggestions the contractor left in place.
                keep_set = {alias_gen.normalize(a) for a in kept_auto}
                r.auto_aliases = "|".join(a for a in r.auto_alias_list() if alias_gen.normalize(a) in keep_set)
        for rid, r in existing.items():
            if rid not in keep:
                db.delete(r)
        db.flush()
        alias_gen.request_fill(db, cid)
        db.commit()
        rows = db.scalars(select(RateItem).where(RateItem.contractor_id == cid).order_by(RateItem.category, RateItem.name))
        return {"items": [_row_out(r) for r in rows], "uoms": list(UOMS)}


@router.post("/rate-card/parse-csv")
async def parse_csv(file: UploadFile, cid: int = Depends(auth.current_contractor_id)):
    """CSV -> rows for the editor to review. Nothing is saved until the contractor presses Save."""
    raw = await file.read()
    if len(raw) > 1_000_000:
        raise HTTPException(422, "CSV is too big (1 MB max)")
    try:
        items = parse_rate_card_csv(raw.decode("utf-8-sig"), cid)
    except UnicodeDecodeError:
        raise HTTPException(422, "Save the CSV as UTF-8") from None
    except RateCardError as e:
        raise HTTPException(422, str(e)) from None
    # No auto_aliases: merged rows keep their existing suggestions (omitted = unchanged on save)
    return {"items": [{k: v for k, v in {**_row_out(r), "id": None}.items() if k != "auto_aliases"} for r in items]}


@router.get("/rate-card.csv")
def rate_card_csv(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        rows = db.scalars(select(RateItem).where(RateItem.contractor_id == cid).order_by(RateItem.category, RateItem.name))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["name", "aliases", "category", "uom", "rate", "hsn_sac", "gst_rate"])
        for r in rows:
            o = _row_out(r)
            w.writerow([o["name"], "|".join(o["aliases"]), o["category"], o["uom"], o["rate"], o["hsn_sac"], o["gst_rate"]])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="rate-card.csv"'})


# ---------------- quotes & invoices ----------------
def _total(q: Quote, c: Contractor) -> Decimal | None:
    if q.grand_total is not None:
        return q.grand_total
    if any(ln.get("amount") is not None for ln in q.lines or []):  # drafts: what the read-back shows
        return compute_totals(q.lines, c.state_code, q.site_state_code, "estimate" if q.kind == "estimate" else c.gst_scheme).grand_total
    return None


def _quote_row(q: Quote, c: Contractor) -> dict:
    return {"id": q.id, "kind": q.kind, "number": q.number, "status": q.status, "customer_name": q.customer_name,
            "customer_phone": q.customer_phone, "site_address": q.site_address, "total": _money(_total(q, c)),
            "open_questions": len(q.questions or []), "created_at": _iso(q.created_at), "sent_at": _iso(q.sent_at),
            "accepted_at": _iso(q.accepted_at), "paid_at": _iso(q.paid_at)}


@router.get("/quotes")
def list_quotes(kind: str | None = None, status: str | None = None, q: str | None = None,
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        stmt = select(Quote).where(Quote.contractor_id == cid, Quote.status != "draft")
        if kind in ("quote", "invoice", "estimate"):
            stmt = stmt.where(Quote.kind == kind)
        if status == "open":  # still with the customer
            stmt = stmt.where(Quote.status.in_(("sent", "viewed")))
        elif status:
            stmt = stmt.where(Quote.status == status)
        if q and q.strip():
            like = f"%{q.strip()}%"
            digits = "".join(ch for ch in q if ch.isdigit())
            conds = [Quote.customer_name.ilike(like), Quote.number.ilike(like), Quote.site_address.ilike(like)]
            if len(digits) >= 4:
                conds.append(Quote.customer_phone.like(f"%{digits}%"))
            stmt = stmt.where(or_(*conds))
        rows = db.scalars(stmt.order_by(Quote.created_at.desc(), Quote.id.desc()).offset(offset).limit(limit + 1)).all()
        return {"items": [_quote_row(r, c) for r in rows[:limit]], "has_more": len(rows) > limit}


def _owned_quote(db: Session, cid: int, qid: int) -> Quote:
    q = db.get(Quote, qid)
    if q is None or q.contractor_id != cid or q.status == "draft":
        raise HTTPException(404, "not found")
    return q


def _milestone_out(db: Session, m: Milestone) -> dict:
    inv = db.get(Quote, m.invoice_id) if m.invoice_id else None
    rvs = receipts.for_milestone(db, m.id)
    return {"id": m.id, "seq": m.seq, "name": m.name, "percent": f"{Decimal(m.percent).normalize():f}",
            "amount": _money(m.amount), "status": m.status, "paid_at": _iso(m.paid_at),
            "invoice": {"id": inv.id, "number": inv.number, "status": inv.status} if inv else None,
            "received": _money(ledger.milestone_target(db, m)[0] - ledger.milestone_remaining(db, m)),
            "receipts": [{"id": rv.id, "number": rv.number, "amount": _money(rv.amount),
                          "received_at": _iso(rv.received_at)} for rv in rvs]}


@router.get("/quotes/{qid}")
def get_quote(qid: int, cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        q = _owned_quote(db, cid, qid)
        t = compute_totals(q.lines or [], c.state_code, q.site_state_code, "estimate" if q.kind == "estimate" else c.gst_scheme)
        parent = None
        if q.kind == "invoice" and (ms := db.scalar(select(Milestone).where(Milestone.invoice_id == q.id))):
            pq = db.get(Quote, ms.quote_id)
            parent = {"quote_id": pq.id, "number": pq.number, "milestone": ms.name,
                      "percent": f"{Decimal(ms.percent).normalize():f}"}
        messages = db.scalars(select(OutboundMessage).where(OutboundMessage.quote_id == q.id).order_by(OutboundMessage.id))
        live = q.public_token and q.status not in ("awaiting_confirm", "cancelled", "draft")
        base = settings.public_base_url.rstrip("/")
        return {
            **_quote_row(q, c),
            "customer_gstin": q.customer_gstin, "site_state": state_name(q.site_state_code),
            "transcript": q.transcript, "questions": q.questions or [], "readbacks": q.readbacks,
            "lines": [{k: ln.get(k) for k in ("description", "hsn_sac", "qty", "uom", "rate", "gst_rate", "amount",
                                               "problem", "source_text")} for ln in q.lines or []],
            "totals": {"doc_type": t.doc_type, "inter_state": t.inter_state, "subtotal": _money(t.subtotal),
                       "cgst": _money(t.cgst), "sgst": _money(t.sgst), "igst": _money(t.igst),
                       "round_off": _money(t.round_off), "grand_total": _money(t.grand_total)},
            "milestones": [_milestone_out(db, m) for m in ledger.milestones_of(db, q.id)],
            "parent": parent,
            "messages": [{"template": m.template, "status": m.status, "error": m.error, "to_phone": m.to_phone,
                          "created_at": _iso(m.created_at), "updated_at": _iso(m.updated_at)} for m in messages],
            "viewed_at": _iso(q.viewed_at),
            "expires_at": _iso(lifecycle.expiry_of(q)) if q.kind == "quote" else None,
            "expired_at": _iso(q.expired_at),
            "rejected_at": _iso(q.rejected_at), "rejected_by": q.rejected_by, "reject_reason": q.reject_reason,
            "can_reject": q.kind == "quote" and q.status in lifecycle.REJECTABLE,
            "can_renew": q.kind == "quote" and q.status in lifecycle.RENEWABLE,
            "has_pdf": bool(q.pdf_key),
            "pay_url": f"{base}/pay/{q.public_token}" if live else None,
        }


@router.post("/quotes/{qid}/reject")
def reject_quote(qid: int, cid: int = Depends(auth.current_contractor_id)):
    """Mark a sent quote as lost (the customer said no). Reminders stop. Nothing is sent to the customer."""
    with SessionLocal() as db:
        q = _owned_quote(db, cid, qid)
        try:
            lifecycle.reject(q, by="contractor")
        except lifecycle.LifecycleError as e:
            raise HTTPException(409, e.message) from None
        db.commit()
        return {"ok": True, "status": q.status}


@router.post("/quotes/{qid}/renew")
def renew_quote(qid: int, cid: int = Depends(auth.current_contractor_id)):
    """Reopen an expired or rejected quote for QUOTE_VALID_DAYS more: the customer's existing WhatsApp
    message (Accept button, pay link) works again. Nothing is sent to the customer."""
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        q = _owned_quote(db, cid, qid)
        try:
            lifecycle.renew(db, c, q)
        except lifecycle.LifecycleError as e:
            raise HTTPException(409, e.message) from None
        db.commit()
        return {"ok": True, "status": q.status, "expires_at": _iso(q.expires_at)}


@router.get("/receipts/{rid}/pdf")
async def receipt_pdf(rid: int, cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        rv = db.get(ReceiptVoucher, rid)
        if rv is None or rv.contractor_id != cid:
            raise HTTPException(404, "not found")
        data = await receipts.load_pdf(get_storage(), db, rv)
        filename = receipts.pdf_filename(rv)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "private"})


@router.get("/quotes/{qid}/pdf")
async def quote_pdf(qid: int, cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        q = _owned_quote(db, cid, qid)
        key, filename = q.pdf_key, pdf_filename(q.number or "draft", q.kind)
    try:
        data = await get_storage().get(key) if key else None
    except FileNotFoundError:
        data = None
    if data is None:
        raise HTTPException(404, "no PDF yet")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "private"})


# ---------------- customers ----------------
@router.get("/customers")
def customers(cid: int = Depends(auth.current_contractor_id)):
    """Everyone the contractor has quoted or billed, grouped by phone (or name when no phone)."""
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        rows = db.scalars(select(Quote).where(Quote.contractor_id == cid,
                                              Quote.status.not_in(("draft", "awaiting_confirm", "cancelled")))
                          .order_by(Quote.created_at)).all()
        due_by_quote: dict[int, Decimal] = {}
        for d in ledger.payments_due(db, c):
            due_by_quote[d.quote_id] = due_by_quote.get(d.quote_id, Decimal("0")) + d.amount
        people: dict[str, dict] = {}
        for q in rows:
            key = q.customer_phone or f"name:{(q.customer_name or '').strip().lower()}"
            p = people.setdefault(key, {"key": key, "name": None, "phone": q.customer_phone, "quotes": 0,
                                        "invoices": 0, "accepted": 0, "quoted": Decimal("0"), "due": Decimal("0"),
                                        "last_activity": q.created_at, "last_quote_id": q.id})
            p["name"] = q.customer_name or p["name"]
            if q.kind == "quote":
                p["quotes"] += 1
                p["quoted"] += q.grand_total or Decimal("0")
                p["accepted"] += q.status == "accepted"
            else:
                p["invoices"] += 1
            p["due"] += due_by_quote.get(q.id, Decimal("0"))
            latest = max(d for d in (q.created_at, q.sent_at, q.accepted_at, q.paid_at) if d)
            if latest >= p["last_activity"]:
                p["last_activity"], p["last_quote_id"] = latest, q.id
        out = sorted(people.values(), key=lambda p: p["last_activity"], reverse=True)
        return {"items": [{**p, "quoted": _money(p["quoted"]), "due": _money(p["due"]),
                           "last_activity": _iso(p["last_activity"])} for p in out]}


# ---------------- payments ----------------
@router.get("/payments")
def payments(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        dues = ledger.payments_due(db, c)
        upcoming = ledger.upcoming_stages(db, c, dues)
        recent = []
        recorded_ms, recorded_inv = set(), set()
        for p in db.scalars(select(Payment).where(Payment.contractor_id == cid)):  # every payment, part ones too
            q = db.get(Quote, p.quote_id)
            ms = db.get(Milestone, p.milestone_id) if p.milestone_id else None
            inv = db.get(Quote, p.invoice_id) if p.invoice_id else None
            recorded_ms.add(p.milestone_id)
            recorded_inv.add(p.invoice_id)
            label = f"{ms.name} (quote {q.number})" if ms else f"invoice {inv.number if inv else q.number}"
            recent.append({"kind": "milestone" if ms else "invoice", "who": ledger.who(q), "label": label,
                           "amount": _money(p.amount), "paid_at": _iso(p.received_at), "quote_id": q.id,
                           "upi_ref": p.upi_ref})
        # Marked paid before payments were recorded (no rows)
        paid_ms = db.execute(select(Milestone, Quote).join(Quote, Milestone.quote_id == Quote.id)
                             .where(Quote.contractor_id == cid, Milestone.status == "paid")).all()
        ms_invoice_ids = {m.invoice_id for m, _ in paid_ms if m.invoice_id}
        for m, q in paid_ms:
            if m.id not in recorded_ms:
                recent.append({"kind": "milestone", "who": ledger.who(q), "label": f"{m.name} (quote {q.number})",
                               "amount": _money(m.amount), "paid_at": _iso(m.paid_at), "quote_id": q.id, "upi_ref": None})
        for inv in db.scalars(select(Quote).where(Quote.contractor_id == cid, Quote.kind == "invoice",
                                                  Quote.status == "paid")):
            if inv.id not in ms_invoice_ids and inv.id not in recorded_inv:
                recent.append({"kind": "invoice", "who": ledger.who(inv), "label": f"invoice {inv.number}",
                               "amount": _money(inv.grand_total), "paid_at": _iso(inv.paid_at), "quote_id": inv.id,
                               "upi_ref": None})
        recent.sort(key=lambda r: r["paid_at"] or "", reverse=True)
        return {
            "total_due": _money(sum((d.amount for d in dues), Decimal("0"))),
            "dues": [{"kind": d.kind, "ref_id": d.ref_id, "who": d.who, "label": d.label, "amount": _money(d.amount),
                      "total": _money(d.total if d.total is not None else d.amount), "received": _money(d.paid),
                      "quote_id": d.quote_id, "since": _iso(d.since)} for d in dues],
            "upcoming": [{"milestone_id": m.id, "quote_id": q.id, "quote_number": q.number, "who": ledger.who(q),
                          "name": m.name, "percent": f"{Decimal(m.percent).normalize():f}", "amount": _money(m.amount)}
                         for m, q in upcoming],
            "recent_paid": recent[:30],
        }


class PaymentIn(BaseModel):
    amount: str | None = None  # rupees received; empty = everything still due


@router.post("/payments/{kind}/{ref_id}/paid")
def mark_paid(kind: str, ref_id: int, body: PaymentIn | None = None,
              cid: int = Depends(auth.current_contractor_id)):
    """Same as tapping ✅ after "paisa aa gaya" on WhatsApp: records the payment (all that's due, or `amount`
    of it); once fully paid, reminders stop. Nothing is sent to the customer."""
    if kind not in ("invoice", "milestone"):
        raise HTTPException(404, "not found")
    amount = None
    if body and (body.amount or "").strip():
        try:
            amount = Decimal(body.amount.replace(",", "").replace("₹", "").strip())
        except InvalidOperation:
            raise HTTPException(400, "Enter the amount in rupees, e.g. 10000.") from None
    with SessionLocal() as db:
        c = _db_contractor(db, cid)
        try:
            r = ledger.record_payment(db, c, kind, ref_id, amount, source="dashboard")
        except ledger.PaymentError as e:
            if amount is not None and str(e)[:4] in ("Only", "The "):
                raise HTTPException(400, str(e)) from None
            raise HTTPException(409, "This payment is no longer open.") from None
        return {"ok": True, "already_paid": r.already, "receipt": r.receipt.number if r.receipt else None,
                "received": _money(r.amount), "remaining": _money(r.remaining), "completed": r.completed}


# ---------------- home ----------------
@router.get("/stats")
def stats(cid: int = Depends(auth.current_contractor_id)):
    with SessionLocal() as db:
        return contractor_metrics(db, _db_contractor(db, cid))
