"""Phase 5: dashboard API (WhatsApp-code login, scoped data, rate-card editing, settings, payments)
and pilot metrics."""

import re
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import main
from app.conversation import Conversation, Inbound
from app.db import SessionLocal
from app.models import Contractor, LoginCode, Quote, RateItem
from tests.conftest import PHONE
from tests.test_flow import CUST, FakeLLM, FakeWA, _confirmed_with_phone, no_stt, window_extraction
from tests.test_phase4 import _accepted, _ms, _q

ADMIN = {"X-Admin-Token": "test-admin"}


def _client(wa=None) -> tuple[TestClient, FakeWA]:
    wa = wa or FakeWA()
    main.app.state.conversation = Conversation(wa, FakeLLM(window_extraction()), no_stt)
    return TestClient(main.app), wa


def _set_contractor(**kw):
    with SessionLocal() as db:
        c = db.query(Contractor).filter_by(wa_phone=PHONE).one()
        for k, v in kw.items():
            setattr(c, k, v)
        db.commit()


def _code_from(wa: FakeWA) -> str:
    kind, payload = wa.sent[-1]
    if kind == "text":
        return re.search(r"\*(\d{6})\*", payload).group(1)
    name, comps = payload
    assert name == "login_otp"
    return comps[0]["parameters"][0]["text"]


def _login(client: TestClient, wa: FakeWA, phone="98111 22233") -> None:
    assert client.post("/api/auth/request-code", json={"phone": phone}).status_code == 200
    r = client.post("/api/auth/verify", json={"phone": phone, "code": _code_from(wa)})
    assert r.status_code == 200, r.text


# ---------------- login ----------------
def test_login_inside_window_by_text_outside_by_template(contractor):
    client, wa = _client()
    with client:
        _set_contractor(last_inbound_at=datetime.now(timezone.utc) - timedelta(hours=1))
        client.post("/api/auth/request-code", json={"phone": "+91 98111 22233"})
        assert wa.sent[-1][0] == "text" and "login code" in wa.sent[-1][1]

        _set_contractor(last_inbound_at=datetime.now(timezone.utc) - timedelta(days=2))
        client.post("/api/auth/request-code", json={"phone": "9811122233"})
        name, comps = wa.sent[-1][1]
        code = comps[0]["parameters"][0]["text"]
        assert name == "login_otp" and comps[1]["parameters"][0]["text"] == code  # copy-code button

        assert client.get("/api/me").status_code == 401
        r = client.post("/api/auth/verify", json={"phone": "9811122233", "code": code})
        assert r.status_code == 200 and "vq_session" in r.cookies
        me = client.get("/api/me").json()
        assert me["wa_phone"] == PHONE and me["business_name"] == "Test Interiors" and me["rate_items"] > 0

        # Codes work once
        assert client.post("/api/auth/verify", json={"phone": "9811122233", "code": code}).status_code == 400

        client.post("/api/auth/logout")
        assert client.get("/api/me").status_code == 401


def test_unknown_number_gets_same_answer_and_no_message(contractor):
    client, wa = _client()
    with client:
        r = client.post("/api/auth/request-code", json={"phone": "9000000001"})
        assert r.status_code == 200 and wa.sent == []
        assert client.post("/api/auth/request-code", json={"phone": "12345"}).status_code == 422


def test_wrong_codes_burn_the_code_and_new_code_replaces_old(contractor):
    client, wa = _client()
    with client:
        client.post("/api/auth/request-code", json={"phone": PHONE[2:]})
        first = _code_from(wa)
        client.post("/api/auth/request-code", json={"phone": PHONE[2:]})
        second = _code_from(wa)
        if first != second:  # only the newest code works
            assert client.post("/api/auth/verify", json={"phone": PHONE[2:], "code": first}).status_code == 400
        wrong = "000000" if second != "000000" else "111111"
        for _ in range(5):
            assert client.post("/api/auth/verify", json={"phone": PHONE[2:], "code": wrong}).json()["detail"]
        r = client.post("/api/auth/verify", json={"phone": PHONE[2:], "code": second})
        assert r.status_code == 400 and "expired" in r.json()["detail"]


def test_login_codes_are_rate_limited_and_expire(contractor):
    client, wa = _client()
    with client:
        for _ in range(5):
            assert client.post("/api/auth/request-code", json={"phone": PHONE[2:]}).status_code == 200
        assert client.post("/api/auth/request-code", json={"phone": PHONE[2:]}).status_code == 429
        code = _code_from(wa)
        with SessionLocal() as db:
            row = db.query(LoginCode).order_by(LoginCode.id.desc()).first()
            assert code not in row.code_hash  # only a hash is stored
            row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
        assert client.post("/api/auth/verify", json={"phone": PHONE[2:], "code": code}).status_code == 400


def test_send_failure_is_reported(contractor):
    wa = FakeWA()
    wa.fail_templates = True
    client, _ = _client(wa)
    with client:
        assert client.post("/api/auth/request-code", json={"phone": PHONE[2:]}).status_code == 502


# ---------------- data is scoped to the logged-in contractor ----------------
async def test_quotes_list_detail_pdf_and_isolation(contractor):
    wa, convo, qid = await _confirmed_with_phone()
    with SessionLocal() as db:
        other = Contractor(wa_phone="919800000002", business_name="Other", state_code="27")
        db.add(other)
        db.flush()
        db.add(Quote(contractor_id=other.id, status="confirmed", number="Q/26-27/0001", customer_name="Secret"))
        db.commit()
        other_qid = db.query(Quote).filter_by(customer_name="Secret").one().id

    client, wa2 = _client()
    with client:
        assert client.get("/api/quotes").status_code == 401
        _login(client, wa2)
        items = client.get("/api/quotes").json()["items"]
        assert [i["id"] for i in items] == [qid]
        assert items[0]["total"] == "30867.00" and items[0]["status"] == "confirmed"
        assert datetime.fromisoformat(items[0]["created_at"]).tzinfo is not None  # never a bare timestamp
        assert client.get("/api/quotes", params={"q": "patil"}).json()["items"]
        assert client.get("/api/quotes", params={"q": "43210"}).json()["items"]  # customer phone digits
        assert client.get("/api/quotes", params={"q": "nobody"}).json()["items"] == []
        assert client.get("/api/quotes", params={"kind": "invoice"}).json()["items"] == []

        d = client.get(f"/api/quotes/{qid}").json()
        assert d["lines"][0]["description"] == "Aluminium sliding window"
        assert d["totals"]["grand_total"] == "30867.00" and d["totals"]["cgst"] == d["totals"]["sgst"]
        assert d["readbacks"] == 1 and d["has_pdf"] and d["pay_url"].endswith(_q(qid).public_token)
        assert client.get(f"/api/quotes/{qid}/pdf").content.startswith(b"%PDF")

        assert client.get(f"/api/quotes/{other_qid}").status_code == 404
        assert client.get(f"/api/quotes/{other_qid}/pdf").status_code == 404


async def test_customers_and_payments_and_mark_paid(contractor):
    wa, convo, qid = await _accepted(advance="40")
    adv, bal = _ms(qid)
    client, wa2 = _client()
    with client:
        _login(client, wa2)
        [cust] = client.get("/api/customers").json()["items"]
        assert cust["phone"] == CUST and cust["name"] == "Mr. Patil" and cust["accepted"] == 1
        assert cust["due"] == str(adv.amount)

        p = client.get("/api/payments").json()
        assert p["total_due"] == str(adv.amount)
        [due] = p["dues"]
        assert (due["kind"], due["ref_id"]) == ("milestone", adv.id) and "Advance 40%" in due["label"]
        assert [u["milestone_id"] for u in p["upcoming"]] == [bal.id]

        r = client.post(f"/api/payments/milestone/{adv.id}/paid").json()
        assert r["ok"] and r["already_paid"] is False and r["receipt"].startswith("RV/")  # paid before its invoice
        assert client.post(f"/api/payments/milestone/{adv.id}/paid").json()["already_paid"] is True
        assert _ms(qid)[0].status == "paid"
        p = client.get("/api/payments").json()
        assert [d["ref_id"] for d in p["dues"]] == [bal.id]  # the balance is next
        assert p["recent_paid"][0]["label"].startswith("Advance")
        assert client.post("/api/payments/invoice/999/paid").status_code == 409
        assert client.post("/api/payments/bogus/1/paid").status_code == 404
        # Marking paid sends nothing to the customer
        assert all(to != CUST for to, _, _ in wa2.log)

        s = client.get("/api/stats").json()
        assert s["quotes_sent"] == 1 and s["quotes_accepted"] == 1 and s["accept_rate"] == 1.0
        assert s["avg_corrections"] == 0 and s["median_days_to_advance"] is not None
        assert s["collected_30d"] == str(adv.amount)


# ---------------- rate card ----------------
def test_rate_card_save_keeps_ids_adds_and_deletes(contractor):
    client, wa = _client()
    with client:
        _login(client, wa)
        card = client.get("/api/rate-card").json()
        rows = card["items"]
        assert "sqft" in card["uoms"] and len(rows) > 2
        keep, drop = rows[0], rows[1]
        keep["rate"] = "999.50"
        keep["aliases"] = ["naya naam"]
        new = {"name": "Wallpaper", "aliases": [], "category": "Decor", "uom": "sqft", "rate": "85",
               "hsn_sac": "4814", "gst_rate": "18"}
        body = [keep, new] + rows[2:]
        saved = client.put("/api/rate-card", json={"items": body}).json()["items"]
        by_name = {r["name"]: r for r in saved}
        assert by_name[keep["name"]]["id"] == keep["id"] and by_name[keep["name"]]["rate"] == "999.50"
        assert by_name[keep["name"]]["aliases"] == ["naya naam"]
        assert by_name["Wallpaper"]["id"] and drop["name"] not in by_name
        with SessionLocal() as db:
            assert db.query(RateItem).count() == len(rows)


def test_rate_card_validation_reports_rows(contractor):
    client, wa = _client()
    with client:
        _login(client, wa)
        before = client.get("/api/rate-card").json()["items"]
        bad = [
            {"name": "", "uom": "sqft", "rate": "10"},
            {"name": "Tile", "uom": "bags", "rate": "abc", "gst_rate": "180"},
            {"name": "Paint", "uom": "sqft", "rate": "12.345"},
            {"name": "paint", "uom": "sqft", "rate": "12"},
        ]
        r = client.put("/api/rate-card", json={"items": bad})
        assert r.status_code == 422
        errs = {(e["row"], e["field"]) for e in r.json()["errors"]}
        assert errs == {(0, "name"), (1, "uom"), (1, "rate"), (1, "gst_rate"), (2, "rate"), (3, "name")}
        assert client.get("/api/rate-card").json()["items"] == before  # nothing saved


def test_rate_card_csv_export_and_parse_roundtrip(contractor):
    client, wa = _client()
    with client:
        _login(client, wa)
        csv_text = client.get("/api/rate-card.csv").content.decode("utf-8-sig")
        assert csv_text.splitlines()[0] == "name,aliases,category,uom,rate,hsn_sac,gst_rate"
        r = client.post("/api/rate-card/parse-csv", files={"file": ("card.csv", csv_text.encode(), "text/csv")})
        parsed = r.json()["items"]
        current = client.get("/api/rate-card").json()["items"]
        assert [(p["name"], p["rate"], p["uom"]) for p in parsed] == [(c["name"], c["rate"], c["uom"]) for c in current]
        assert all(p["id"] is None for p in parsed)  # a preview: nothing saved
        bad = client.post("/api/rate-card/parse-csv", files={"file": ("x.csv", b"foo,bar\n1,2\n", "text/csv")})
        assert bad.status_code == 422 and "missing columns" in bad.json()["detail"]


# ---------------- settings ----------------
def test_settings_validation_and_save(contractor):
    client, wa = _client()
    with client:
        _login(client, wa)
        s = client.get("/api/settings").json()
        assert s["gstin"] == "27ABCDE1234F1Z5" and any(x["code"] == "27" for x in s["states"])
        body = {k: s[k] for k in ("business_name", "owner_name", "address", "gstin", "state_code", "gst_scheme",
                                  "upi_vpa", "language", "advance_percent", "milestones")}

        def put(**kw):
            return client.put("/api/settings", json={**body, **kw})

        assert put(gstin="29ABCDE1234F1Z5").status_code == 422  # GSTIN state != state code
        assert put(gstin="").status_code == 422  # regular scheme needs one
        assert put(gstin="", gst_scheme="composition").status_code == 200
        assert put(upi_vpa="not-a-vpa").status_code == 422
        assert put(state_code="99").status_code == 422
        r = put(milestones=[{"name": "Advance", "percent": 50}, {"name": "Handover", "percent": 40}])
        assert r.status_code == 422 and "100" in r.json()["detail"]
        r = put(business_name="Sharma Kitchens", milestones=[{"name": "Advance", "percent": 40},
                                                            {"name": "Carcass", "percent": 40, "aliases": ["material"]},
                                                            {"name": "Handover", "percent": 20}])
        assert r.status_code == 200 and r.json()["milestones"][1]["aliases"] == ["material"]
        assert put(business_name="Sharma Kitchens", milestones=[]).json()["milestones"] is None  # default schedule again
        with SessionLocal() as db:
            assert db.query(Contractor).filter_by(wa_phone=PHONE).one().business_name == "Sharma Kitchens"


# ---------------- pilot metrics ----------------
async def test_corrections_are_counted_and_admin_metrics(contractor):
    from app.pipeline.schemas import ReplyDecision

    fixed = window_extraction(count=4)
    llm = FakeLLM(window_extraction(), [ReplyDecision(intent="edit", updated=fixed, reply_text=None),
                                        ReplyDecision(intent="confirm", updated=None, reply_text=None)])
    wa = FakeWA()
    convo = Conversation(wa, llm, no_stt)
    await convo.handle(Inbound("m1", PHONE, "text", text="teen khidki"))
    await convo.handle(Inbound("m2", PHONE, "text", text="window 4 hai"))
    await convo.handle(Inbound("m3", PHONE, "text", text="haan"))
    with SessionLocal() as db:
        q = db.query(Quote).one()
        assert q.status == "confirmed" and q.readbacks == 2

    client, _ = _client()
    with client:
        assert client.get("/admin/metrics").status_code == 422  # header missing
        m = client.get("/admin/metrics", headers=ADMIN).json()
        assert m["contractors"] == 1 and m["quotes_sent"] == 0
        [row] = m["per_contractor"]
        assert row["wa_phone"] == PHONE and row["avg_corrections"] == 1.0


def test_metrics_for_a_new_contractor(contractor):
    from app.metrics import contractor_metrics

    with SessionLocal() as db:
        m = contractor_metrics(db, db.query(Contractor).one())
    assert m["quotes_sent"] == 0 and m["accept_rate"] is None and m["amount_due"] == "0.00"


def test_dev_without_whatsapp_logs_the_code(contractor, monkeypatch, caplog):
    from app.config import settings

    monkeypatch.setattr(settings, "wa_access_token", "")
    monkeypatch.setattr(settings, "environment", "dev")
    client, wa = _client()
    with client, caplog.at_level("WARNING"):
        assert client.post("/api/auth/request-code", json={"phone": PHONE[2:]}).status_code == 200
        assert wa.sent == []
        code = re.search(r"DEV login code for \d+: (\d{6})", caplog.text).group(1)
        assert client.post("/api/auth/verify", json={"phone": PHONE[2:], "code": code}).status_code == 200
    monkeypatch.setattr(settings, "environment", "production")
    client, wa = _client()
    with client:
        client.post("/api/auth/request-code", json={"phone": PHONE[2:]})
        assert wa.sent  # outside dev the code is always sent on WhatsApp
