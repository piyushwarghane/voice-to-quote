"""Receipt vouchers (gst-rules rule 8, CGST Rule 50) for stages paid before their invoice."""

from decimal import Decimal as D

from fastapi.testclient import TestClient

from app import ledger, receipts
from app.conversation import Inbound
from app.db import SessionLocal
from app.models import Contractor, Milestone, Payment, Quote, ReceiptVoucher
from app.pdf.render import render_receipt_pdf
from app.pipeline.gst import financial_year
from tests.conftest import PHONE
from tests.test_dashboard import _client, _login
from tests.test_phase4 import _accepted, _ms, _q, _send_milestone_invoice, _set


def _vouchers() -> list[ReceiptVoucher]:
    with SessionLocal() as db:
        return db.query(ReceiptVoucher).order_by(ReceiptVoucher.id).all()


def _pay(milestone_id):
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        return ledger.mark_milestone_paid(db, c, milestone_id)


def _totals(rv):
    with SessionLocal() as db:
        c, q = db.query(Contractor).one(), db.get(Quote, rv.quote_id)
        return receipts.totals_of(c, q, rv)


async def test_advance_paid_before_invoice_gets_a_receipt_voucher(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    await convo.handle(Inbound("p1", PHONE, "text", text="advance aa gaya"))
    await convo.handle(Inbound("p2", PHONE, "button", button_id=f"msp:{adv.id}"))

    [rv] = _vouchers()
    assert rv.number == f"RV/{financial_year(rv.received_at)}/0001" and len(rv.number) <= 16
    assert rv.milestone_id == adv.id and rv.quote_id == qid and rv.amount == adv.amount
    t = _totals(rv)  # tax shown on the voucher = what the stage's invoice will charge
    assert t.doc_type == "tax_invoice" and not t.inter_state and t.cgst == t.sgst > 0
    assert t.grand_total == rv.amount

    kind, doc = wa.sent[-1]
    assert kind == "document" and doc.filename == f"Receipt-{rv.number.replace('/', '-')}.pdf"
    assert doc.data.startswith(b"%PDF") and "forward" in wa.captions[-1]
    assert _vouchers()[0].pdf_key  # stored on first render

    # The customer's pay page links it; the link works without a login
    from app.main import app
    with TestClient(app) as client:
        page = client.get(f"/pay/{_q(qid).public_token}").text
        assert f"/r/{rv.public_token}.pdf" in page and rv.number in page
        r = client.get(f"/r/{rv.public_token}.pdf")
        assert r.status_code == 200 and r.content.startswith(b"%PDF")
        assert client.get("/r/nope.pdf").status_code == 404


async def test_later_invoice_for_the_stage_refers_to_the_voucher(contractor, monkeypatch):
    import app.conversation as conv

    wa, convo, qid = await _accepted(advance="40")
    _pay(_ms(qid)[0].id)
    [rv] = _vouchers()
    seen = []
    real = conv.render_quote_pdf
    monkeypatch.setattr(conv, "render_quote_pdf", lambda c, q, t, extra=None: seen.append(extra) or real(c, q, t, extra))

    inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    assert inv.status == "paid"
    assert seen and seen[-1] and rv.number in seen[-1][0] and "Balance payable: Rs. 0.00" in seen[-1][0]
    with SessionLocal() as db:
        assert receipts.advance_note(db, _q(inv.id)) == seen[-1][0]
    assert len(_vouchers()) == 1  # the invoice doesn't issue another


async def test_no_voucher_when_the_invoice_was_sent_first(contractor):
    wa, convo, qid = await _accepted(advance="40")
    inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    await convo.handle(Inbound("p1", PHONE, "button", button_id=f"paid:{inv.id}"))
    assert _q(inv.id).status == "paid" and _vouchers() == []
    with SessionLocal() as db:
        assert receipts.advance_note(db, _q(inv.id)) is None


async def test_numbering_is_per_contractor_and_issue_is_idempotent(contractor):
    _, _, qid = await _accepted(advance="40")
    adv, bal = _ms(qid)
    _pay(adv.id)
    _pay(adv.id)  # already paid: nothing new
    _pay(bal.id)
    a, b = _vouchers()
    assert [a.number[-4:], b.number[-4:]] == ["0001", "0002"]
    with SessionLocal() as db:
        c, ms, q = db.query(Contractor).one(), db.get(Milestone, adv.id), db.get(Quote, qid)
        pay = db.get(Payment, a.payment_id)
        assert receipts.issue(db, c, ms, q, pay).id == a.id  # one voucher per payment


async def test_inter_state_site_uses_igst(contractor):
    _, _, qid = await _accepted(advance="40")
    with SessionLocal() as db:
        db.get(Quote, qid).site_state_code = "30"  # Goa site, Maharashtra contractor
        db.commit()
    _pay(_ms(qid)[0].id)
    t = _totals(_vouchers()[0])
    assert t.inter_state and t.igst > 0 and t.cgst == 0


async def test_composition_contractor_gets_a_receipt_without_tax(contractor):
    _set(gst_scheme="composition")
    _, _, qid = await _accepted(advance="40")
    _pay(_ms(qid)[0].id)
    rv = _vouchers()[0]
    t = _totals(rv)
    assert t.doc_type == "bill_of_supply" and t.cgst == t.sgst == t.igst == 0
    with SessionLocal() as db:
        c, q, ms = db.query(Contractor).one(), db.get(Quote, qid), db.get(Milestone, rv.milestone_id)
        assert render_receipt_pdf(c, q, ms, rv, t).startswith(b"%PDF")


async def test_dashboard_mark_received_issues_voucher_and_serves_it(contractor):
    _, _, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    client, wa = _client()
    with client:
        _login(client, wa)
        n = len(wa.sent)
        r = client.post(f"/api/payments/milestone/{adv.id}/paid").json()
        assert r["receipt"].startswith("RV/") and len(wa.sent) == n  # dashboard sends nothing
        [m, _] = client.get(f"/api/quotes/{qid}").json()["milestones"]
        assert [x["number"] for x in m["receipts"]] == [r["receipt"]] and m["received"] == m["amount"]
        pdf = client.get(f"/api/receipts/{m['receipts'][0]['id']}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        with SessionLocal() as db:  # someone else's voucher
            c2 = Contractor(wa_phone="919000000002", business_name="Other", state_code="27")
            db.add(c2)
            db.flush()
            q2 = Quote(contractor_id=c2.id, kind="quote", status="accepted", number="Q/1")
            db.add(q2)
            db.flush()
            m2 = Milestone(quote_id=q2.id, seq=1, name="Advance", percent=D("100"), amount=D("100"), lines=[])
            db.add(m2)
            db.flush()
            rv2 = ReceiptVoucher(contractor_id=c2.id, quote_id=q2.id, milestone_id=m2.id, number="RV/26-27/0001",
                                 amount=D("100"), lines=[], received_at=q2.created_at, public_token="tok-other")
            db.add(rv2)
            db.commit()
            other = rv2.id
        assert client.get(f"/api/receipts/{other}/pdf").status_code == 404
