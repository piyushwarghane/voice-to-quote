"""End-to-end conversation flow with fake WhatsApp + fake LLM (no network)."""

import hashlib
import hmac
import json
from decimal import Decimal as D
from pathlib import Path

from fastapi.testclient import TestClient

from app.conversation import Conversation, Inbound
from app.db import SessionLocal
from app.models import Quote
from app.pipeline.match import match_item
from app.pipeline.pricing import price_extraction
from app.pipeline.schemas import Extraction, ReplyDecision
from tests.conftest import PHONE, dims, item


class FakeWA:
    def __init__(self):
        self.sent: list[tuple[str, object]] = []

    async def send_text(self, to, text):
        self.sent.append(("text", text))

    async def send_buttons(self, to, body, buttons):
        self.sent.append(("buttons", (body, buttons)))

    async def send_document(self, to, path, caption=""):
        self.sent.append(("document", Path(path)))

    async def download_media(self, media_id):
        return b"\xff\xd8fakejpeg", "image/jpeg"


def window_extraction(count=3, rate_override=None, with_unknown=False) -> Extraction:
    items = [item(raw_text="teen khidki dedh by sava meter aluminium", description="Aluminium sliding window",
                  material=None, count=count, dims=dims(1.5, 1.2, "m"), rate_override=rate_override)]
    if with_unknown:
        items.append(item(raw_text="ek jacuzzi", description="Jacuzzi bathtub", count=1))
    return Extraction(customer_name="Mr. Patil", customer_phone=None, site_address="Baner, Pune",
                      items=items, ambiguities=[])


class FakeLLM:
    def __init__(self, extraction: Extraction, replies: list[ReplyDecision] | None = None):
        self.extraction = extraction
        self.replies = replies or []
        self.extract_calls = []

    async def extract(self, transcript, image_paths, rate_card_names):
        self.extract_calls.append((transcript, image_paths))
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
    assert kind == "document" and pdf.exists() and pdf.read_bytes().startswith(b"%PDF")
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


async def test_unregistered_number():
    wa, convo = make(FakeLLM(window_extraction()))
    await convo.handle(Inbound("m1", "910000000000", "text", text="hi"))
    assert "registered" in wa.sent[-1][1]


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
