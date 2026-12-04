"""Phase 4: customer nudges, payment schedules, milestone invoices, payment reminders and "paid"."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from fastapi.testclient import TestClient

from app.conversation import Inbound, StatusUpdate
from app.db import SessionLocal
from app.jobs import PAYMENT_REMINDER, QUOTE_NUDGE, Worker
from app.models import Contractor, InboundMessage, Job, Milestone, OutboundMessage, Quote
from app.pipeline.gst import IST
from app.worker import build_handlers
from tests.conftest import PHONE
from tests.test_flow import CUST, _confirmed_with_phone

SCHEDULE = [{"name": "Advance", "percent": 40}, {"name": "Material delivery", "percent": 40, "aliases": ["carcass"]},
            {"name": "Handover", "percent": 20}]


def _set(**kw):
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        for k, v in kw.items():
            setattr(c, k, v)
        db.commit()


def _q(qid) -> Quote:
    with SessionLocal() as db:
        return db.get(Quote, qid)


def _ms(qid) -> list[Milestone]:
    with SessionLocal() as db:
        return db.query(Milestone).filter_by(quote_id=qid).order_by(Milestone.seq).all()


def _jobs(kind) -> list[Job]:
    with SessionLocal() as db:
        return db.query(Job).filter_by(kind=kind).order_by(Job.id).all()


def _invoices() -> list[Quote]:
    with SessionLocal() as db:
        return db.query(Quote).filter_by(kind="invoice").order_by(Quote.id).all()


def _templates(wa, name):
    return [o for k, o in wa.to(CUST) if k == "template" and o[0] == name]


async def _accepted(schedule=None, advance=None):
    """Quote confirmed, sent and accepted. Returns (wa, convo, quote_id)."""
    _set(milestones=schedule)
    wa, convo, qid = await _confirmed_with_phone(advance=advance)
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    await convo.handle(Inbound("a1", CUST, "button", button_id=f"accept:{_q(qid).public_token}"))
    return wa, convo, qid


async def _send_milestone_invoice(wa, convo, text, n):
    """Contractor names a stage, confirms the draft and taps send. Returns the invoice."""
    await convo.handle(Inbound(f"t{n}", PHONE, "text", text=text))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Invoice draft" in body, body
    await convo.handle(Inbound(f"c{n}", PHONE, "button", button_id=buttons[0][0]))
    inv = _invoices()[-1]
    await convo.handle(Inbound(f"s{n}", PHONE, "button", button_id=f"send:{inv.id}"))
    return _q(inv.id)


# ---------- quote nudges ----------
async def test_sent_quote_gets_day2_day5_nudges_until_accepted(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    sent_at = _q(qid).sent_at.replace(tzinfo=timezone.utc)
    jobs = _jobs(QUOTE_NUDGE)
    assert [j.payload for j in jobs] == [{"quote_id": qid, "n": 1}, {"quote_id": qid, "n": 2}]
    for job, days in zip(jobs, (2, 5)):
        run = job.run_at.replace(tzinfo=timezone.utc)
        assert run >= sent_at + timedelta(days=days) and run - sent_at < timedelta(days=days + 1)
        assert 10 <= run.astimezone(IST).hour < 19 and job.key == PHONE

    await convo.nudge_quote(qid, 1)
    [(name, comps)] = _templates(wa, "quote_reminder")
    q = _q(qid)
    assert [p["text"] for p in comps[0]["parameters"]] == ["Mr. Patil", q.number, "Test Interiors", "30,867"]
    assert comps[1]["parameters"][0]["payload"] == f"accept:{q.public_token}"
    await convo.nudge_quote(qid, 1)  # job retried after a successful send: no second message
    assert len(_templates(wa, "quote_reminder")) == 1

    # The reminder's Accept button works like the original template's
    await convo.handle(Inbound("a1", CUST, "button", button_id=f"accept:{q.public_token}"))
    assert _q(qid).status == "accepted"
    await convo.nudge_quote(qid, 2)
    assert len(_templates(wa, "quote_reminder")) == 1


async def test_no_nudge_after_customer_replied(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        # Explicit time: Windows' clock can stamp the reply with the same instant as sent_at
        sent_at = db.get(Quote, qid).sent_at
        db.add(InboundMessage(wa_message_id="cq1", from_phone=CUST, kind="text",
                              created_at=sent_at + timedelta(minutes=5)))
        db.commit()
    await convo.nudge_quote(qid, 1)
    assert _templates(wa, "quote_reminder") == []


async def test_scheduled_nudge_runs_through_the_worker(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    worker = Worker(build_handlers(convo))
    assert await worker.drain() == 0  # not due yet
    with SessionLocal() as db:
        db.query(Job).filter_by(kind=QUOTE_NUDGE).update({"run_at": datetime.now(timezone.utc) - timedelta(seconds=1)})
        db.commit()
    assert await worker.drain() == 2
    assert len(_templates(wa, "quote_reminder")) == 2
    assert {j.status for j in _jobs(QUOTE_NUDGE)} == {"done"}


async def test_view_ping_inside_window_only_and_reminder_failure_reverts_nothing(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    with SessionLocal() as db:
        wamid = db.query(OutboundMessage).one().wa_message_id
    await convo.handle_status(StatusUpdate(wamid, "read", CUST))
    assert "dekh liya" in wa.to(PHONE)[-1][1]

    await convo.nudge_quote(qid, 1)
    with SessionLocal() as db:
        nudge = db.query(OutboundMessage).filter_by(template="quote_reminder").one().wa_message_id
    before = len(wa.to(PHONE))
    await convo.handle_status(StatusUpdate(nudge, "failed", CUST, "131049"))
    assert _q(qid).status == "viewed" and len(wa.to(PHONE)) == before


async def test_view_outside_window_sends_no_paid_template(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    _set(last_inbound_at=datetime.now(timezone.utc) - timedelta(days=2))
    with SessionLocal() as db:
        wamid = db.query(OutboundMessage).one().wa_message_id
    before = len(wa.to(PHONE))
    await convo.handle_status(StatusUpdate(wamid, "read", CUST))
    assert _q(qid).status == "viewed" and len(wa.to(PHONE)) == before


# ---------- payment schedule + milestone invoices ----------
async def test_milestones_invoice_remind_and_paid(contractor):
    wa, convo, qid = await _accepted(schedule=SCHEDULE)
    ms = _ms(qid)
    assert [(m.name, m.percent, m.amount) for m in ms] == [
        ("Advance", D("40"), D("12347")), ("Material delivery", D("40"), D("12347")), ("Handover", D("20"), D("6173"))]
    # The customer is asked for the first milestone; the contractor sees the whole schedule
    assert "₹12,347" in wa.to(CUST)[-1][1] and "Advance" in wa.to(CUST)[-1][1]
    ping = wa.to(PHONE)[-1][1]
    assert "accept kar liya" in ping and "Payment schedule" in ping and "3. Handover 20% — ₹6,173" in ping

    inv = await _send_milestone_invoice(wa, convo, "kitchen ka carcass ho gaya", 1)
    assert inv.number.startswith("INV/") and inv.status == "sent" and inv.grand_total == D("12347")
    assert inv.customer_phone == CUST and inv.site_address == "Baner, Pune"
    assert "Material delivery (40%) as per quotation" in inv.lines[0]["description"] and inv.lines[0]["hsn_sac"] == ms[1].lines[0]["hsn_sac"]
    [(name, comps)] = _templates(wa, "invoice_sent")
    assert [p["text"] for p in comps[1]["parameters"]][4] == "Material delivery 40%, tax invoice"
    assert _ms(qid)[1].status == "invoiced" and _ms(qid)[1].invoice_id == inv.id
    assert [j.payload for j in _jobs(PAYMENT_REMINDER)] == [{"quote_id": inv.id, "n": 1}, {"quote_id": inv.id, "n": 2}]

    await convo.remind_payment(inv.id, 1)
    [(name, comps)] = _templates(wa, "payment_reminder")
    assert [p["text"] for p in comps[0]["parameters"]] == ["Mr. Patil", "12,347", "Test Interiors", f"invoice {inv.number}"]
    assert comps[1]["parameters"][0]["text"] == inv.public_token

    # The same stage again: already sent
    await convo.handle(Inbound("t2", PHONE, "text", text="carcass ho gaya"))
    assert "pehle hi bhej diya" in wa.sent[-1][1] and len(_invoices()) == 1

    # Two things are due from Patil (advance + material invoice): the contractor picks one
    await convo.handle(Inbound("p1", PHONE, "text", text="Patil ka paisa aa gaya"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Kiska payment" in body
    assert {b[0] for b in buttons} == {f"paid:{inv.id}", f"msp:{ms[0].id}"}
    await convo.handle(Inbound("p2", PHONE, "button", button_id=f"paid:{inv.id}"))
    assert _q(inv.id).status == "paid" and _q(inv.id).paid_at and _ms(qid)[1].status == "paid"
    assert "Reminder band" in wa.sent[-1][1]
    await convo.remind_payment(inv.id, 2)
    assert len(_templates(wa, "payment_reminder")) == 1

    with TestClient(__import__("app.main", fromlist=["app"]).app) as client:
        assert "Payment received" in client.get(f"/pay/{inv.public_token}").text


async def test_advance_paid_on_quote_page_then_invoiced_as_paid(contractor):
    wa, convo, qid = await _accepted(advance="40")
    ms = _ms(qid)
    assert [m.name for m in ms] == ["Advance", "Balance"]

    await convo.handle(Inbound("p1", PHONE, "text", text="advance aa gaya"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Advance 40%" in body and buttons[0] == (f"msp:{ms[0].id}", "✅ Haan, paid")
    await convo.handle(Inbound("p2", PHONE, "button", button_id=f"msp:{ms[0].id}"))
    assert _ms(qid)[0].status == "paid"
    kind, doc = wa.sent[-1]  # the receipt voucher, for the contractor to forward
    assert kind == "document" and doc.filename.startswith("Receipt-RV-") and doc.data.startswith(b"%PDF")
    assert "Agla stage: Balance 60%" in wa.captions[-1] and "Receipt RV/" in wa.captions[-1]
    from app.main import app
    with TestClient(app) as client:
        assert "Payment received" in client.get(f"/pay/{_q(qid).public_token}").text

    # The advance can still get its tax invoice; it goes out already paid, with no reminders
    inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    assert inv.status == "paid" and _jobs(PAYMENT_REMINDER) == []
    assert "pehle hi mil chuka" in wa.to(PHONE)[-1][1]

    inv2 = await _send_milestone_invoice(wa, convo, "kaam ho gaya", 2)
    assert inv2.status == "sent" and inv2.grand_total == _ms(qid)[1].amount
    assert sum(m.amount for m in _ms(qid)) - _q(qid).grand_total in (D("-1"), D("0"), D("1"))

    await convo.handle(Inbound("h1", PHONE, "text", text="hisaab"))
    assert "Baaki payment: ₹18,520" in wa.sent[-1][1] and inv2.number in wa.sent[-1][1]

    await convo.handle(Inbound("p3", PHONE, "text", text="paisa aa gaya"))
    await convo.handle(Inbound("p4", PHONE, "button", button_id=wa.sent[-1][1][1][0][0]))
    assert "poora payment aa gaya" in wa.sent[-1][1]
    await convo.handle(Inbound("h2", PHONE, "text", text="hisaab"))
    assert "Koi baaki payment nahi" in wa.sent[-1][1]


async def test_ambiguous_stage_asks_which_customer(contractor):
    wa, convo, q1 = await _accepted()
    # A second accepted quote for another customer
    with SessionLocal() as db:
        src = db.get(Quote, q1)
        q2 = Quote(contractor_id=src.contractor_id, kind="quote", status="accepted", number="Q/26-27/0099",
                   customer_name="Mrs. Joshi", customer_phone="919800000002", lines=src.lines,
                   grand_total=src.grand_total, public_token="tok2", accepted_at=datetime.now(timezone.utc))
        db.add(q2)
        db.commit()
        c = db.query(Contractor).one()
        convo._create_milestones(db, c, q2)
        db.commit()
        q2_id = q2.id
    await convo.handle(Inbound("t1", PHONE, "text", text="kaam ho gaya"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Kiska invoice" in body and len(buttons) == 2
    assert _invoices() == []

    await convo.handle(Inbound("t2", PHONE, "text", text="Joshi ka kaam ho gaya"))
    kind, (body, _) = wa.sent[-1]
    assert "Invoice draft" in body and "Mrs. Joshi" in body
    assert _ms(q2_id)[0].invoice_id == _invoices()[-1].id


async def test_stage_phrase_without_accepted_quote_is_a_new_quote(contractor):
    wa, convo, qid = await _confirmed_with_phone()  # confirmed, never accepted
    llm = convo.llm
    llm.replies = []
    before = len(llm.extract_calls)
    await convo.handle(Inbound("t1", PHONE, "text", text="carcass ho gaya"))
    assert len(llm.extract_calls) == before + 1  # went to the quote extractor


async def test_paid_with_nothing_due(contractor):
    wa, convo, _ = await _confirmed_with_phone()
    await convo.handle(Inbound("p1", PHONE, "text", text="paisa aa gaya"))
    assert "Koi baaki payment nahi" in wa.sent[-1][1]


async def test_cancelled_milestone_draft_can_be_restarted(contractor):
    wa, convo, qid = await _accepted(advance="40")
    await convo.handle(Inbound("t1", PHONE, "text", text="balance ka bill bhejo"))
    first = _invoices()[-1]
    await convo.handle(Inbound("x1", PHONE, "button", button_id=f"cancel:{first.id}"))
    await convo.handle(Inbound("t2", PHONE, "text", text="balance ka bill bhejo"))
    second = _invoices()[-1]
    assert second.id != first.id and second.status == "awaiting_confirm"
    assert _ms(qid)[1].invoice_id == second.id


def test_admin_validates_milestones(contractor):
    from app.main import app

    with TestClient(app) as client:
        base = {"wa_phone": PHONE, "business_name": "Test Interiors"}
        h = {"X-Admin-Token": "test-admin"}
        bad = client.post("/admin/contractors", json=base | {"milestones": [{"name": "A", "percent": 50}]}, headers=h)
        assert bad.status_code == 422 and "100" in bad.text
        ok = client.post("/admin/contractors", json=base | {"milestones": SCHEDULE}, headers=h)
        assert ok.status_code == 200
    with SessionLocal() as db:
        assert db.query(Contractor).one().milestones[1] == {"name": "Material delivery", "percent": "40",
                                                            "aliases": ["carcass"]}
