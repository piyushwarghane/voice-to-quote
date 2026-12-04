"""Quote lifecycle after sending: expiry (QUOTE_VALID_DAYS), rejection (contractor on WhatsApp or the
dashboard, customer on the pay page) and renewal."""

from datetime import datetime, timedelta, timezone

import pytest

from app import lifecycle
from app.config import settings
from app.conversation import Inbound
from app.db import SessionLocal
from app.jobs import QUOTE_EXPIRE
from app.ledger import payments_due
from app.metrics import contractor_metrics
from app.models import Contractor, OutboundMessage, Quote
from app.pipeline.followups import business_hours
from tests.conftest import PHONE
from tests.test_dashboard import _client, _login
from tests.test_flow import CUST, _confirmed_with_phone
from tests.test_phase4 import _accepted, _jobs, _q, _set, _templates


def _now():
    return datetime.now(timezone.utc)


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _sent():
    """Quote confirmed and sent to the customer. Returns (wa, convo, quote_id)."""
    wa, convo, qid = await _confirmed_with_phone()
    await convo.handle(Inbound("s1", PHONE, "button", button_id=f"send:{qid}"))
    return wa, convo, qid


def _past_expiry(qid):
    with SessionLocal() as db:
        db.get(Quote, qid).expires_at = _now() - timedelta(minutes=1)
        db.commit()


# ---------------- expiry ----------------
async def test_send_sets_expiry_and_schedules_the_expiry_job(contractor):
    _, _, qid = await _sent()
    q = _q(qid)
    assert q.status == "sent"
    assert abs(_aware(q.expires_at) - (_aware(q.sent_at) + timedelta(days=settings.quote_valid_days))) < timedelta(seconds=1)
    [job] = _jobs(QUOTE_EXPIRE)
    assert job.payload == {"quote_id": qid}
    assert _aware(job.run_at) == business_hours(_aware(q.expires_at))  # may ping the contractor: daytime only


async def test_expiry_job_is_a_noop_before_expiry_then_expires_and_pings_inside_window(contractor):
    wa, convo, qid = await _sent()
    await convo.expire_quote(qid)
    assert _q(qid).status == "sent"  # not due yet (e.g. renewed: a newer job covers the new date)

    _past_expiry(qid)
    await convo.expire_quote(qid)
    q = _q(qid)
    assert q.status == "expired" and q.expired_at
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "expire" in body and buttons[0] == (f"renew:{qid}", "♻️ Renew karo")
    assert wa.to(CUST)[-1][1][0] == "quote_sent"  # the customer is not told

    await convo.nudge_quote(qid, 1)  # reminders stop once expired
    assert _templates(wa, "quote_reminder") == []


async def test_expiry_outside_window_sends_no_paid_template(contractor):
    wa, convo, qid = await _sent()
    _set(last_inbound_at=_now() - timedelta(days=2))
    _past_expiry(qid)
    n = len(wa.sent)
    await convo.expire_quote(qid)
    assert _q(qid).status == "expired" and len(wa.sent) == n


async def test_accept_after_the_date_counts_as_expired_even_before_the_job_runs(contractor):
    wa, convo, qid = await _sent()
    _past_expiry(qid)  # the job is scheduled for business hours, a little later
    await convo.handle(Inbound("c1", CUST, "button", button_id=f"accept:{_q(qid).public_token}"))
    assert _q(qid).status == "expired" and "expire" in wa.to(CUST)[-1][1]


async def test_accepted_quote_never_expires(contractor):
    wa, convo, qid = await _accepted()
    _past_expiry(qid)
    await convo.expire_quote(qid)
    assert _q(qid).status == "accepted"


async def test_late_accept_offers_renew_then_accept_works(contractor):
    wa, convo, qid = await _sent()
    token = _q(qid).public_token
    _past_expiry(qid)
    await convo.expire_quote(qid)

    await convo.handle(Inbound("c1", CUST, "button", button_id=f"accept:{token}"))
    assert _q(qid).status == "expired"
    assert "expire" in wa.to(CUST)[-1][1]  # customer told it expired
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "accept karna chahte" in body and buttons[0][0] == f"renew:{qid}"

    await convo.handle(Inbound("r1", PHONE, "button", button_id=f"renew:{qid}"))
    q = _q(qid)
    assert q.status == "sent" and q.expired_at is None and _aware(q.expires_at) > _now() + timedelta(days=14)
    assert len(_jobs(QUOTE_EXPIRE)) == 2 and "Renew" not in wa.sent[-1][1] and "valid" in wa.sent[-1][1]

    await convo.handle(Inbound("c2", CUST, "button", button_id=f"accept:{token}"))
    assert _q(qid).status == "accepted"


# ---------------- rejected by the contractor (WhatsApp) ----------------
async def test_contractor_marks_quote_rejected_without_messaging_customer(contractor):
    wa, convo, qid = await _sent()
    to_customer = len(wa.to(CUST))
    await convo.handle(Inbound("t1", PHONE, "text", text="Patil ne mana kar diya"))
    kind, (body, buttons) = wa.sent[-1]
    assert kind == "buttons" and "Rejected mark karun" in body and buttons[0][0] == f"rej:{qid}"
    assert _q(qid).status == "sent"  # only after the tap

    await convo.handle(Inbound("t2", PHONE, "button", button_id=f"rej:{qid}"))
    q = _q(qid)
    assert q.status == "rejected" and q.rejected_by == "contractor" and q.rejected_at
    assert "rejected mark kiya" in wa.sent[-1][1]
    assert len(wa.to(CUST)) == to_customer  # the customer gets nothing

    await convo.nudge_quote(qid, 1)
    assert _templates(wa, "quote_reminder") == []
    await convo.handle(Inbound("t3", PHONE, "button", button_id=f"rej:{qid}"))  # double tap
    assert "pehle hi rejected" in wa.sent[-1][1]


async def test_rejection_phrase_picks_the_named_customer_among_several(contractor):
    wa, convo, qid = await _sent()
    with SessionLocal() as db:  # a second sent quote for another customer
        c = db.query(Contractor).one()
        other = Quote(contractor_id=c.id, kind="quote", status="viewed", number="Q/26-27/0099",
                      customer_name="Mrs. Joshi", grand_total=1000, sent_at=_now(), public_token="tok-joshi")
        db.add(other)
        db.commit()
        other_id = other.id
    await convo.handle(Inbound("t1", PHONE, "text", text="Joshi ne mana kar diya"))
    kind, (body, buttons) = wa.sent[-1]
    assert buttons[0][0] == f"rej:{other_id}" and "Joshi" in body

    await convo.handle(Inbound("t2", PHONE, "text", text="kaam nahi mila"))  # no name: list both
    kind, (body, buttons) = wa.sent[-1]
    assert {b[0] for b in buttons} == {f"rej:{qid}", f"rej:{other_id}"}


async def test_rejection_phrase_without_a_sent_quote_is_a_new_quote(contractor):
    from tests.test_flow import FakeLLM, make, window_extraction

    llm = FakeLLM(window_extraction())
    wa, convo = make(llm)
    await convo.handle(Inbound("t1", PHONE, "text", text="order cancel hua, naya kaam: teen khidki"))
    assert len(llm.extract_calls) == 1


async def test_cannot_reject_an_accepted_quote(contractor):
    wa, convo, qid = await _accepted()
    await convo.handle(Inbound("t1", PHONE, "button", button_id=f"rej:{qid}"))
    assert _q(qid).status == "accepted" and "reject nahi ho sakta" in wa.sent[-1][1]


# ---------------- rejected by the customer (pay page) ----------------
async def test_customer_declines_on_pay_page(contractor):
    from fastapi.testclient import TestClient

    from app import main

    wa, convo, qid = await _sent()
    token = _q(qid).public_token
    main.app.state.conversation = convo
    with TestClient(main.app) as client:
        page = client.get(f"/pay/{token}").text
        assert "Not interested?" in page and f'action="/pay/{token}/decline"' in page

        r = client.post(f"/pay/{token}/decline", data={"reason": "Price is too high"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/pay/{token}"
        q = _q(qid)
        assert q.status == "rejected" and q.rejected_by == "customer" and q.reject_reason == "Price is too high"
        kind, (body, buttons) = wa.sent[-1]
        assert kind == "buttons" and "mana kar diya" in body and "Price is too high" in body
        assert buttons[0][0] == f"renew:{qid}"

        page = client.get(f"/pay/{token}").text
        assert "not interested" in page and "upi://pay" not in page and "Not interested?" not in page

        n = len(wa.sent)
        client.post(f"/pay/{token}/decline", data={"reason": ""})  # again: nothing new
        assert len(wa.sent) == n
        assert client.post("/pay/nope/decline", data={}).status_code == 404


async def test_pay_page_for_expired_and_accepted_quotes(contractor):
    from fastapi.testclient import TestClient

    from app import main

    wa, convo, qid = await _sent()
    token = _q(qid).public_token
    _past_expiry(qid)
    await convo.expire_quote(qid)
    main.app.state.conversation = convo
    with TestClient(main.app) as client:
        page = client.get(f"/pay/{token}").text
        assert "expired" in page and "upi://pay" not in page and "Not interested?" not in page
        # Declining an expired quote is allowed (it just closes it)
        client.post(f"/pay/{token}/decline", data={})
        assert _q(qid).status == "rejected"


# ---------------- dashboard ----------------
async def test_dashboard_reject_and_renew(contractor):
    _, _, qid = await _sent()
    client, wa = _client()
    with client:
        _login(client, wa)
        d = client.get(f"/api/quotes/{qid}").json()
        assert d["can_reject"] and not d["can_renew"] and d["expires_at"]

        n = len(wa.sent)
        assert client.post(f"/api/quotes/{qid}/reject").json()["status"] == "rejected"
        d = client.get(f"/api/quotes/{qid}").json()
        assert d["status"] == "rejected" and d["rejected_by"] == "contractor" and d["can_renew"]
        assert len(wa.sent) == n  # the dashboard never messages anyone

        r = client.post(f"/api/quotes/{qid}/renew")
        assert r.status_code == 200 and r.json()["status"] == "sent"
        assert client.post(f"/api/quotes/{qid}/renew").status_code == 409  # already open

        with SessionLocal() as db:  # someone else's quote
            c2 = Contractor(wa_phone="919000000002", business_name="Other", state_code="27")
            db.add(c2)
            db.flush()
            q2 = Quote(contractor_id=c2.id, kind="quote", status="sent", number="Q/1", sent_at=_now())
            db.add(q2)
            db.commit()
            other = q2.id
        assert client.post(f"/api/quotes/{other}/reject").status_code == 404


async def test_dashboard_cannot_reject_accepted_or_invoices(contractor):
    _, _, qid = await _accepted()
    client, wa = _client()
    with client:
        _login(client, wa)
        r = client.post(f"/api/quotes/{qid}/reject")
        assert r.status_code == 409 and "accepted" in r.json()["detail"]


# ---------------- money and metrics ----------------
async def test_rejected_quote_counts_as_sent_but_owes_nothing(contractor):
    wa, convo, qid = await _sent()
    await convo.handle(Inbound("t2", PHONE, "button", button_id=f"rej:{qid}"))
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        assert payments_due(db, c) == []
        m = contractor_metrics(db, c)
        assert m["quotes_sent"] == 1 and m["quotes_accepted"] == 0 and m["accept_rate"] == 0


# ---------------- rules ----------------
def test_lifecycle_rules():
    q = Quote(kind="quote", status="accepted")
    with pytest.raises(lifecycle.LifecycleError):
        lifecycle.reject(q, by="contractor")
    with pytest.raises(lifecycle.LifecycleError):
        lifecycle.reject(Quote(kind="invoice", status="sent"), by="contractor")
    with pytest.raises(lifecycle.LifecycleError):
        lifecycle.renew(None, None, Quote(kind="quote", status="sent"))
    q = Quote(kind="quote", status="viewed", sent_at=_now() - timedelta(days=settings.quote_valid_days + 1))
    assert lifecycle.expire_if_due(q) and q.status == "expired"  # sent before expiry existed: from sent_at
    assert not lifecycle.expire_if_due(Quote(kind="invoice", status="sent", sent_at=_now() - timedelta(days=99)))
    q = Quote(kind="quote", status="sent")
    assert lifecycle.reject(q, by="customer", reason="  x" * 200) and len(q.reject_reason) == 200
    assert not lifecycle.reject(q, by="customer")  # already rejected


async def test_outbound_messages_unchanged_by_lifecycle(contractor):
    wa, convo, qid = await _sent()
    await convo.handle(Inbound("t2", PHONE, "button", button_id=f"rej:{qid}"))
    with SessionLocal() as db:
        assert [m.template for m in db.query(OutboundMessage).all()] == ["quote_sent"]
