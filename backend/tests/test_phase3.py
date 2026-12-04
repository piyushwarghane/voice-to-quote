"""Phase 3: paper bill -> GST invoice, and rate card from old quotes (fake WhatsApp + fake LLM)."""

from datetime import datetime, timezone
from decimal import Decimal as D

from fastapi.testclient import TestClient

from app.conversation import NOTE_BILL, NOTE_RATECARD, Inbound, StatusUpdate
from app.db import SessionLocal
from app.jobs import WA_INBOUND
from app.models import Contractor, Job, OutboundMessage, Quote, RateCardDraft, RateItem
from app.pipeline.bill import INCLUSIVE_QUESTION, invoice_field_questions, price_bill
from app.pipeline.schemas import BillLine, BillReplyDecision, PaperBill, ReplyDecision
from app.ratecard import rate_card_proposals
from tests.conftest import PHONE
from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction

CUST = "919876543210"


def bl(**kw) -> BillLine:
    base = dict(description="Aluminium sliding window", hsn_sac=None, quantity=None, unit=None, rate=None,
                amount=None, gst_rate=None, unclear=False)
    base.update(kw)
    return BillLine(**base)


def paper(lines, **kw) -> PaperBill:
    base = dict(customer_name="Mr. Patil", customer_phone=None, customer_gstin=None, site_address="Baner, Pune",
                site_state=None, bill_date="20/11/2026", lines=lines, written_items_total=None,
                prices_include_gst=False, ambiguities=[])
    base.update(kw)
    return PaperBill(**base)


class BillLLM(FakeLLM):
    def __init__(self, bill: PaperBill, bill_replies=None, replies=None):
        super().__init__(window_extraction(), replies)
        self.bill = bill
        self.bill_replies = bill_replies or []
        self.read_calls: list[tuple[list, str]] = []

    async def read_bill(self, files, note):
        self.read_calls.append((files, note))
        return self.bill

    async def interpret_bill_reply(self, bill, lines_summary, questions, reply):
        return self.bill_replies.pop(0)


def make(llm):
    from app.conversation import Conversation

    wa = FakeWA()
    return wa, Conversation(wa, llm, no_stt)


def _invoice() -> Quote:
    with SessionLocal() as db:
        return db.query(Quote).filter_by(kind="invoice").one()


CONFIRM = ReplyDecision(intent="confirm", updated=None, reply_text=None)
BILL_CONFIRM = BillReplyDecision(intent="confirm", updated=None, reply_text=None)


# ---------- pricing a paper bill (deterministic) ----------
def test_line_arithmetic_mismatch_is_a_question(rate_card):
    lines, qs = price_bill(paper([bl(quantity=12, unit="sqft", rate=450, amount=5200)]), rate_card, 80, "regular")
    assert lines[0]["amount"] is None
    assert any("12 × ₹450.00 = ₹5,400.00" in q and "₹5,200.00" in q for q in qs)


def test_written_amount_stands_within_a_rupee_and_rate_card_gives_gst(rate_card):
    lines, qs = price_bill(paper([bl(quantity=58.13, unit="sq ft", rate=450, amount=26159)]), rate_card, 80, "regular")
    assert qs == []
    ln = lines[0]
    assert (ln["qty"], ln["uom"], ln["amount"], ln["gst_rate"], ln["hsn_sac"]) == ("58.13", "sqft", "26159.00", "18.00", "9954")


def test_missing_number_is_derived_or_asked():
    lines, qs = price_bill(paper([bl(description="Labour", quantity=4, unit="nos", amount=2000),
                                  bl(description="Transport", amount=1500),
                                  bl(description="Paint", rate=300)]), [], 80, "composition")
    assert (lines[0]["rate"], lines[0]["amount"]) == ("500.00", "2000.00")
    assert (lines[1]["qty"], lines[1]["uom"], lines[1]["amount"]) == ("1.00", "lumpsum", "1500.00")
    assert lines[2]["amount"] is None and qs == ["Line 3 (Paint): quantity kitni hai?"]


def test_inclusive_prices_are_split_and_never_assumed():
    line = bl(description="Geyser", quantity=1, unit="nos", rate=11800, amount=11800, gst_rate=18)
    lines, qs = price_bill(paper([line], prices_include_gst=True), [], 80, "regular")
    assert (lines[0]["rate"], lines[0]["amount"], lines[0]["paper_amount"]) == ("10000.00", "10000.00", "11800.00")
    assert qs == []
    _, qs = price_bill(paper([line], prices_include_gst=None), [], 80, "regular")
    assert qs == [INCLUSIVE_QUESTION]
    _, qs = price_bill(paper([line], prices_include_gst=None), [], 80, "unregistered")
    assert qs == []  # no GST charged, so it doesn't matter


def test_unknown_gst_rate_unclear_line_and_total_mismatch(rate_card):
    lines, qs = price_bill(paper([bl(description="Jacuzzi bathtub", quantity=1, rate=85000, amount=85000)]),
                           rate_card, 80, "regular")
    assert lines[0]["amount"] is None and "GST kitna %" in qs[0]
    _, qs = price_bill(paper([bl(quantity=10, unit="sqft", rate=450, amount=4500, unclear=True)]), rate_card, 80, "regular")
    assert "saaf nahi" in qs[0]
    _, qs = price_bill(paper([bl(quantity=10, unit="sqft", rate=450, amount=4500)], written_items_total=5000),
                       rate_card, 80, "regular")
    assert qs == ["Lines ka jod ₹4,500.00 hai, bill pe total ₹5,000.00 likha hai — kaunsa sahi?"]


def test_invoice_recipient_questions():
    assert invoice_field_questions(None, None, "Pune", D("100"), "regular") == ["Customer (buyer) ka naam kya hai?"]
    assert "GSTIN" in invoice_field_questions("A", "27ABC", "Pune", D("100"), "regular")[0]
    assert "address" in invoice_field_questions("A", None, "", D("50001"), "regular")[0]
    assert invoice_field_questions("A", "27ABCDE1234F1Z5", "", D("90000"), "regular") == []  # B2B: GSTIN given


# ---------- paper bill -> invoice, end to end ----------
async def test_caption_waits_for_all_pages_then_invoice_is_confirmed_and_sent(contractor):
    bill = paper([bl(quantity=10, unit="sqft", rate=450, amount=4500)], customer_phone="98765 43210",
                 prices_include_gst=None)
    fixed = bill.model_copy(update={"prices_include_gst": False})
    llm = BillLLM(bill, [BillReplyDecision(intent="edit", updated=fixed, reply_text=None), BILL_CONFIRM])
    wa, convo = make(llm)

    await convo.handle(Inbound("p1", PHONE, "image", media_id="i1", mime="image/jpeg", text="isko bill banao"))
    await convo.handle(Inbound("p2", PHONE, "image", media_id="i2", mime="image/jpeg"))  # page 2, no caption
    assert "20 sec" in wa.sent[0][1] and len(wa.sent) == 1  # no photo menu for page 2
    assert llm.read_calls == []
    with SessionLocal() as db:
        [job] = db.query(Job).filter_by(kind=WA_INBOUND).all()
        run_at = job.run_at if job.run_at.tzinfo else job.run_at.replace(tzinfo=timezone.utc)
        assert job.payload["button_id"] == "bill:go" and run_at > datetime.now(timezone.utc)
        payload = job.payload

    await convo.handle(Inbound(**payload))  # what the worker runs once run_at passes
    files, note = llm.read_calls[0]
    assert len(files) == 2 and note == NOTE_BILL
    kind, body = wa.sent[-1]
    assert kind == "text" and "Invoice draft" in body and INCLUSIVE_QUESTION in body

    await convo.handle(Inbound("m1", PHONE, "text", text="GST alag se lagega"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "CGST + SGST: ₹810.00" in body and "*Total: ₹5,310.00*" in body
    await convo.handle(Inbound("m2", PHONE, "text", text="haan"))
    kind, (body, buttons) = wa.sent[-1]
    inv = _invoice()
    assert inv.status == "confirmed" and inv.number.startswith("INV/") and inv.number.endswith("/0001")
    assert "Invoice" in body and "+919876543210" in body and buttons[0][0] == f"send:{inv.id}"
    assert wa.log[-1][2].filename == "Invoice-" + inv.number.replace("/", "-") + ".pdf"
    assert wa.to(CUST) == []  # confirming never sends

    await convo.handle(Inbound("m3", PHONE, "button", button_id=f"send:{inv.id}"))
    [(kind, (name, comps))] = wa.to(CUST)
    assert kind == "template" and name == "invoice_sent"
    inv = _invoice()
    body = [p["text"] for c in comps if c["type"] == "body" for p in c["parameters"]]
    assert body == ["Mr. Patil", "Test Interiors", inv.number, "5,310", "tax invoice"]
    assert [c["parameters"][0] for c in comps if c["type"] == "button"] == [{"type": "text", "text": inv.public_token}]
    assert inv.status == "sent"

    with SessionLocal() as db:
        wamid = db.query(OutboundMessage).one().wa_message_id
    await convo.handle_status(StatusUpdate(wamid, "read", CUST))
    assert _invoice().status == "viewed"

    # the customer can't "accept" an invoice
    await convo.handle(Inbound("c1", CUST, "button", button_id=f"accept:{inv.public_token}"))
    assert _invoice().status == "viewed" and "active nahi" in wa.to(CUST)[-1][1]


async def test_photo_menu_button_and_pay_page_asks_full_amount(contractor):
    from app import main

    with SessionLocal() as db:
        db.query(Contractor).one().advance_percent = D("40")
        db.commit()
    llm = BillLLM(paper([bl(quantity=10, unit="sqft", rate=450, amount=4500)], customer_phone="9876543210"),
                  [BILL_CONFIRM])
    wa, convo = make(llm)
    await convo.handle(Inbound("p1", PHONE, "image", media_id="i1", mime="image/jpeg"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and [b[0] for b in buttons] == ["bill:go", "ratecard:go", "pay:go"]

    await convo.handle(Inbound("b1", PHONE, "button", button_id="bill:go"))
    assert wa.sent[-1][0] == "buttons" and "Invoice draft" in wa.sent[-1][1][0]
    await convo.handle(Inbound("m1", PHONE, "text", text="ok"))
    token = _invoice().public_token
    main.app.state.conversation = convo
    with TestClient(main.app) as client:
        r = client.get(f"/pay/{token}")
        assert "Invoice INV/" in r.text and "am=5310.00" in r.text and "Advance" not in r.text
        r = client.get(f"/q/{token}.pdf")
        assert r.content.startswith(b"%PDF") and "Invoice-INV-" in r.headers["content-disposition"]


async def test_bill_command_without_photo_and_pdf_document(contractor):
    llm = BillLLM(paper([bl(quantity=10, unit="sqft", rate=450, amount=4500)]))
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="bill banao"))
    assert "Pehle bill ki photo" in wa.sent[-1][1] and llm.read_calls == []

    await convo.handle(Inbound("d1", PHONE, "document", media_id="d1", mime="application/pdf"))
    await convo.handle(Inbound("m2", PHONE, "text", text="bill banao"))
    [(files, _)] = llm.read_calls
    assert files[0][1] == "application/pdf"
    await convo.handle(Inbound("d2", PHONE, "document", media_id="d2", mime="application/zip"))
    assert "Sirf PDF" in wa.sent[-1][1]


async def test_invoice_and_quote_number_series_are_separate(contractor):
    llm = BillLLM(paper([bl(quantity=10, unit="sqft", rate=450, amount=4500)]), [BILL_CONFIRM], [CONFIRM])
    wa, convo = make(llm)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    await convo.handle(Inbound("m2", PHONE, "text", text="haan"))
    await convo.handle(Inbound("p1", PHONE, "image", media_id="i1", mime="image/jpeg"))
    await convo.handle(Inbound("m3", PHONE, "text", text="isko bill banao"))
    await convo.handle(Inbound("m4", PHONE, "text", text="haan"))
    with SessionLocal() as db:
        numbers = sorted(q.number for q in db.query(Quote).all())
    assert numbers[0].startswith("INV/") and numbers[0].endswith("/0001")
    assert numbers[1].startswith("Q/") and numbers[1].endswith("/0001")


def test_webhook_parses_documents():
    from app import main

    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid.d", "from": PHONE, "type": "document",
         "document": {"id": "med1", "mime_type": "application/pdf", "filename": "bill.pdf", "caption": "bill banao"}}]}}]}]}
    [msg] = main.parse_messages(payload)
    assert (msg.kind, msg.media_id, msg.mime, msg.text) == ("document", "med1", "application/pdf", "bill banao")


# ---------- rate card from old quotes ----------
def test_rate_card_proposals_merge_and_dedupe(rate_card):
    old = paper([
        bl(description="Aluminium sliding window", quantity=50, unit="sqft", rate=480),
        bl(description="aluminium  sliding window", quantity=20, unit="sqft", rate=480),
        bl(description="Aluminium sliding window", quantity=10, unit="sqft", rate=470),
        bl(description="Wooden flooring", quantity=100, unit="sq ft", amount=9500, gst_rate=18),
        bl(description="Site cleaning", amount=5000),
    ])
    props, skipped = rate_card_proposals(old, rate_card, 80)
    win, floor = props
    assert (win["name"], win["rate"], win["old_rate"], win["other_rates"]) == (
        "Aluminium sliding window", "480.00", "450.00", ["470.00"])
    assert win["existing_id"] is not None
    assert (floor["rate"], floor["uom"], floor["existing_id"], floor["gst_rate"]) == ("95.00", "sqft", None, "18.0")
    assert skipped == ["Site cleaning"]


async def test_rate_card_from_photos_saved_with_gst_split(contractor):
    old = paper([bl(description="Aluminium sliding window", quantity=50, unit="sqft", rate=531),
                 bl(description="Wooden flooring", quantity=100, unit="sqft", rate=118)], prices_include_gst=None)
    llm = BillLLM(old)
    wa, convo = make(llm)
    await convo.handle(Inbound("p1", PHONE, "image", media_id="i1", mime="image/jpeg"))
    await convo.handle(Inbound("p2", PHONE, "image", media_id="i2", mime="image/jpeg"))
    await convo.handle(Inbound("m1", PHONE, "text", text="inse rate card banao"))
    files, note = llm.read_calls[0]
    assert len(files) == 2 and note == NOTE_RATECARD
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Rate card draft" in body and "₹450.00 → ₹531.00/sqft" in body
    assert "GST 18% maana" in body
    ids = [b[0] for b in buttons]
    assert [i.split(":")[0] for i in ids] == ["rc_save", "rc_incl", "rc_cancel"]

    await convo.handle(Inbound("b1", PHONE, "button", button_id=ids[1]))  # "rates include GST"
    assert "1 naye, 1 update" in wa.sent[-1][1]
    with SessionLocal() as db:
        rates = {r.name: r.rate for r in db.query(RateItem).all()}
        assert rates["Aluminium sliding window"] == D("450.00")  # 531 / 1.18
        assert rates["Wooden flooring"] == D("100.00")  # 118 / 1.18
        assert db.query(RateCardDraft).one().status == "applied"
    await convo.handle(Inbound("b2", PHONE, "button", button_id=ids[0]))  # double tap
    assert "ab active nahi" in wa.sent[-1][1]

    # the photos were used up: a later voice note doesn't carry them
    await convo.handle(Inbound("m2", PHONE, "text", text="teen khidki"))
    assert llm.extract_calls[-1][1] == []
