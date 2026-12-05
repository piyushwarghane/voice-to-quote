"""A customer sends proof of payment (UPI screenshot, PDF receipt, bank SMS) to the bot: the contractor sees
the proof and taps to mark it; then the customer is told what was received and what is still due. The
customer's own words are never proof."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.conversation import Inbound
from app.db import SessionLocal
from app.models import Contractor, CustomerProof, InboundMessage, Payment
from app.pipeline.followups import is_payment_claim
from app.pipeline.schemas import SentPayment
from tests.conftest import PHONE
from tests.test_flow import CUST
from tests.test_phase4 import _accepted, _ms, _q

DEBIT_SMS = ("Rs.10,000.00 debited from A/c XX1234 on 05-12-26 to VPA test@upi (UPI Ref No 433900000010). "
             "Not you? Call 18002586161")


def _paid(amount="10,000.00", payee="test@upi", ref="433900000009", app_id="T2612050224139819638533",
          ok=True) -> SentPayment:
    return SentPayment(is_successful_payment=ok, amount=amount, payee_name="Test Interiors", payee_upi_id=payee,
                       upi_ref=ref, app_txn_id=app_id, note=None)


def _proofs() -> list[CustomerProof]:
    with SessionLocal() as db:
        return db.query(CustomerProof).order_by(CustomerProof.id).all()


def _payments() -> list[Payment]:
    with SessionLocal() as db:
        return db.query(Payment).order_by(Payment.id).all()


def _customer_wrote_just_now():
    """The customer's 24 h window (the webhook writes these rows; tests call handle() directly)."""
    with SessionLocal() as db:
        db.add(InboundMessage(wa_message_id=f"cust-{datetime.now().timestamp()}", from_phone=CUST, kind="image",
                              created_at=datetime.now(timezone.utc)))
        db.commit()


def _contractor_window_closed():
    with SessionLocal() as db:
        db.query(Contractor).one().last_inbound_at = datetime.now(timezone.utc) - timedelta(days=2)
        db.commit()


async def test_screenshot_part_payment_is_shown_marked_and_confirmed_to_the_customer(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]  # ₹12,347
    convo.llm.sent_payment = _paid()
    _customer_wrote_just_now()
    await convo.handle(Inbound("p1", CUST, "image", text="Paid using PhonePe UPI.", media_id="m-1", mime="image/jpeg"))

    assert "check karke confirm" in wa.to(CUST)[-1][1]
    [proof] = _proofs()
    assert proof.status == "open" and proof.amount == D("10000") and proof.upi_ref == "433900000009"
    (k1, img), (k2, (body, buttons)) = wa.to(PHONE)[-2:]
    assert k1 == "image" and img.data.startswith(b"\xff\xd8")  # the screenshot itself
    assert k2 == "buttons" and "ne ₹10,000 bheja hai" in body and "bank mein check" in body
    assert buttons[0] == (f"cp:{proof.id}:m:{adv.id}:10000.00", "✅ ₹10,000 mark karo")
    assert buttons[1][0] == f"cp:{proof.id}:m:{adv.id}:12347.00" and buttons[2] == (f"cpn:{proof.id}", "❌ Nahi")
    assert _payments() == []  # nothing recorded without the tap

    await convo.handle(Inbound("p2", PHONE, "button", button_id=buttons[0][0]))
    [pay] = _payments()
    assert pay.amount == D("10000") and pay.upi_ref == "433900000009" and pay.payer == "Mr. Patil"
    assert _proofs()[0].status == "recorded"
    assert "customer ko bhi bhej di" in wa.captions[-2]  # the contractor's receipt
    kind, doc = wa.to(CUST)[-1]
    assert kind == "document" and doc.filename.startswith("Receipt")
    caption = wa.captions[-1]
    assert "₹10,000 ka payment confirm" in caption and "Baaki: ₹2,347" in caption
    assert f"/pay/{_q(qid).public_token}" in caption

    # The same tap again records nothing more
    await convo.handle(Inbound("p3", PHONE, "button", button_id=buttons[0][0]))
    assert "pehle hi record" in wa.to(PHONE)[-1][1] and len(_payments()) == 1

    # The identical file again: only the customer hears about it (no reading, no new proof)
    to_contractor, reads = len(wa.to(PHONE)), len(convo.llm.sent_payment_calls)
    wa.media["m-2"] = wa.media["m-1"]
    await convo.handle(Inbound("p4", CUST, "image", media_id="m-2", mime="image/jpeg"))
    assert "pehle hi record" in wa.to(CUST)[-1][1] and len(wa.to(PHONE)) == to_contractor
    assert len(convo.llm.sent_payment_calls) == reads and len(_proofs()) == 1

    # Another picture of the same payment, read with only the app's ID this time (the live bug): still known
    convo.llm.sent_payment = _paid(ref=None, app_id="T2612050224139819638533")
    await convo.handle(Inbound("p5", CUST, "image", media_id="m-5", mime="image/jpeg"))
    assert "pehle hi record" in wa.to(CUST)[-1][1] and len(wa.to(PHONE)) == to_contractor and len(_proofs()) == 1
    # ... and with the two numbers swapped between the fields
    convo.llm.sent_payment = _paid(ref="T2612050224139819638533", app_id="4339 0000 0009")
    await convo.handle(Inbound("p6", CUST, "image", media_id="m-6", mime="image/jpeg"))
    assert "pehle hi record" in wa.to(CUST)[-1][1] and len(_proofs()) == 1 and len(_payments()) == 1


async def test_bank_sms_outside_both_windows_uses_the_two_templates(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    _contractor_window_closed()
    await convo.handle(Inbound("s1", CUST, "text", text=DEBIT_SMS))

    [proof] = _proofs()
    assert proof.source == "sms" and proof.amount == D("10000") and proof.payee == "test@upi"
    kind, (name, comps) = wa.to(PHONE)[-1]
    assert kind == "template" and name == "payment_proof"
    assert [p["text"] for p in comps[0]["parameters"]] == ["Mr. Patil", "10,000", f"quotation {_q(qid).number}"]
    assert comps[1]["parameters"][0]["payload"] == f"pv:{proof.id}"

    await convo.handle(Inbound("s2", PHONE, "button", button_id=f"pv:{proof.id}"))  # "See proof" opens the window
    (k1, sms), (k2, (body, buttons)) = wa.to(PHONE)[-2:]
    assert k1 == "text" and DEBIT_SMS in sms and k2 == "buttons"
    await convo.handle(Inbound("s3", PHONE, "button", button_id=buttons[1][0]))  # the whole ₹12,347
    assert _ms(qid)[0].status == "paid" and adv.id == _payments()[0].milestone_id

    kind, (name, comps) = wa.to(CUST)[-1]  # the customer last wrote > 24 h ago as far as the DB knows
    assert kind == "template" and name == "payment_confirmed"
    values = [p["text"] for p in comps[0]["parameters"]]
    assert values[0] == "12,347" and values[2] == "Test Interiors" and values[3] == "0"
    assert comps[1]["parameters"][0]["text"] == _q(qid).public_token


async def test_customer_words_are_not_proof_and_ask_for_a_screenshot_or_sms(contractor):
    wa, convo, qid = await _accepted(advance="40")
    before = len(wa.to(PHONE))
    await convo.handle(Inbound("w1", CUST, "text", text="Maine 10000 bhej diye hain, UPI se"))
    assert _proofs() == [] and len(wa.to(PHONE)) == before  # nothing reaches the contractor
    reply = wa.to(CUST)[-1][1]
    assert "proof bhejiye" in reply and "screenshot" in reply and "SMS" in reply
    await convo.handle(Inbound("w2", CUST, "text", text="Balance kab tak bhejna hai?"))  # a question is relayed
    assert "Balance kab tak" in wa.to(PHONE)[-1][1]


@pytest.mark.parametrize("text, claim", [
    ("Maine 10000 bhej diye hain, UPI se", True), ("payment kar diya", True), ("paise transfer kar diye", True),
    ("paid", True), ("Payment done", True), ("advance bhej diya bhaiya", True), ("GPay se 10k bhej diya", True),
    ("पैसे भेज दिए", True), ("paise pathavle", True), ("₹10,000 sent", True), ("balance clear kar diya", True),
    ("payment kab karna hai?", False), ("kitna bhejna hai", False), ("Window ka colour kaunsa hoga?", False),
    ("ok thanks", False), ("advance kitna hai", False), ("Kal bhejta hoon", False), ("kaam pura kar diya na", False),
    ("design bhej diya kya", False),
])
def test_is_payment_claim(text, claim):
    assert is_payment_claim(text) is claim


async def test_non_payment_photo_is_forwarded_as_the_picture(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.sent_payment = _paid(ok=False)  # a site photo
    await convo.handle(Inbound("f1", CUST, "image", text="Yeh deewar", media_id="m-3", mime="image/jpeg"))
    assert _proofs() == []
    kind, img = wa.to(PHONE)[-1]
    assert kind == "image" and "Yeh deewar" in wa.captions[-1] and f"wa.me/{CUST}" in wa.captions[-1]


async def test_no_tap_records_nothing_and_tells_the_customer_nothing(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.sent_payment = _paid(payee="someone@ybl")
    await convo.handle(Inbound("n1", CUST, "image", media_id="m-4", mime="image/jpeg"))
    [proof] = _proofs()
    body, buttons = wa.to(PHONE)[-1][1]
    assert "someone@ybl" in body and "test@upi ko nahi" in body  # paid to another UPI ID
    before = len(wa.to(CUST))
    await convo.handle(Inbound("n2", PHONE, "button", button_id=f"cpn:{proof.id}"))
    assert _proofs()[0].status == "declined" and _payments() == []
    assert "kuch record nahi" in wa.to(PHONE)[-1][1] and len(wa.to(CUST)) == before
    await convo.handle(Inbound("n3", PHONE, "button", button_id=buttons[0][0]))  # a late tap on the old buttons
    assert _payments() == []


async def test_open_proof_sent_again_is_not_offered_twice(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.sent_payment = _paid()
    await convo.handle(Inbound("o1", CUST, "image", media_id="m-1", mime="image/jpeg"))
    to_contractor = len(wa.to(PHONE))
    convo.llm.sent_payment = _paid(ref=None)  # a second picture, only the app ID readable
    await convo.handle(Inbound("o2", CUST, "image", media_id="m-2", mime="image/jpeg"))
    assert "pehle hi mil chuka" in wa.to(CUST)[-1][1] and len(wa.to(PHONE)) == to_contractor and len(_proofs()) == 1


async def test_same_amount_recorded_today_warns_the_contractor(contractor):
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.sent_payment = _paid(amount="1.00", ref="111111111111", app_id=None)
    await convo.handle(Inbound("d1", CUST, "image", media_id="m-1", mime="image/jpeg"))
    await convo.handle(Inbound("d2", PHONE, "button", button_id=wa.to(PHONE)[-1][1][1][0][0]))
    convo.llm.sent_payment = _paid(amount="1.00", ref="222222222222", app_id=None)  # a new UTR, same amount
    await convo.handle(Inbound("d3", CUST, "image", media_id="m-3", mime="image/jpeg"))
    body, _ = wa.to(PHONE)[-1][1]
    assert "₹1 aaj pehle hi record hua hai" in body and len(_proofs()) == 2


def test_split_refs():
    from app.payments.upi_sms import split_refs
    assert split_refs("132782322854", "T2612050224139819638533") == ("132782322854", "T2612050224139819638533")
    assert split_refs("T2612050224139819638533", "1327 8232 2854") == ("132782322854", "T2612050224139819638533")
    assert split_refs(None, "T26") == (None, "T26")
    assert split_refs("", None) == (None, None)


async def test_tap_on_old_buttons_rechecks_for_a_payment_recorded_since(contractor):
    """10:00 customer screenshot -> buttons; 10:30 the contractor records the same payment from their bank SMS
    (same UTR); 11:00 a tap on the old buttons must not record it again, nor message the customer."""
    wa, convo, qid = await _accepted(advance="40")
    convo.llm.sent_payment = _paid()  # UTR 433900000009 + PhonePe's T… ID
    await convo.handle(Inbound("r1", CUST, "image", media_id="m-1", mime="image/jpeg"))
    old_buttons = wa.to(PHONE)[-1][1][1]
    sms = ("Money Received - INR 10,000.00 in your HDFC Bank A/c xx1234 on 05-12-26 by A/c linked to VPA "
           "rahul.patil@okhdfcbank (UPI Ref No 433900000009).")
    await convo.handle(Inbound("r2", PHONE, "text", text=sms))
    await convo.handle(Inbound("r3", PHONE, "button", button_id=wa.to(PHONE)[-1][1][1][0][0]))
    assert len(_payments()) == 1
    before = len(wa.to(CUST))
    await convo.handle(Inbound("r4", PHONE, "button", button_id=old_buttons[0][0]))
    assert len(_payments()) == 1 and "pehle hi record" in wa.to(PHONE)[-1][1]
    assert _proofs()[0].status == "recorded" and len(wa.to(CUST)) == before


async def test_contractor_part_button_rechecks_a_customer_proof_recorded_since(contractor):
    wa, convo, qid = await _accepted(advance="40")
    sms = ("Money Received - INR 10,000.00 in your HDFC Bank A/c xx1234 on 05-12-26 by A/c linked to VPA "
           "rahul.patil@okhdfcbank (UPI Ref No 433900000009).")
    await convo.handle(Inbound("q1", PHONE, "text", text=sms))
    sms_buttons = wa.to(PHONE)[-1][1][1]
    convo.llm.sent_payment = _paid()  # the customer's screenshot of the same payment, recorded first
    await convo.handle(Inbound("q2", CUST, "image", media_id="m-1", mime="image/jpeg"))
    await convo.handle(Inbound("q3", PHONE, "button", button_id=wa.to(PHONE)[-1][1][1][0][0]))
    assert len(_payments()) == 1
    await convo.handle(Inbound("q4", PHONE, "button", button_id=sms_buttons[0][0]))  # the older SMS button
    assert len(_payments()) == 1 and "pehle hi record" in wa.to(PHONE)[-1][1]
