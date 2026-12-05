"""Contractor registration over WhatsApp (app/signup.py)."""

from sqlalchemy import select

from app.conversation import Conversation, Inbound
from app.db import SessionLocal
from app.models import Contractor, Signup
from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction

NEW = "919876500001"
_n = 0


def convo():
    wa = FakeWA()
    return wa, Conversation(wa, FakeLLM(window_extraction()), no_stt)


async def say(c, text=None, button=None, kind=None, phone=NEW):
    global _n
    _n += 1
    k = kind or ("button" if button else "text")
    await c.handle(Inbound(f"wamid.su{_n}", phone, k, text=text, button_id=button))


def last(wa, phone=NEW):
    kind, obj = wa.to(phone)[-1]
    return obj[0] if kind == "buttons" else obj


def buttons(wa, phone=NEW):
    kind, obj = wa.to(phone)[-1]
    assert kind == "buttons"
    return [b for b, _ in obj[1]]


def contractor(phone=NEW):
    with SessionLocal() as db:
        return db.scalar(select(Contractor).where(Contractor.wa_phone == phone))


def signup_row(phone=NEW):
    with SessionLocal() as db:
        return db.scalar(select(Signup).where(Signup.wa_phone == phone))


async def test_unregistered_flow_creates_contractor():
    wa, c = convo()
    await say(c, "Hi")
    assert "register" in last(wa).lower() and buttons(wa) == ["su:yes", "su:no"]
    await say(c, button="su:yes")
    assert "1/5" in last(wa)
    await say(c, "  Sharma   Interiors ")
    assert "2/5" in last(wa)
    await say(c, "Ramesh Sharma")
    assert "3/5" in last(wa)
    await say(c, "maharashtra")
    assert buttons(wa) == ["su:gst:regular", "su:gst:composition", "su:gst:unregistered"]
    await say(c, button="su:gst:unregistered")
    assert "5/5" in last(wa)
    await say(c, "Sharma@OkAxis")
    assert buttons(wa) == ["su:ok", "su:edit"]  # no advance question: it is optional, set later
    body = last(wa)
    assert "Sharma Interiors" in body and "Maharashtra" in body and "sharma@okaxis" in body
    assert "advance" not in body.lower()
    assert contractor() is None  # nothing is created before ✅
    await say(c, button="su:ok")
    new = contractor()
    assert new.business_name == "Sharma Interiors" and new.owner_name == "Ramesh Sharma"
    assert (new.state_code, new.gst_scheme, new.gstin, new.upi_vpa) == ("27", "unregistered", None, "sharma@okaxis")
    assert new.advance_percent is None
    assert signup_row() is None
    texts = [o for k, o in wa.to(NEW) if k == "text"]
    assert "Registration ho gaya" in texts[-2] and "rate card banao" in texts[-2] and "Settings" in texts[-2]
    assert "voice note" in texts[-1]  # the usual how-to hint follows

    # Now a contractor: "Hi" gets the normal hint, a stale signup button is answered politely.
    await say(c, button="su:ok")
    assert "pehle se registered" in last(wa)
    await say(c, "Hi")
    assert "voice note" in last(wa)


async def test_regular_scheme_checks_gstin_and_state():
    wa, c = convo()
    await say(c, "namaste")
    await say(c, button="su:yes")
    await say(c, "Patil Fabricators")
    await say(c, "Suresh Patil")
    await say(c, "Maharashtra")
    await say(c, button="su:gst:regular")
    assert "GSTIN" in last(wa)
    await say(c, "27ABCDE1234")  # too short (the check is on shape, as on the dashboard)
    assert "sahi nahi" in last(wa)
    await say(c, "29ABCDE1234F1Z5")  # a Karnataka GSTIN for a Maharashtra contractor
    assert "match nahi" in last(wa) and signup_row().step == "gstin"
    await say(c, "27abcde1234f1z5")
    assert "5/5" in last(wa)
    await say(c, "skip")
    assert "27ABCDE1234F1Z5" in last(wa) and buttons(wa) == ["su:ok", "su:edit"]
    await say(c, button="su:ok")
    new = contractor()
    assert (new.gst_scheme, new.gstin, new.upi_vpa, new.advance_percent) == ("regular", "27ABCDE1234F1Z5", None, None)


async def test_validation_messages_keep_the_step():
    wa, c = convo()
    await say(c, "hello")
    await say(c, button="su:yes")
    await say(c, "x")  # too short
    assert "2 se 80" in wa.to(NEW)[-2][1] and "1/5" in last(wa)
    await say(c, "Ok Interiors")
    await say(c, "Owner")
    await say(c, "Narnia")
    assert "samajh nahi" in last(wa) and signup_row().step == "state"
    await say(c, "Goa")
    assert signup_row().data["state_code"] == "30"
    await say(c, "GST nahi hai")  # typed instead of tapping
    assert buttons(wa)[0] == "su:gst:regular"
    await say(c, button="su:gst:unregistered")
    await say(c, "not a upi id")
    assert "naam@bank" in last(wa) and signup_row().step == "upi"
    await say(c, "ok@ybl")
    assert "ok@ybl" in last(wa) and buttons(wa) == ["su:ok", "su:edit"]
    await say(c, "theek hai")  # typed instead of tapping on the summary
    assert "Sahi hai" in wa.to(NEW)[-2][1] and buttons(wa) == ["su:ok", "su:edit"]


async def test_voice_note_during_signup_asks_to_type():
    wa, c = convo()
    await say(c, "Hi")
    await say(c, button="su:yes")
    await say(c, kind="audio")
    texts = [o for k, o in wa.to(NEW) if k == "text"]
    assert "likhkar" in texts[-2] and "1/5" in texts[-1]
    assert contractor() is None


async def test_cancel_no_and_edit():
    wa, c = convo()
    await say(c, "Hi")
    await say(c, button="su:no")
    assert "Accept / Question" in last(wa) and signup_row() is None
    await say(c, "Hi")  # asking again later shows the offer again
    assert buttons(wa) == ["su:yes", "su:no"]
    await say(c, button="su:yes")
    await say(c, "A Business")
    await say(c, "cancel")
    assert "cancel kar diya" in last(wa) and signup_row() is None

    await say(c, "Hi")
    await say(c, button="su:yes")
    for t in ("B Business", "Owner B", "Karnataka"):
        await say(c, t)
    await say(c, button="su:gst:unregistered")
    await say(c, "bb@okhdfc")
    await say(c, button="su:edit")
    assert "1/5" in last(wa) and signup_row().data == {}
    await say(c, button="su:ok")  # stale ✅ from the old summary: just repeat the question
    assert "1/5" in last(wa) and contractor() is None


async def test_customer_reply_still_goes_to_the_contractor(contractor):
    """A number we sent a quote to is a customer, not a signup."""
    from datetime import datetime, timezone
    from app.models import Quote

    cust = "919800000077"
    with SessionLocal() as db:
        db.add(Quote(contractor_id=contractor.id, status="sent", customer_name="Patil", customer_phone=cust,
                     number="Q/26-27/0001", public_token="tok-su", lines=[], sent_at=datetime.now(timezone.utc)))
        db.commit()
    wa, c = convo()
    await say(c, "kab tak ho jayega?", phone=cust)
    assert signup_row(cust) is None
    # Relayed to the contractor (a template here, as their 24 h window is closed); the customer is told.
    assert any(k == "template" and o[0] == "customer_message" for k, o in wa.to(contractor.wa_phone))
    assert "tak pahuncha diya" in last(wa, cust)


# ---------------- the site's "Register" button (app/register.py) ----------------
import pytest  # noqa: E402

from app.register import REGISTER_TEXT, is_register_text  # noqa: E402


@pytest.mark.parametrize("text, yes", [
    (REGISTER_TEXT, True), ("register", True), ("Register karna hai", True), ("mujhe register karna hai ji", True),
    ("register?", True),
    ("GST register hai mera", False), ("Hi", False), (None, False),
    ("teen khidki 4 by 5 aur register wala cupboard 6 by 7 Patil ke ghar kothrud mein lagana hai", False),
])
def test_is_register_text(text, yes):
    assert is_register_text(text) is yes


async def test_register_message_starts_signup_and_mid_way_repeats_the_question():
    wa, c = convo()
    await say(c, REGISTER_TEXT)
    assert buttons(wa) == ["su:yes", "su:no"]
    await say(c, button="su:yes")
    await say(c, REGISTER_TEXT)  # tapped the site button again: not taken as the business name
    assert "1/5" in last(wa) and signup_row().data == {}


async def test_register_message_from_a_contractor_says_already_registered(contractor):
    from tests.conftest import PHONE

    wa, c = convo()
    await say(c, REGISTER_TEXT, phone=PHONE)
    assert "pehle se registered" in last(wa, PHONE) and "voice note" in last(wa, PHONE).lower()
    assert len(c.llm.extract_calls) == 0  # no draft made from it


async def test_register_message_from_a_customer_goes_to_signup_not_the_contractor(contractor):
    from tests.conftest import PHONE
    from tests.test_flow import CUST
    from tests.test_phase4 import _accepted

    wa, c, _ = await _accepted()
    to_contractor = len(wa.to(PHONE))
    await c.handle(Inbound("wamid.reg-cust", CUST, "text", text=REGISTER_TEXT))
    assert buttons(wa, CUST) == ["su:yes", "su:no"] and len(wa.to(PHONE)) == to_contractor
