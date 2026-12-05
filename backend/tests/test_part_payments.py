"""Part payments: a stage or invoice paid in several amounts. Each payment is a row; what's due is the
rest; a stage paid in parts before its invoice gets one receipt voucher per payment."""

from decimal import Decimal as D

import pytest

from app import ledger, receipts
from app.conversation import Inbound
from app.db import SessionLocal
from app.models import Contractor, Milestone, Payment, Quote, ReceiptVoucher
from app.pipeline.followups import spoken_amount
from app.pipeline.gst import compute_totals
from tests.conftest import PHONE
from tests.test_dashboard import _client, _login
from tests.test_phase4 import _accepted, _ms, _q, _send_milestone_invoice, _templates

SMS = "Money Received - INR {amt} in your HDFC Bank A/c xx1234 on 04-12-26 by A/c linked to VPA rahul.patil@okhdfcbank (UPI Ref No {ref})."


def _vouchers() -> list[ReceiptVoucher]:
    with SessionLocal() as db:
        return db.query(ReceiptVoucher).order_by(ReceiptVoucher.id).all()


def _payments() -> list[Payment]:
    with SessionLocal() as db:
        return db.query(Payment).order_by(Payment.id).all()


def _remaining(ms_id) -> D:
    with SessionLocal() as db:
        return ledger.milestone_remaining(db, db.get(Milestone, ms_id))


@pytest.mark.parametrize("text, amount", [
    ("Patil ka 10000 aaya", D("10000")), ("10,000 mila", D("10000")), ("Patil ka 10k aaya", D("10000")),
    ("10 hazaar mila", D("10000")), ("1.5 lakh aaya", D("150000")), ("Rs.5,000 aaya", D("5000")),
    ("₹12,347.50 mila", D("12347.50")),
    ("paisa aa gaya", None), ("advance aa gaya", None), ("2 log ka", None), ("Q/26-27/0007 ka paisa", None),
])
def test_spoken_amount(text, amount):
    assert spoken_amount(text) == amount


async def test_advance_paid_in_two_parts_with_two_receipts(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]  # ₹12,347

    # 1st part: ₹10,000 by forwarded SMS -> part button
    await convo.handle(Inbound("u1", PHONE, "text", text=SMS.format(amt="10,000.00", ref="433900000001")))
    _, (body, buttons) = wa.sent[-1]
    assert buttons[0] == (f"pp:m:{adv.id}:10000.00:433900000001", "✅ ₹10,000 mark karo")
    await convo.handle(Inbound("u2", PHONE, "button", button_id=buttons[0][0]))
    assert _ms(qid)[0].status == "pending" and _remaining(adv.id) == D("2347")
    kind, doc = wa.sent[-1]
    assert kind == "document" and "₹10,000 mila. Baaki ₹2,347" in wa.captions[-1]
    [rv1] = _vouchers()
    assert rv1.amount == D("10000") and rv1.payment_id == _payments()[0].id
    with SessionLocal() as db:  # the voucher's tax split adds up to what was received
        c, q = db.query(Contractor).one(), db.get(Quote, qid)
        t = receipts.totals_of(c, q, rv1)
        assert abs(t.grand_total - t.round_off - D("10000")) < D("1") and t.cgst > 0
        assert all(ln["description"].startswith("Part payment towards") for ln in rv1.lines)

    # What's owed now shows the rest everywhere
    await convo.handle(Inbound("h1", PHONE, "text", text="hisaab"))
    assert "₹2,347 baaki (₹10,000 mil chuka)" in wa.sent[-1][1]
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as client:
        page = client.get(f"/pay/{_q(qid).public_token}").text
        assert "am=2347.00" in page and "₹10,000.00 received" in page and rv1.number in page

    # 2nd part: typed with an amount -> exact match on the rest
    await convo.handle(Inbound("u3", PHONE, "text", text="Patil ka 2347 aaya"))
    _, (body, buttons) = wa.sent[-1]
    assert buttons[0] == (f"pp:m:{adv.id}:2347.00", "✅ Haan, paid")
    await convo.handle(Inbound("u4", PHONE, "button", button_id=buttons[0][0]))
    assert _ms(qid)[0].status == "paid" and "Paid. Reminder band" in wa.captions[-1]
    rv1, rv2 = _vouchers()
    assert rv1.amount + rv2.amount == adv.amount and rv2.number.endswith("0002")
    assert rv2.lines == adv.lines or rv2.amount != adv.amount  # a part: its share, not the frozen lines

    # The stage's invoice lists both vouchers and goes out already paid
    import app.conversation as conv
    seen = []
    real = conv.render_quote_pdf
    conv.render_quote_pdf = lambda c, q, t, extra=None: seen.append(extra) or real(c, q, t, extra)
    try:
        inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    finally:
        conv.render_quote_pdf = real
    assert inv.status == "paid"
    note = seen[-1][0]
    assert rv1.number in note and rv2.number in note and "Receipt Vouchers" in note and "Balance payable: Rs. 0.00" in note


async def test_part_payment_on_a_sent_invoice_and_reminder_asks_the_rest(contractor):
    wa, convo, qid = await _accepted(advance="40")
    inv = await _send_milestone_invoice(wa, convo, "advance ka bill bhejo", 1)
    await convo.handle(Inbound("u1", PHONE, "text", text=SMS.format(amt="5,000.00", ref="433900000002")))
    _, (body, buttons) = wa.sent[-1]
    await convo.handle(Inbound("u2", PHONE, "button", button_id=buttons[0][0]))
    assert _q(inv.id).status == "sent" and "Baaki ₹7,347" in wa.sent[-1][1]
    assert _vouchers() == []  # invoice already issued: no receipt voucher

    await convo.remind_payment(inv.id, 1)
    [(name, comps)] = _templates(wa, "payment_reminder")
    assert comps[0]["parameters"][1]["text"] == "7,347"  # the reminder asks only for the rest

    await convo.handle(Inbound("u3", PHONE, "button", button_id=f"paid:{inv.id}"))  # the rest
    assert _q(inv.id).status == "paid" and _ms(qid)[0].status == "paid"
    assert [p.amount for p in _payments()] == [D("5000"), D("7347")]


async def test_more_than_due_settles_the_due(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    await convo.handle(Inbound("u1", PHONE, "text", text=SMS.format(amt="15,000.00", ref="433900000003")))
    _, (body, buttons) = wa.sent[-1]
    assert "sirf ₹12,347 baaki" in body and buttons[0][0] == f"pp:m:{adv.id}:12347.00:433900000003"


async def test_record_payment_rules(contractor):
    _, _, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        with pytest.raises(ledger.PaymentError):
            ledger.record_payment(db, c, "milestone", adv.id, D("0"))
        with pytest.raises(ledger.PaymentError, match="Only ₹12,347 is due"):
            ledger.record_payment(db, c, "milestone", adv.id, D("20000"))
        r = ledger.record_payment(db, c, "milestone", adv.id, D("12346.50"))  # within the ₹1 slack: settled
        assert r.completed and r.remaining == 0
        assert ledger.record_payment(db, c, "milestone", adv.id).already


def test_share_lines_split_mixed_slabs():
    lines = [{"description": "Work", "hsn_sac": "9954", "gst_rate": "18", "amount": "48000.00"},
             {"description": "Panels", "hsn_sac": "8541", "gst_rate": "5", "amount": "12000.00"}]
    total = compute_totals(lines, "27", None, "regular").grand_total  # 69,240
    part = receipts.share_lines(lines, total, D("20000"))
    t = compute_totals(part, "27", None, "regular")
    assert abs(t.grand_total - t.round_off - D("20000")) < D("0.05")
    assert [ln["gst_rate"] for ln in part] == ["18", "5"]


async def test_dashboard_records_a_part_payment(contractor):
    _, _, qid = await _accepted(advance="40")
    adv = _ms(qid)[0]
    client, wa = _client()
    with client:
        _login(client, wa)
        n = len(wa.sent)
        assert client.post(f"/api/payments/milestone/{adv.id}/paid", json={"amount": "abc"}).status_code == 400
        assert client.post(f"/api/payments/milestone/{adv.id}/paid", json={"amount": "99999"}).status_code == 400
        r = client.post(f"/api/payments/milestone/{adv.id}/paid", json={"amount": "5,000"}).json()
        assert r["completed"] is False and r["received"] == "5000.00" and r["remaining"] == "7347.00"
        assert r["receipt"].startswith("RV/") and len(wa.sent) == n  # the dashboard sends nothing

        p = client.get("/api/payments").json()
        [due] = [d for d in p["dues"] if d["ref_id"] == adv.id]
        assert (due["amount"], due["total"], due["received"]) == ("7347.00", "12347.00", "5000.00")
        assert p["recent_paid"][0]["amount"] == "5000.00"
        [m, _] = client.get(f"/api/quotes/{qid}").json()["milestones"]
        assert m["received"] == "5000.00" and m["status"] == "pending" and len(m["receipts"]) == 1

        r = client.post(f"/api/payments/milestone/{adv.id}/paid").json()  # no amount: the rest
        assert r["completed"] and r["received"] == "7347.00"
        assert _ms(qid)[0].status == "paid" and len(_vouchers()) == 2


@pytest.mark.parametrize("text, paid", [
    ("Patil ka 2347 aaya", True), ("10k mila", True), ("5,000 rupay aa gaye", True), ("2347 jama", True),
    ("2 aaye", False), ("kitchen 120 sqft mila", False), ("teen khidki", False),
])
def test_amount_then_received_word_is_a_payment(text, paid):
    from app.pipeline.followups import is_paid

    assert is_paid(text) is paid


@pytest.mark.parametrize("scheme", ["unregistered", "composition"])
def test_share_lines_without_gst_scheme_keeps_the_amount_received(scheme):
    """Live bug 2026-12-05: an unregistered contractor's ₹1 receipt showed a 0.85 line (18% split out)."""
    lines = [{"description": "Work", "hsn_sac": "", "gst_rate": "18", "amount": "200000.00"},
             {"description": "Ceiling", "hsn_sac": "", "gst_rate": "18", "amount": "29200.00"}]
    total = compute_totals(lines, "27", None, scheme).grand_total  # ₹2,29,200: no tax on a bill of supply
    one = receipts.share_lines(lines, total, D("1"), taxed=False)
    assert sum(D(ln["amount"]) for ln in one) == D("1.00")
    part = receipts.share_lines(lines, total, D("10000"), taxed=False)
    assert [ln["amount"] for ln in part] == ["8726.00", "1274.00"]  # 10,000 × 2,00,000 / 2,29,200 = 8,726.00
    t = compute_totals(part, "27", None, scheme)
    assert t.cgst == t.sgst == t.igst == 0 and t.grand_total == D("10000")


async def test_unregistered_part_payment_receipt_line_is_the_amount_received(contractor):
    with SessionLocal() as db:
        c = db.query(Contractor).one()
        c.gst_scheme, c.gstin = "unregistered", None
        db.commit()
    wa, convo, qid = await _accepted()  # one full payment, no advance
    ms = _ms(qid)[0]
    with SessionLocal() as db:
        ledger.record_payment(db, db.query(Contractor).one(), "milestone", ms.id, D("1"))
    [rv] = _vouchers()
    assert sum(D(ln["amount"]) for ln in rv.lines) == D("1.00") and rv.amount == D("1")
