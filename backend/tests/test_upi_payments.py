"""UPI-only payments: the contractor forwards a bank SMS or a UPI screenshot; we suggest which due it
pays and they confirm with a tap (no payment gateway, nothing marked paid without the tap)."""

from decimal import Decimal as D

import pytest

from app.conversation import Inbound
from app.db import SessionLocal
from app.ledger import Due, match_payment
from app.models import Payment, PendingMedia, Quote, ReceiptVoucher
from app.payments.upi_sms import amount_of, parse_upi_sms
from app.pipeline.schemas import PaymentProof
from tests.conftest import PHONE
from tests.test_flow import FakeLLM, make, window_extraction
from tests.test_phase4 import _accepted, _ms, _q, _send_milestone_invoice

ADV = "12,347"  # 40% advance of the 30,867 test quote

HDFC = "Money Received - INR {amt}.00 in your HDFC Bank A/c xx1234 on 04-12-26 by A/c linked to VPA rahul.patil@okhdfcbank (UPI Ref No 433912345678)."
SBI = "Dear UPI user A/C X1234 credited by Rs{amt}.00 on date 04Dec26 trf from MR PATIL Refno 433912345678. If not u? call 1800111109. -SBI"
DEBIT = "Rs.{amt}.00 debited from A/c XX1234 on 04-12-26 and credited to shop@ybl (UPI Ref No 433900000001)."


# ---------------- pure ----------------
@pytest.mark.parametrize("text, received, amount, payer, ref", [
    (HDFC.format(amt="12,347"), True, "12,347.00", "rahul.patil@okhdfcbank", "433912345678"),
    (SBI.format(amt="12347"), True, "12347.00", "MR PATIL", "433912345678"),
    ("ICICI Bank Acct XX123 credited:Rs. 12,347.00 on 04-Dec-26; RAHUL PATIL credited. UPI:433912345678. Call 18002662 for dispute.",
     True, "12,347.00", "RAHUL PATIL", "433912345678"),
    ("INR 12347.00 credited to A/c no. XX1234 on 04-12-26 at 10:21:33 IST. Info- UPI/P2A/433912345678/RAHUL PATIL/HDFC BANK",
     True, "12347.00", "RAHUL PATIL", "433912345678"),
    ("Received Rs.12347.00 in your Kotak Bank a/c X1234 from rahul@okaxis on 04-12-26.UPI Ref:433912345678.",
     True, "12347.00", "rahul@okaxis", "433912345678"),
    (DEBIT.format(amt="500"), False, "500.00", "shop@ybl", "433900000001"),
])
def test_parse_upi_sms(text, received, amount, payer, ref):
    p = parse_upi_sms(text)
    assert (p.is_payment_received, p.amount, p.payer_name, p.upi_ref) == (received, amount, payer, ref)


@pytest.mark.parametrize("text", ["2nd item 1800 karo", "paisa aa gaya", "Patil ka 12000 aaya", "rate 1800 rs karo",
                                  "teen khidki", "hisaab", "x" * 700])
def test_ordinary_messages_are_not_sms(text):
    assert parse_upi_sms(text) is None


@pytest.mark.parametrize("raw, value", [("12,347.00", D("12347.00")), ("₹ 500", D("500")), ("Rs. 1,00,000", D("100000")),
                                        (None, None), ("abc", None), ("0", None)])
def test_amount_of(raw, value):
    assert amount_of(PaymentProof(is_payment_received=True, amount=raw, payer_name=None, upi_ref=None, app_txn_id=None,
                                 note=None)) == value


def test_match_payment():
    a = Due("msp:1", "Mr. Patil", D("12347"), "Advance 40% (quote Q/26-27/0001)", 1, number="Q/26-27/0001")
    b = Due("paid:2", "Mrs. Joshi", D("12347"), "invoice INV/26-27/0003", 2, number="INV/26-27/0003")
    c = Due("msp:3", "Kulkarni", D("5000"), "Balance (quote Q/26-27/0002)", 3, number="Q/26-27/0002")
    dues = [a, b, c]
    assert match_payment(dues, D("12347"), note="Quote Q/26-27/0002") == [c]  # the note's number wins
    assert match_payment(dues, D("4999.50")) == [c]  # to the rupee
    assert match_payment(dues, D("12347")) == [a, b]
    assert match_payment(dues, D("12347"), payer="JOSHI ANITA") == [b]  # the name narrows a tie
    assert match_payment(dues, D("12347"), payer="Someone Else") == [a, b]
    assert match_payment(dues, D("777")) == [] and match_payment(dues, None) == []


# ---------------- flow ----------------
async def test_forwarded_sms_suggests_the_advance_then_tap_marks_paid_with_receipt(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    await convo.handle(Inbound("u1", PHONE, "text", text=HDFC.format(amt=ADV)))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "₹12,347 aaya" in body and "433912345678" in body and "Advance 40%" in body
    assert buttons == [(f"pp:m:{adv.id}:12347.00:433912345678", "✅ Haan, paid"), ("no:0", "❌ Nahi")]
    assert _ms(qid)[0].status == "pending"  # nothing marked without the tap

    await convo.handle(Inbound("u2", PHONE, "button", button_id=buttons[0][0]))
    assert _ms(qid)[0].status == "paid" and wa.sent[-1][0] == "document"  # receipt voucher
    with SessionLocal() as db:
        assert db.query(ReceiptVoucher).count() == 1
        assert db.query(Payment).one().upi_ref == "433912345678"

    await convo.handle(Inbound("u3", PHONE, "text", text=HDFC.format(amt=ADV)))  # forwarded twice
    assert "pehle hi record" in wa.sent[-1][1]
    await convo.handle(Inbound("u4", PHONE, "button", button_id=buttons[0][0]))  # old button tapped again
    assert "pehle hi" in wa.sent[-1][1]
    with SessionLocal() as db:
        assert db.query(Payment).count() == 1


async def test_sms_for_a_sent_invoice(contractor):
    wa, convo, qid = await _accepted(advance="40")
    inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    await convo.handle(Inbound("u1", PHONE, "text", text=SBI.format(amt="12347")))
    _, (body, buttons) = wa.sent[-1]
    assert buttons[0] == (f"pp:i:{inv.id}:12347.00:433912345678", "✅ Haan, paid") and inv.number in body


async def test_sms_with_a_draft_open_is_still_a_payment(contractor):
    wa, convo, qid = await _accepted(advance="40")
    llm = FakeLLM(window_extraction())
    wa2, convo2 = make(llm)
    await convo2.handle(Inbound("d1", PHONE, "text", text="teen khidki"))  # a draft is now open
    await convo2.handle(Inbound("u1", PHONE, "text", text=HDFC.format(amt=ADV)))
    assert wa2.sent[-1][1][1][0][0].startswith(f"pp:m:{_ms(qid)[0].id}:")
    assert len(llm.extract_calls) == 1  # not sent to Claude as a reply to the draft
    with SessionLocal() as db:
        assert db.query(Quote).filter_by(status="awaiting_confirm").count() == 1


async def test_debit_sms_and_nothing_due(contractor):
    wa, convo = make(FakeLLM(window_extraction()))
    await convo.handle(Inbound("u1", PHONE, "text", text=DEBIT.format(amt="500")))
    assert "bheja" in wa.sent[-1][1]
    await convo.handle(Inbound("u2", PHONE, "text", text=HDFC.format(amt="500")))
    assert "koi baaki payment nahi" in wa.sent[-1][1]


async def test_less_than_due_offers_a_part_payment(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    await convo.handle(Inbound("u1", PHONE, "text", text=HDFC.format(amt="10,000")))
    kind, (body, buttons) = wa.sent[-1]
    assert "Thoda payment aaya" in body and "Baaki ₹2,347" in body
    assert [b[0] for b in buttons] == [f"pp:m:{adv.id}:10000.00:433912345678", f"pp:m:{adv.id}:12347.00:433912345678", "no:0"]


def _proof(**kw):
    base = dict(is_payment_received=True, amount="12,347.00", payer_name="Mr Patil", upi_ref="433912345678",
                app_txn_id=None, note=None)
    return PaymentProof(**{**base, **kw})


def _pending():
    with SessionLocal() as db:
        return db.query(PendingMedia).count()


async def test_screenshot_with_caption_is_read_as_payment(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.payment = _proof()
    await convo.handle(Inbound("i1", PHONE, "image", media_id="img1", mime="image/jpeg", text="Patil ka paisa aa gaya"))
    [images] = convo.llm.payment_calls
    [(data, mime)] = images
    assert data.startswith(b"\xff\xd8fakejpeg") and mime == "image/jpeg"
    assert wa.sent[-1][1][1][0] == (f"pp:m:{_ms(qid)[0].id}:12347.00:433912345678", "✅ Haan, paid")
    assert _pending() == 0  # the screenshot never ends up in a quote


async def test_photo_then_payment_button(contractor):
    wa, convo, qid = await _accepted(advance="40")
    await convo.handle(Inbound("i1", PHONE, "image", media_id="img1", mime="image/jpeg"))
    _, (body, buttons) = wa.sent[-1]
    assert ("pay:go", "💰 Payment aaya") in buttons and len(buttons) == 3

    convo.llm.payment = _proof(is_payment_received=False)
    await convo.handle(Inbound("b1", PHONE, "button", button_id="pay:go"))
    assert "bheja" in wa.sent[-1][1] and _pending() == 0

    await convo.handle(Inbound("b2", PHONE, "button", button_id="pay:go"))  # nothing pending now
    assert "screenshot bhejiye" in wa.sent[-1][1]


async def test_unreadable_screenshot(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.payment = RuntimeError("no structured output")
    await convo.handle(Inbound("i1", PHONE, "image", media_id="img1", mime="image/jpeg", text="payment aaya"))
    assert "padh nahi paaya" in wa.sent[-1][1] and _pending() == 0
    assert _q(qid).status == "accepted"
