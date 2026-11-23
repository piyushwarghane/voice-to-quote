import hashlib
import hmac
import json
import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.conversation import Conversation, Inbound
from app.db import SessionLocal, init_db
from app.models import Contractor, InboundMessage, RateItem
from app.ratecard import RateCardError, parse_rate_card_csv

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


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
    yield


app = FastAPI(title="Voice-to-Quote", lifespan=lifespan)


@app.get("/health")
def health():
    return {"ok": True}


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
                elif t == "interactive" and m["interactive"].get("type") == "button_reply":
                    out.append(Inbound(kind="button", button_id=m["interactive"]["button_reply"]["id"], **base))
                elif t == "button":
                    out.append(Inbound(kind="button", button_id=m["button"].get("payload"), **base))
                else:
                    out.append(Inbound(kind="other", **base))
    return out


def _first_time(msg: Inbound) -> bool:
    with SessionLocal() as db:
        db.add(InboundMessage(wa_message_id=msg.wa_message_id, from_phone=msg.from_phone, kind=msg.kind))
        try:
            db.commit()
            return True
        except IntegrityError:
            return False


@app.post("/webhook")
async def receive_webhook(
    request: Request, background: BackgroundTasks, x_hub_signature_256: str | None = Header(default=None)
):
    body = await request.body()
    _check_signature(body, x_hub_signature_256)
    payload = json.loads(body or b"{}")
    conversation: Conversation = request.app.state.conversation
    for msg in parse_messages(payload):
        if _first_time(msg):  # Meta retries webhooks; process each message once
            background.add_task(conversation.handle, msg)
    return {"ok": True}  # must answer fast; the work runs after the response


# ---------------- Admin (onboarding until the dashboard exists) ----------------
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


@app.post("/admin/contractors", dependencies=[Depends(require_admin)])
def upsert_contractor(body: ContractorIn):
    if body.gst_scheme not in ("regular", "composition", "unregistered"):
        raise HTTPException(422, "gst_scheme must be regular | composition | unregistered")
    phone = body.wa_phone.lstrip("+").replace(" ", "")
    with SessionLocal() as db:
        c = db.scalar(select(Contractor).where(Contractor.wa_phone == phone)) or Contractor(wa_phone=phone)
        for k, v in body.model_dump(exclude={"wa_phone"}).items():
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
            {"name": r.name, "aliases": r.alias_list(), "uom": r.uom, "rate": str(r.rate),
             "hsn_sac": r.hsn_sac, "gst_rate": str(r.gst_rate)}
            for r in rows
        ]
