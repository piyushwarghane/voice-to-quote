"""End-to-end conversation flow with fake WhatsApp + fake LLM (no network)."""

import asyncio
import hashlib
import hmac
import json
import re
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.conversation import Conversation, Inbound, StatusUpdate
from app.db import SessionLocal
from app.models import Contractor, OutboundMessage, Quote
from app.pipeline.match import match_item
from app.pipeline.pricing import price_extraction
from app.pipeline.schemas import Extraction, ReplyDecision
from app.whatsapp.client import Doc
from tests.conftest import PHONE, dims, item


class FakeWA:
    def __init__(self):
        self.sent: list[tuple[str, object]] = []
        self.log: list[tuple[str, str, object]] = []  # (to, kind, payload)
        self.fail_templates = False
        self.captions: list[str] = []  # of documents, in order
        self.media: dict[str, bytes] = {}  # what download_media returns per media id (same id = same file)

    def _rec(self, to, kind, obj):
        self.sent.append((kind, obj))
        self.log.append((to, kind, obj))

    def to(self, phone):
        return [(k, o) for t, k, o in self.log if t == phone and k != "pdf"]

    async def send_text(self, to, text):
        self._rec(to, "text", text)

    async def send_buttons(self, to, body, buttons, document=None):
        self._rec(to, "buttons", (body, buttons))
        if document is not None:
            assert isinstance(document, Doc)
            self.log.append((to, "pdf", document))

    async def send_document(self, to, doc, caption=""):
        assert isinstance(doc, Doc)
        self.captions.append(caption)
        self._rec(to, "document", doc)

    async def send_image(self, to, doc, caption=""):
        assert isinstance(doc, Doc)
        self.captions.append(caption)
        self._rec(to, "image", doc)

    async def upload_media(self, doc):
        assert isinstance(doc, Doc) and doc.data.startswith(b"%PDF")
        return "media-1"

    async def send_template(self, to, name, language, components):
        if self.fail_templates:
            raise RuntimeError("131026 message undeliverable")
        self._rec(to, "template", (name, components))
        return f"wamid.out-{len(self.log)}"

    async def download_media(self, media_id):
        self.media.setdefault(media_id, b"\xff\xd8fakejpeg-" + str(media_id).encode())
        return self.media[media_id], "image/jpeg"


def window_extraction(count=3, rate_override=None, with_unknown=False, customer_phone=None,
                      site_state=None) -> Extraction:
    items = [item(raw_text="teen khidki dedh by sava meter aluminium", description="Aluminium sliding window",
                  material=None, count=count, dims=dims(1.5, 1.2, "m"), rate_override=rate_override)]
    if with_unknown:
        items.append(item(raw_text="ek jacuzzi", description="Jacuzzi bathtub", count=1))
    return Extraction(customer_name="Mr. Patil", customer_phone=customer_phone, site_address="Baner, Pune",
                      site_state=site_state, items=items, ambiguities=[])


class FakeLLM:
    def __init__(self, extraction: Extraction, replies: list[ReplyDecision] | None = None):
        self.extraction = extraction
        self.replies = replies or []
        self.extract_calls = []
        self.payment = None  # PaymentProof to return from read_payment, or an Exception to raise
        self.sent_payment = None  # SentPayment to return from read_sent_payment (a customer's proof)
        self.sent_payment_calls = []
        self.payment_calls = []

    async def read_payment(self, images):
        self.payment_calls.append(images)
        if isinstance(self.payment, Exception):
            raise self.payment
        return self.payment

    async def read_sent_payment(self, images):
        self.sent_payment_calls.append(images)
        if isinstance(self.sent_payment, Exception):
            raise self.sent_payment
        return self.sent_payment

    async def extract(self, transcript, images, rate_card_names):
        self.extract_calls.append((transcript, images))
        return self.extraction

    async def interpret_reply(self, extraction, lines_summary, questions, reply):
        return self.replies.pop(0)


async def no_stt(path):
    return "teen khidki"


def make(llm):
    wa = FakeWA()
    return wa, Conversation(wa, llm, no_stt)


# ---------- matching / pricing ----------
def test_match_alias_and_reject_unknown(rate_card):
    m = match_item(item(description="khidki"), rate_card, 80)
    assert m.item and m.item.name == "Aluminium sliding window"
    m = match_item(item(description="Jacuzzi bathtub"), rate_card, 80)
    assert m.item is None and m.question


def test_pricing_flags_unknown_never_guesses(rate_card):
    lines, questions = price_extraction(window_extraction(with_unknown=True), rate_card, 80)
    assert lines[0]["amount"] == str(D("58.13") * 450)  # 26158.50
    assert lines[1]["amount"] is None and lines[1]["rate"] is None
    assert len(questions) == 1 and "Jacuzzi" in questions[0]


def test_spoken_price_overrides_rate_card(rate_card):
    lines, _ = price_extraction(window_extraction(rate_override=500), rate_card, 80)
    assert lines[0]["rate"] == "500.00"


# ---------- conversation ----------
async def test_voice_to_confirmed_pdf(contractor):
    llm = FakeLLM(window_extraction(), [ReplyDecision(intent="confirm", updated=None, reply_text=None)])
    wa, convo = make(llm)

    await convo.handle(Inbound("m1", PHONE, "image", media_id="img1", mime="image/jpeg"))
    await convo.handle(Inbound("m2", PHONE, "audio", media_id="aud1", mime="audio/ogg"))

    assert len(llm.extract_calls[0][1]) == 1  # the photo was attached to the voice note
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Mr. Patil" in body and "26,158.50" in body
    assert buttons[0][0].startswith("confirm:")

    await convo.handle(Inbound("m3", PHONE, "text", text="haan sahi hai"))
    kind, pdf = wa.sent[-1]
    assert kind == "document" and pdf.data.startswith(b"%PDF") and pdf.filename == "Quotation-" +         _quote_number().replace("/", "-") + ".pdf"
    with SessionLocal() as db:
        q = db.query(Quote).one()
        assert q.status == "confirmed" and q.number.startswith("Q/") and q.number.endswith("/0001")


async def test_unknown_item_blocks_confirm_until_answered(contractor):
    fixed = window_extraction(with_unknown=True)
    fixed.items[1].rate_override = 85000
    llm = FakeLLM(window_extraction(with_unknown=True), [
        ReplyDecision(intent="confirm", updated=None, reply_text=None),
        ReplyDecision(intent="edit", updated=fixed, reply_text=None),
    ])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki aur ek jacuzzi"))
    assert wa.sent[-1][0] == "text" and "Jacuzzi" in wa.sent[-1][1]  # question, no confirm button

    await convo.handle(Inbound("m2", PHONE, "text", text="ok"))
    assert "Pehle in sawalon" in wa.sent[-1][1]

    await convo.handle(Inbound("m3", PHONE, "text", text="jacuzzi 85000 ka"))
    kind, (body, _) = wa.sent[-1]
    assert kind == "buttons" and "85,000.00" in body


async def test_cancel_button(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    cancel_id = wa.sent[-1][1][1][1][0]
    await convo.handle(Inbound("m2", PHONE, "button", button_id=cancel_id))
    with SessionLocal() as db:
        assert db.query(Quote).one().status == "cancelled"


async def test_greeting_gets_a_hint_not_a_draft(contractor):
    llm = FakeLLM(window_extraction())
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="Hi"))
    kind, body = wa.sent[-1]
    assert kind == "text" and "voice note" in body and "hisaab" in body
    assert llm.extract_calls == []  # Claude is not asked to read "Hi" as a quote
    with SessionLocal() as db:
        assert db.query(Quote).count() == 0


async def test_greeting_with_a_draft_open_goes_to_the_draft(contractor):
    llm = FakeLLM(window_extraction(), [ReplyDecision(intent="other", updated=None, reply_text="Draft dekhiye.")])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    await convo.handle(Inbound("m2", PHONE, "text", text="ok"))
    assert "voice note bhejiye" not in str(wa.sent[-1][1])  # handled as a reply to the read-back
    with SessionLocal() as db:
        assert db.query(Quote).one().status == "awaiting_confirm"


async def test_unregistered_number():
    """An unknown number is offered registration (tests/test_signup.py has the whole flow)."""
    wa, convo = make(FakeLLM(window_extraction()))
    await convo.handle(Inbound("m1", "910000000000", "text", text="hi"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "register" in body and [b for b, _ in buttons] == ["su:yes", "su:no"]


# ---------- Phase 2: sending to the customer ----------
CUST = "919876543210"


async def _confirmed_with_phone(advance=None, upi="test@upi"):
    """Draft with a customer number, then the contractor confirms. Returns (wa, convo, quote_id)."""
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        c.advance_percent, c.upi_vpa = (D(advance) if advance else None), upi
        db.commit()
    llm = FakeLLM(window_extraction(customer_phone="98765 43210"),
                  [ReplyDecision(intent="confirm", updated=None, reply_text=None)])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki, customer 98765 43210"))
    await convo.handle(Inbound("m2", PHONE, "text", text="haan"))
    with SessionLocal() as db:
        return wa, convo, db.query(Quote).one().id


def _only_quote() -> Quote:
    with SessionLocal() as db:
        return db.query(Quote).one()


def _quote_number() -> str:
    with SessionLocal() as db:
        return db.query(Quote).one().number


def _quote(qid) -> Quote:
    with SessionLocal() as db:
        return db.get(Quote, qid)


async def test_confirm_offers_send_and_nothing_reaches_customer_without_tap(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "+919876543210" in body
    assert buttons[0][0] == f"send:{qid}"
    assert wa.log[-1][1] == "pdf" and wa.log[-1][2].data.startswith(b"%PDF")  # PDF rides on the same message
    assert wa.to(CUST) == []  # confirmed is not sent
    q = _quote(qid)
    assert q.status == "confirmed" and q.public_token and q.grand_total == D("30867")

    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    [(kind, (name, comps))] = wa.to(CUST)
    assert kind == "template" and name == "quote_sent"
    q = _quote(qid)
    body = [p["text"] for c in comps if c["type"] == "body" for p in c["parameters"]]
    assert body == ["Mr. Patil", "Test Interiors", q.number, "30,867"]
    payloads = [c["parameters"][0] for c in comps if c["type"] == "button"]
    assert payloads == [{"type": "payload", "payload": f"accept:{q.public_token}"},
                        {"type": "payload", "payload": f"ask:{q.public_token}"},
                        {"type": "text", "text": q.public_token}]
    assert q.status == "sent" and q.sent_at
    assert "bhej diya" in wa.sent[-1][1]
    with SessionLocal() as db:
        assert db.query(OutboundMessage).one().template == "quote_sent"

    await convo.handle(Inbound("m4", PHONE, "button", button_id=f"send:{qid}"))  # double tap
    assert len(wa.to(CUST)) == 1 and "pehle hi" in wa.sent[-1][1]


async def test_customer_accept_pings_contractor_and_gets_advance_link(contractor):
    wa, convo, qid = await _confirmed_with_phone(advance="40")
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    token = _quote(qid).public_token

    await convo.handle(Inbound("c1", CUST, "button", button_id=f"accept:{token}"))
    q = _quote(qid)
    assert q.status == "accepted" and q.accepted_at and q.viewed_at
    kind, reply = wa.to(CUST)[-1]
    assert kind == "text" and "₹12,347" in reply and f"/pay/{token}" in reply  # 40% of 30,867
    assert "accept kar liya" in wa.to(PHONE)[-1][1]

    await convo.handle(Inbound("c2", CUST, "button", button_id=f"accept:{token}"))
    assert "pehle hi accept" in wa.to(CUST)[-1][1]


async def test_accept_from_another_number_is_ignored(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    token = _quote(qid).public_token
    await convo.handle(Inbound("x1", "919000000001", "button", button_id=f"accept:{token}"))
    assert _quote(qid).status == "sent"
    assert "active nahi" in wa.to("919000000001")[-1][1]


async def test_customer_question_and_text_are_relayed(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    token = _quote(qid).public_token
    await convo.handle(Inbound("c1", CUST, "button", button_id=f"ask:{token}"))
    assert "sawal" in wa.to(CUST)[-1][1].lower()
    await convo.handle(Inbound("c2", CUST, "text", text="Window ka colour kaunsa hoga?"))
    relay = wa.to(PHONE)[-1][1]
    assert "Window ka colour" in relay and f"wa.me/{CUST}" in relay
    assert _quote(qid).status == "sent"


@pytest.mark.parametrize("event, template, values", [
    ("accept", "quote_accepted", lambda q: ["Mr. Patil", q.number, "30,867"]),
    ("ask", "customer_message", lambda q: ["Mr. Patil", q.number, CUST]),
    ("text", "customer_message", lambda q: ["Mr. Patil", q.number, CUST]),
    ("failed", "send_failed", lambda q: ["quotation", q.number, CUST]),
])
async def test_contractor_outside_24h_window_gets_fixed_template(contractor, event, template, values):
    from datetime import datetime, timedelta, timezone

    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        db.query(Contractor).one().last_inbound_at = datetime.now(timezone.utc) - timedelta(days=2)
        wamid = db.query(OutboundMessage).one().wa_message_id
        db.commit()
    token = _quote(qid).public_token
    if event == "text":
        await convo.handle(Inbound("c1", CUST, "text", text="Window ka colour\nkaunsa hoga?"))
    elif event == "failed":
        await convo.handle_status(StatusUpdate(wamid, "failed", CUST, "131026: Message undeliverable"))
    else:
        await convo.handle(Inbound("c1", CUST, "button", button_id=f"{event}:{token}"))
    kind, (name, comps) = wa.to(PHONE)[-1]
    assert kind == "template" and name == template
    sent = [p["text"] for p in comps[0]["parameters"]]
    assert sent == values(_quote(qid))
    assert not any("colour" in v for v in sent)  # the customer's own words never go into a template


async def test_view_ping_outside_window_sends_nothing(contractor):
    from datetime import datetime, timedelta, timezone

    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        db.query(Contractor).one().last_inbound_at = datetime.now(timezone.utc) - timedelta(days=2)
        wamid = db.query(OutboundMessage).one().wa_message_id
        db.commit()
    before = len(wa.to(PHONE))
    await convo.handle_status(StatusUpdate(wamid, "read", CUST))
    assert len(wa.to(PHONE)) == before and _quote(qid).status == "viewed"


async def test_statuses_mark_viewed_and_failure_reverts(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        wamid = db.query(OutboundMessage).one().wa_message_id

    await convo.handle_status(StatusUpdate(wamid, "read", CUST))
    await convo.handle_status(StatusUpdate(wamid, "delivered", CUST))  # late, out of order
    q = _quote(qid)
    assert q.status == "viewed" and q.viewed_at
    with SessionLocal() as db:
        assert db.query(OutboundMessage).one().status == "read"

    await convo.handle_status(StatusUpdate(wamid, "failed", CUST, "131026: Message undeliverable"))
    assert "nahi pahuncha" in wa.to(PHONE)[-1][1]
    with SessionLocal() as db:
        assert db.query(OutboundMessage).one().status == "failed"


async def test_failed_delivery_reverts_sent_quote_to_confirmed(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        wamid = db.query(OutboundMessage).one().wa_message_id
    await convo.handle_status(StatusUpdate(wamid, "failed", CUST, "131026: Message undeliverable"))
    assert _quote(qid).status == "confirmed"  # contractor can fix the number and tap send again


async def test_template_send_error_keeps_quote_confirmed(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    wa.fail_templates = True
    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{qid}"))
    assert _quote(qid).status == "confirmed"
    assert "bhej nahi paaya" in wa.sent[-1][1]


async def test_number_after_confirm_then_send(contractor):
    llm = FakeLLM(window_extraction(), [ReplyDecision(intent="confirm", updated=None, reply_text=None)])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    await convo.handle(Inbound("m2", PHONE, "text", text="haan"))
    assert wa.sent[-1][0] == "document"  # no number yet: PDF + ask for the number
    await convo.handle(Inbound("m3", PHONE, "contact", text="919876543210"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and buttons[0][0].startswith("send:") and "+919876543210" in body
    await convo.handle(Inbound("m4", PHONE, "text", text="98765 43210"))  # typed number works too
    assert wa.sent[-1][0] == "buttons"
    assert len(llm.extract_calls) == 1  # neither started a new quote


async def test_site_in_other_state_reads_back_igst(contractor):
    wa, convo = make(FakeLLM(window_extraction(site_state="Goa")))
    await convo.handle(Inbound("m1", PHONE, "text", text="Panaji site, teen khidki"))
    body = wa.sent[-1][1][0]
    assert "IGST (Goa)" in body and "CGST" not in body
    assert _only_quote().site_state_code == "30"


async def test_unknown_site_state_is_a_question(contractor):
    wa, convo = make(FakeLLM(window_extraction(site_state="Atlantis")))
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    assert wa.sent[-1][0] == "text" and "Atlantis" in wa.sent[-1][1]


async def test_pay_page_and_pdf_link(contractor):
    from app import main

    wa, convo, qid = await _confirmed_with_phone(advance="40")
    token = _quote(qid).public_token
    main.app.state.conversation = convo
    with TestClient(main.app) as client:
        r = client.get(f"/pay/{token}")
        assert r.status_code == 200
        assert "upi://pay?pa=test@upi" in r.text and "am=12347.00" in r.text and "<svg" in r.text
        assert '<svg viewBox="0 0 ' in r.text  # scales to the CSS size; a fixed width/height gets cropped
        assert f'href="/pay/{token}/qr.png"' in r.text and "Download QR" in r.text and 'data-v="test@upi"' in r.text
        png = client.get(f"/pay/{token}/qr.png")
        assert png.status_code == 200 and png.headers["content-type"] == "image/png"
        assert png.content[1:4] == b"PNG"
        assert client.get("/pay/nope/qr.png").status_code == 404
        r = client.get(f"/q/{token}.pdf")
        assert r.status_code == 200 and r.content.startswith(b"%PDF")
        assert client.get("/pay/nope").status_code == 404


def test_webhook_parses_statuses_and_contacts():
    from app import main

    payload = {"entry": [{"changes": [{"value": {
        "statuses": [{"id": "wamid.X", "status": "failed", "recipient_id": CUST,
                      "errors": [{"code": 131026, "title": "Message undeliverable"}]}],
        "messages": [{"id": "wamid.c", "from": PHONE, "type": "contacts",
                      "contacts": [{"name": {"formatted_name": "Patil"},
                                    "phones": [{"phone": "+91 98765 43210", "wa_id": CUST}]}]}],
    }}]}]}
    [st] = main.parse_statuses(payload)
    assert (st.wa_message_id, st.status, st.recipient, st.error) == (
        "wamid.X", "failed", CUST, "131026: Message undeliverable")
    [msg] = main.parse_messages(payload)
    assert msg.kind == "contact" and msg.text == CUST


# ---------- HTTP layer ----------
def test_webhook_verify_dedupe_and_admin(contractor, monkeypatch):
    from app import main

    llm = FakeLLM(window_extraction())
    wa = FakeWA()
    main.app.state.conversation = Conversation(wa, llm, no_stt)
    with TestClient(main.app) as client:
        r = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "change-me", "hub.challenge": "42"})
        assert r.text == "42"

        payload = {"entry": [{"changes": [{"value": {"messages": [
            {"id": "wamid.1", "from": PHONE, "type": "text", "text": {"body": "teen khidki"}}]}}]}]}
        assert client.post("/webhook", json=payload).status_code == 200
        client.post("/webhook", json=payload)  # Meta retry
        assert llm.extract_calls == []  # queued, not run in the request
        assert asyncio.run(main.app.state.worker.drain()) == 1
        assert len(llm.extract_calls) == 1

        # signature enforced when an app secret is configured
        monkeypatch.setattr(main.settings, "wa_app_secret", "s3cret")
        body = json.dumps(payload).encode()
        assert client.post("/webhook", content=body).status_code == 401
        sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
        assert client.post("/webhook", content=body, headers={"X-Hub-Signature-256": sig}).status_code == 200

        csv = "name,uom,rate\nTile laying,sqft,60\n"
        r = client.put(f"/admin/contractors/{PHONE}/rate-card", headers={"X-Admin-Token": "test-admin"},
                       files={"file": ("rc.csv", csv, "text/csv")})
        assert r.json() == {"items": 1}
        assert client.get(f"/admin/contractors/{PHONE}/rate-card", headers={"X-Admin-Token": "nope"}).status_code == 401


async def test_pdf_renders_devanagari_and_rupee(contractor):
    """Marathi/Hindi names and the ₹ sign must not be replaced with '?' in the PDF."""
    marathi = window_extraction()
    marathi.customer_name = "श्री. पाटील"
    marathi.site_address = "बाणेर, पुणे"
    llm = FakeLLM(marathi, [ReplyDecision(intent="confirm", updated=None, reply_text=None)])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    await convo.handle(Inbound("m2", PHONE, "text", text="haan"))
    pdf = wa.sent[-1][1].data
    fonts = set(re.findall(rb"/BaseFont /[A-Z]+\+(\w+)", pdf))
    assert {b"NotoSans", b"NotoSansDevanagari"} <= fonts


async def test_pay_page_above_the_upi_limit_asks_for_parts(contractor, monkeypatch):
    """A fixed amount above the UPI limit is refused by the apps: no amount in the link, pay in parts."""
    from decimal import Decimal
    from app import main
    from app.payments import upi

    monkeypatch.setattr(upi, "UPI_LIMIT", Decimal("5000"))  # the advance here is ₹12,347
    monkeypatch.setattr(main, "UPI_LIMIT", Decimal("5000"))
    wa, convo, qid = await _confirmed_with_phone(advance="40")
    token = _quote(qid).public_token
    main.app.state.conversation = convo
    with TestClient(main.app) as client:
        r = client.get(f"/pay/{token}")
    assert r.status_code == 200
    assert "upi://pay?pa=test@upi" in r.text and "am=" not in r.text
    assert "₹12,347" in r.text and "pay in parts" in r.text and "₹5,000 + ₹5,000 + ₹2,347" in r.text
