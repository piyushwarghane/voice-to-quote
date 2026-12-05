"""Plain estimates (prices only, no GST anywhere) and turning one into a quotation with GST."""

from decimal import Decimal as D

import pytest

from app.conversation import Inbound
from app.db import SessionLocal
from app.models import Contractor, Milestone, OutboundMessage, Quote
from app.pdf.render import doc_title, pdf_filename
from app.pipeline.followups import gst_switch, is_make_quotation, wants_estimate
from app.pipeline.gst import compute_totals
from tests.conftest import PHONE
from tests.test_flow import FakeLLM, make, window_extraction

_n = 0


async def say(convo, text=None, button=None):
    global _n
    _n += 1
    kind = "button" if button else "text"
    await convo.handle(Inbound(f"wamid.est{_n}", PHONE, kind, text=text, button_id=button))


def body_buttons(wa):
    kind, obj = wa.to(PHONE)[-1]
    assert kind == "buttons", obj
    return obj[0], [b for b, _ in obj[1]]


def quotes():
    with SessionLocal() as db:
        return db.query(Quote).order_by(Quote.id).all()


# ---------------- pure ----------------
@pytest.mark.parametrize("text, est", [
    ("Patil ke liye estimate banao, teen khidki 4 by 5", True), ("bina GST quote banao", True),
    ("GST nahi lagana", True), ("without gst", True), ("teen khidki 4 by 5", False), ("GST 18% hai", False),
])
def test_wants_estimate(text, est):
    assert wants_estimate(text) is est


@pytest.mark.parametrize("text, to", [
    ("bina GST", "estimate"), ("estimate bana do", "estimate"), ("GST ke saath karo", "quote"), ("with GST", "quote"),
    ("GST laga do", "quote"), ("khidki 5 by 4 karo", None), ("estimate mein 2nd item 1800 karo", None),
    ("haan sahi hai", None),
])
def test_gst_switch(text, to):
    assert gst_switch(text) == to


@pytest.mark.parametrize("text, yes", [
    ("Patil ka quotation banao", True), ("quote bhejo", True), ("quotation chahiye Patil ka", True),
    ("Patil ka quote banao teen khidki 4 by 5 aur ek almari 6 by 7 kothrud", False), ("hisaab", False),
])
def test_is_make_quotation(text, yes):
    assert is_make_quotation(text) is yes


def test_estimate_totals_and_names():
    lines = [{"amount": "1000.00", "gst_rate": "18"}, {"amount": "500.50", "gst_rate": "5"}]
    t = compute_totals(lines, "27", "30", "estimate")
    assert (t.doc_type, t.cgst, t.sgst, t.igst, t.slabs, t.grand_total) == ("estimate", 0, 0, 0, [], D("1501"))
    assert doc_title("estimate", t.doc_type) == "ESTIMATE"
    assert pdf_filename("EST/26-27/0001", "estimate") == "Estimate-EST-26-27-0001.pdf"


# ---------------- flow ----------------
async def test_spoken_estimate_has_no_gst_no_send_and_becomes_a_quotation(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await say(convo, "Patil ke liye estimate banao, teen khidki dedh by sava meter")
    body, ids = body_buttons(wa)
    [est] = quotes()
    assert est.kind == "estimate" and "Estimate" in body and "CGST" not in body and "GST nahi lagega" not in body
    assert ids == [f"confirm:{est.id}", f"cancel:{est.id}", f"gstq:{est.id}"]

    await say(convo, button=f"confirm:{est.id}")
    body, ids = body_buttons(wa)
    [est] = quotes()
    assert est.number.startswith("EST/") and est.status == "confirmed" and est.public_token is None
    assert ids == [f"toq:{est.id}"] and "khud forward" in body
    assert wa.log[-1][1] == "pdf" and wa.log[-1][2].filename.startswith("Estimate-EST-")
    with SessionLocal() as db:
        assert db.query(Milestone).count() == 0  # no payment schedule on an estimate

    # Nothing reaches the customer from an estimate: no send, and a number sent now is not offered it
    await say(convo, button=f"send:{est.id}")
    assert "seedha nahi jaata" in wa.to(PHONE)[-1][1]
    await say(convo, "9876543210")
    assert "koi taiyaar quote nahi" in wa.to(PHONE)[-1][1]
    with SessionLocal() as db:
        assert db.query(OutboundMessage).count() == 0

    # The customer agreed: the same lines as a quotation with GST, through the usual flow
    await say(convo, button=f"toq:{est.id}")
    body, ids = body_buttons(wa)
    est, q = quotes()
    assert est.status == "converted" and q.kind == "quote" and q.status == "awaiting_confirm"
    assert "CGST" in body and est.number in body and q.lines == est.lines and q.customer_name == est.customer_name
    await say(convo, button=f"confirm:{q.id}")
    q = quotes()[1]
    assert q.number.startswith("Q/") and q.public_token and q.grand_total > est.grand_total
    with SessionLocal() as db:
        assert db.query(Milestone).filter_by(quote_id=q.id).count() >= 1

    await say(convo, button=f"toq:{est.id}")  # tapped again
    assert "pehle hi ban chuka" in wa.to(PHONE)[-1][1] and len(quotes()) == 2


async def test_read_back_switches_between_quotation_and_estimate(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await say(convo, "teen khidki dedh by sava meter")
    body, ids = body_buttons(wa)
    [q] = quotes()
    assert "CGST" in body and ids[-1] == f"est:{q.id}"
    await say(convo, button=f"est:{q.id}")
    body, ids = body_buttons(wa)
    assert quotes()[0].kind == "estimate" and "Estimate" in body and "CGST" not in body and ids[-1] == f"gstq:{q.id}"
    await say(convo, "GST ke saath karo")  # said instead of tapped: no Claude call
    body, ids = body_buttons(wa)
    assert quotes()[0].kind == "quote" and "CGST" in body
    await say(convo, "bina GST")
    assert quotes()[0].kind == "estimate"


async def test_unregistered_contractor_gets_no_estimate_button_but_can_ask_for_one(contractor):
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        c.gst_scheme, c.gstin = "unregistered", None
        db.commit()
    wa, convo = make(FakeLLM(window_extraction()))
    await say(convo, "teen khidki dedh by sava meter")
    _, ids = body_buttons(wa)
    assert len(ids) == 2  # their quotes have no GST already
    await say(convo, button=ids[1])  # cancel
    await say(convo, "estimate banao teen khidki dedh by sava meter")
    assert quotes()[-1].kind == "estimate"


async def test_typed_make_quotation_picks_the_estimate(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await say(convo, "estimate banao teen khidki dedh by sava meter")
    est = quotes()[0]
    await say(convo, button=f"confirm:{est.id}")
    await say(convo, "Patil ka quotation banao")
    est, q = quotes()
    assert est.status == "converted" and q.kind == "quote" and q.status == "awaiting_confirm"


async def test_make_quotation_waits_for_an_open_draft(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await say(convo, "estimate banao teen khidki dedh by sava meter")
    est = quotes()[0]
    await say(convo, button=f"confirm:{est.id}")
    await say(convo, "teen khidki dedh by sava meter")  # a new draft is open
    await say(convo, button=f"toq:{est.id}")
    assert "Pehle khula draft" in wa.to(PHONE)[-1][1] and quotes()[0].status == "confirmed"
