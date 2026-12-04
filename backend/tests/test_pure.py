from datetime import date
from decimal import Decimal as D
from urllib.parse import parse_qs, urlparse

import pytest

from app.payments.upi import payable_amount, upi_uri, valid_vpa
from app.pipeline.phone import looks_like_phone_only, normalize_in_phone
from app.pipeline.states import state_code

from app.pipeline.gst import compute_totals, financial_year
from app.pipeline.units import compute_quantity, normalize_uom
from app.pipeline.words import amount_in_words, inr
from tests.conftest import dims, item


# ---------- units ----------
def test_area_from_metre_dims_to_sqft():
    # 3 windows, 1.5 x 1.2 m each = 5.4 sqm = 58.13 sqft
    qty, problem = compute_quantity(item(description="window", count=3, dims=dims(1.5, 1.2, "m")), "sqft")
    assert problem is None
    assert qty == D("58.13")


def test_area_from_ft_dims():
    qty, _ = compute_quantity(item(description="w", count=2, dims=dims(5, 4, "ft")), "sqft")
    assert qty == D("40.00")


def test_area_missing_unit_asks():
    qty, problem = compute_quantity(item(description="window", count=3, dims=dims(5, 4, None)), "sqft")
    assert qty is None and "ft" in problem


def test_area_missing_size_asks():
    qty, problem = compute_quantity(item(description="window", count=3), "sqft")
    assert qty is None and "size" in problem


def test_explicit_area_quantity_converts():
    qty, _ = compute_quantity(item(description="ceiling", quantity=10, quantity_unit="sq m"), "sqft")
    assert qty == D("107.64")


def test_running_ft_from_length():
    qty, _ = compute_quantity(item(description="base", count=1, dims=dims(3, None, "m")), "rft")
    assert qty == D("9.84")


def test_count_units():
    assert compute_quantity(item(description="point", count=12), "point") == (D("12.00"), None)
    qty, problem = compute_quantity(item(description="point"), "point")
    assert qty is None and problem


def test_kw_and_lumpsum():
    assert compute_quantity(item(description="solar", quantity=5, quantity_unit="kilowatt"), "kw")[0] == D("5.00")
    assert compute_quantity(item(description="cleaning"), "lumpsum")[0] == D("1.00")


def test_normalize_uom():
    assert normalize_uom("Sq. Ft") == "sqft"
    assert normalize_uom("Running Feet") == "rft"
    assert normalize_uom("KWp") == "kw"


# ---------- GST ----------
def test_intra_state_cgst_sgst():
    t = compute_totals([{"amount": "10000", "gst_rate": "18"}], "27", None, "regular")
    assert (t.cgst, t.sgst, t.igst) == (D("900.00"), D("900.00"), D("0"))
    assert t.grand_total == D("11800") and t.doc_type == "tax_invoice"


def test_inter_state_igst():
    t = compute_totals([{"amount": "10000", "gst_rate": "18"}], "27", "29", "regular")
    assert t.igst == D("1800.00") and t.cgst == 0 and t.inter_state


def test_composition_is_bill_of_supply():
    t = compute_totals([{"amount": "10000", "gst_rate": "18"}], "27", None, "composition")
    assert t.total_tax == 0 and t.grand_total == D("10000") and t.doc_type == "bill_of_supply"


def test_mixed_slabs_and_round_off():
    lines = [{"amount": "1234.50", "gst_rate": "18"}, {"amount": "999.99", "gst_rate": "5"}, {"amount": None}]
    t = compute_totals(lines, "27", None, "regular")
    assert t.subtotal == D("2234.49")
    assert [s.rate for s in t.slabs] == [D("5"), D("18")]
    exact = t.subtotal + t.total_tax
    assert t.grand_total - exact == t.round_off and abs(t.round_off) <= D("0.50")


def test_financial_year():
    assert financial_year(date(2026, 11, 24)) == "26-27"
    assert financial_year(date(2027, 3, 31)) == "26-27"
    assert financial_year(date(2027, 4, 1)) == "27-28"


# ---------- words / formatting ----------
def test_amount_in_words_indian():
    assert amount_in_words(D("125000")) == "Rupees One Lakh Twenty Five Thousand Only"
    assert amount_in_words(D("10000000")) == "Rupees One Crore Only"
    assert amount_in_words(D("1001.50")) == "Rupees One Thousand One and Fifty Paise Only"


def test_inr_grouping():
    assert inr("1234567.5") == "12,34,567.50"
    assert inr("999") == "999.00"
    assert inr("100000") == "1,00,000.00"



def test_financial_year_uses_indian_date():
    from datetime import datetime, timezone

    # 31 Mar 2027 20:00 UTC is already 1 Apr 2027 in India -> new FY
    assert financial_year(datetime(2027, 3, 31, 20, 0, tzinfo=timezone.utc)) == "27-28"
    assert financial_year(datetime(2027, 3, 31, 18, 0, tzinfo=timezone.utc)) == "26-27"


# ---------- place of supply ----------
@pytest.mark.parametrize("name,code", [
    ("Goa", "30"), ("goa", "30"), ("Maharashtra", "27"), ("maharashtr", "27"), ("MH", "27"),
    ("Karnatak", "29"), ("Tamil Nadu", "33"), ("tamilnadu", "33"), ("Orissa", "21"), ("New Delhi", "07"),
    ("Daman", "26"), ("Telangana", "36"), ("27", "27"), (None, None), ("", None), ("Atlantis", None),
    ("ka", "29"), ("xy", None),
])
def test_state_code(name, code):
    assert state_code(name) == code


def test_site_in_goa_is_igst_for_pune_contractor():
    lines = [{"amount": "10000", "gst_rate": "18"}]
    t = compute_totals(lines, "27", state_code("Goa"), "regular")
    assert t.inter_state and t.igst == D("1800.00") and t.cgst == 0


# ---------- phone numbers ----------
@pytest.mark.parametrize("raw,out", [
    ("9876543210", "919876543210"), ("+91 98765 43210", "919876543210"), ("098765-43210", "919876543210"),
    ("919876543210", "919876543210"), ("(+91) 98765.43210", "919876543210"),
    ("1234567890", None), ("02012345678", None), ("98765", None), ("", None), (None, None),
])
def test_normalize_in_phone(raw, out):
    assert normalize_in_phone(raw) == out


def test_phone_only_message():
    assert looks_like_phone_only(" 98765 43210 ") == "919876543210"
    assert looks_like_phone_only("customer 9876543210") is None
    assert looks_like_phone_only("teen khidki") is None


# ---------- UPI ----------
@pytest.mark.parametrize("total,pct,out", [
    ("30867", None, "30867"), ("30867", "40", "12347"), ("30867", "0", "30867"), ("30867", "100", "30867"),
    ("100001", "50", "50001"),  # 50000.5 rounds half-up to the rupee
])
def test_payable_amount(total, pct, out):
    assert payable_amount(D(total), D(pct) if pct else None) == D(out)


def test_upi_uri_fields_are_encoded():
    uri = upi_uri("shree.ganesh@okicici", "Shree Ganesh Interiors & Fabrication", D("12347"), "Quote Q/26-27/0001")
    assert uri.startswith("upi://pay?")
    q = {k: v[0] for k, v in parse_qs(urlparse(uri).query).items()}
    assert q == {"pa": "shree.ganesh@okicici", "pn": "Shree Ganesh Interiors & Fabrication", "am": "12347.00",
                 "cu": "INR", "tn": "Quote Q/26-27/0001"}


@pytest.mark.parametrize("vpa,ok", [
    ("test@upi", True), ("shree.ganesh-1@okicici", True), ("9876543210@ybl", True),
    ("no-at-sign", False), ("a@", False), ("@upi", False), (None, False), ("x y@upi", False),
])
def test_valid_vpa(vpa, ok):
    assert valid_vpa(vpa) is ok


# ---------- Phase 3: GST-inclusive prices, GSTIN, document titles ----------
@pytest.mark.parametrize("price,rate,expected", [
    ("118", "18", "100.00"), ("1050", "5", "1000.00"), ("100", "18", "84.75"), ("500", "0", "500.00"),
])
def test_exclusive_of_gst(price, rate, expected):
    from app.pipeline.gst import exclusive_of_gst

    assert exclusive_of_gst(D(price), D(rate)) == D(expected)


@pytest.mark.parametrize("gstin,ok", [
    ("27ABCDE1234F1Z5", True), ("27abcde1234f1z5", True), ("27 ABCDE 1234 F1Z5", True),
    ("27ABCDE1234F1Z", False), ("ABCDE1234F1Z527", False), ("", False), (None, False),
])
def test_valid_gstin(gstin, ok):
    from app.pipeline.bill import valid_gstin

    assert valid_gstin(gstin) is ok


@pytest.mark.parametrize("kind,doc_type,title", [
    ("quote", "tax_invoice", "QUOTATION"), ("quote", "bill_of_supply", "QUOTATION (Bill of Supply)"),
    ("invoice", "tax_invoice", "TAX INVOICE"), ("invoice", "bill_of_supply", "BILL OF SUPPLY"),
])
def test_doc_title(kind, doc_type, title):
    from app.pdf.render import doc_title, pdf_filename

    assert doc_title(kind, doc_type) == title
    assert pdf_filename("INV/26-27/0001", "invoice") == "Invoice-INV-26-27-0001.pdf"


# ---------- Phase 4: payment schedules, reminder timing, contractor phrases ----------
from datetime import datetime, timedelta, timezone  # noqa: E402

from app.pipeline.followups import (  # noqa: E402
    IST, ScheduleError, business_hours, default_schedule, is_greeting, is_paid, is_rejection, is_status, is_trigger,
    milestone_score, parse_schedule, split_schedule,
)


def test_default_schedule():
    assert [(m["name"], m["percent"]) for m in default_schedule(D("40"))] == [("Advance", "40"), ("Balance", "60")]
    assert [(m["name"], m["percent"]) for m in default_schedule(None)] == [("Full payment", "100")]
    assert len(default_schedule(D("100"))) == 1


@pytest.mark.parametrize("raw", [
    [], "x", [{"name": "A", "percent": 50}], [{"name": "", "percent": 100}],
    [{"name": "A", "percent": -10}, {"name": "B", "percent": 110}], [{"name": "A", "percent": "abc"}],
    [{"name": "A", "percent": 33.333}, {"name": "B", "percent": 66.667}],
    [{"name": str(i), "percent": 10} for i in range(10)],
])
def test_parse_schedule_rejects(raw):
    with pytest.raises(ScheduleError):
        parse_schedule(raw)


def test_parse_schedule_normalises():
    s = parse_schedule([{"name": " Advance ", "percent": 40}, {"name": "Carcass", "percent": "40.00", "aliases": ["material", ""]},
                        {"name": "Handover", "percent": 20}])
    assert s[0] == {"name": "Advance", "percent": "40", "aliases": []}
    assert s[1]["percent"] == "40" and s[1]["aliases"] == ["material"]


def test_split_schedule_per_gst_group_and_exact_remainder():
    lines = [
        {"amount": "100.01", "gst_rate": "18", "hsn_sac": "9954"},
        {"amount": "50.00", "gst_rate": "18", "hsn_sac": "9954"},
        {"amount": "999.99", "gst_rate": "5", "hsn_sac": "8541"},
        {"amount": None, "gst_rate": "18", "hsn_sac": ""},  # unpriced lines are ignored
    ]
    sched = [{"name": "A", "percent": "33.33"}, {"name": "B", "percent": "33.33"}, {"name": "C", "percent": "33.34"}]
    out = split_schedule(lines, sched, "Q/26-27/0001")
    assert [len(m) for m in out] == [2, 2, 2]
    for hsn, total in (("9954", D("150.01")), ("8541", D("999.99"))):
        assert sum(D(ln["amount"]) for m in out for ln in m if ln["hsn_sac"] == hsn) == total
    first = out[0][0]
    assert first["amount"] == "50.00" and first["uom"] == "lumpsum" and first["qty"] == "1"  # 33.33% of 150.01
    assert first["description"] == "A (33.33%) as per quotation Q/26-27/0001 - items @ 18% GST"
    assert out[2][0]["amount"] == "50.01"  # last takes the remainder
    assert split_schedule(lines[:1], [{"name": "Full", "percent": "100"}], "Q")[0][0]["description"] == \
        "Full (100%) as per quotation Q"


@pytest.mark.parametrize("ist, expected", [
    ((2026, 11, 24, 8, 30), (2026, 11, 24, 10, 0)),
    ((2026, 11, 24, 10, 0), (2026, 11, 24, 10, 0)),
    ((2026, 11, 24, 15, 45), (2026, 11, 24, 15, 45)),
    ((2026, 11, 24, 19, 0), (2026, 11, 25, 10, 0)),
    ((2026, 11, 24, 23, 59), (2026, 11, 25, 10, 0)),
    ((2027, 3, 31, 22, 0), (2027, 4, 1, 10, 0)),
])
def test_business_hours(ist, expected):
    utc = datetime(*ist, tzinfo=IST).astimezone(timezone.utc)
    out = business_hours(utc)
    assert out == datetime(*expected, tzinfo=IST) and out.utcoffset() == timedelta(0)  # stored as UTC


@pytest.mark.parametrize("text, trigger, paid, status", [
    ("kitchen ka carcass ho gaya", True, False, False),
    ("balance ka bill bhejo", True, False, False),
    ("material aa gaya site pe", True, False, False),
    ("kaam zala", True, False, False),
    ("paisa aa gaya", True, True, False),
    ("Patil ka payment mil gaya", False, True, False),
    ("advance received", False, True, False),
    ("patil ne paid", False, True, False),
    ("hisaab", False, False, True),
    ("baaki payment batao", False, False, True),
    ("payment status", False, False, True),
    ("teen khidki dedh by sava meter aluminium, Baner site", False, False, False),
    ("kitchen ke 4 shutter aur loft banana hai, carcass BWP ply ka hoga, sab kaam 15 din mein ho gaya to theek", False,
     False, False),  # long voice note: never a trigger
])
def test_contractor_phrases(text, trigger, paid, status):
    assert (is_trigger(text), is_paid(text), is_status(text)) == (trigger, paid, status)


@pytest.mark.parametrize("text, greeting", [
    ("Hi", True), ("hiii", True), ("Hello sir!", True), ("hey bhai", True), ("namaste ji 🙏", True),
    ("🙏", True), ("Good morning", True), ("ok thanks", True), ("नमस्ते जी", True), ("theek hai", True),
    ("hi, Patil ka kitchen 42 sqft", False),  # greeting + items: a quote
    ("teen khidki", False), ("Kothrud site", False), ("hisaab", False), ("paisa aa gaya", False),
    ("Sharma", False),  # a bare name is not small talk
    ("hello hello hello hello hello hello hello", False),  # too long to be only a greeting
])
def test_is_greeting(text, greeting):
    assert is_greeting(text) is greeting


@pytest.mark.parametrize("text, rejected", [
    ("Patil ne mana kar diya", True), ("quote reject kar do", True), ("kaam nahi mila", True),
    ("Joshi ka order cancel ho gaya", True), ("Patil nako mhanala", True), ("customer ne nahi bola", True),
    ("lost", True), ("inkaar kar diya", True),
    ("kitchen mein loft nahi chahiye", False),  # a quote detail, not a rejection
    ("teen khidki", False), ("carcass ho gaya", False), ("paisa aa gaya", False), ("Blossom society", False),
])
def test_is_rejection(text, rejected):
    assert is_rejection(text) is rejected


@pytest.mark.parametrize("text, name, aliases, customers, hit", [
    ("kitchen ka carcass ho gaya", "Material delivery", ["carcass"], [], True),
    ("material aa gaya", "Material delivery", [], [], True),
    ("balance ka bill bhejo", "Balance", [], [], True),
    ("Patil ka kaam ho gaya", "Balance", ["kaam"], ["Mr. Patil"], True),
    ("haan ho gaya", "Advance", ["advance"], [], False),
    ("ho gaya", "Handover", [], [], False),
    ("Patil ho gaya", "Handover", [], ["Mr. Patil"], False),  # the customer's name alone names no stage
])
def test_milestone_score(text, name, aliases, customers, hit):
    assert (milestone_score(text, name, aliases, customers) >= 85) == hit


# ---------- WhatsApp template definitions ----------
def test_template_bodies_follow_meta_rules():
    """Meta rejects a body that starts or ends with a variable or skips a number; each needs an example."""
    import re

    from app.whatsapp.templates import definitions

    for t in definitions("handle"):
        for comp in t["components"]:
            if comp["type"] != "BODY" or "text" not in comp:
                continue  # login_otp: Meta's fixed authentication wording
            text = comp["text"]
            nums = [int(n) for n in re.findall(r"\{\{(\d+)\}\}", text)]
            assert nums == list(range(1, len(nums) + 1)), t["name"]
            assert not re.match(r"\s*\{\{", text) and not re.search(r"\}\}\W*$", text), t["name"]
            assert len(comp["example"]["body_text"][0]) == len(nums), t["name"]
            assert t["category"] == "UTILITY", t["name"]


def test_create_templates_only_selects_named_templates():
    import pytest

    from scripts.create_templates import _has_document_header, selected_names
    from app.whatsapp.templates import definitions

    everything = selected_names(None)
    assert "login_otp" in everything and "quote_sent" in everything
    assert selected_names(["login_otp"]) == {"login_otp"}
    with pytest.raises(ValueError, match="Unknown template"):
        selected_names(["login_opt"])
    by_name = {t["name"]: t for t in definitions("")}
    # login_otp alone needs no sample-PDF upload; quote_sent does.
    assert not _has_document_header(by_name["login_otp"])
    assert _has_document_header(by_name["quote_sent"])


def test_readback_shows_per_piece_size_for_several_pieces():
    """'2 kapat 7 by 8' = two pieces of 56 sqft each, never read as 2 × 7 × 8."""
    from app.readback import line_text
    two = {"description": "Hinged wardrobe", "dims": {"length": 7.0, "width": 8.0, "height": None, "unit": "ft"},
           "count": 2.0, "qty": "112.00", "uom": "sqft", "rate": "1400.00", "amount": "156800.00"}
    assert line_text(1, two) == ("1. Hinged wardrobe — 2 nos, har ek 7 × 8 ft\n"
                                 "   2 × 56 sqft = 112 sqft × ₹1,400.00 = ₹1,56,800.00")
    one = {**two, "count": 1.0, "qty": "56.00", "amount": "78400.00"}
    assert line_text(1, one) == "1. Hinged wardrobe — 7 × 8 ft\n   56 sqft × ₹1,400.00 = ₹78,400.00"
    doors = {**two, "count": 3.0, "qty": "3", "uom": "nos", "rate": "18000.00", "amount": "54000.00"}
    assert line_text(1, doors) == "1. Hinged wardrobe — 3 nos, har ek 7 × 8 ft\n   3 nos × ₹18,000.00 = ₹54,000.00"
    no_size = {"description": "False ceiling", "dims": None, "count": None, "qty": "200", "uom": "sqft",
               "rate": "95.00", "amount": "19000.00"}
    assert line_text(4, no_size) == "4. False ceiling\n   200 sqft × ₹95.00 = ₹19,000.00"


def test_upi_link_leaves_the_amount_out_only_when_asked():
    from decimal import Decimal
    from app.payments.upi import over_upi_limit, upi_uri
    assert "am=50000.00" in upi_uri("a@okaxis", "Biz", Decimal("50000"), "Quote Q/1")
    no_amt = upi_uri("a@okaxis", "Biz", None, "Quote Q/1")
    assert "am=" not in no_amt and no_amt.startswith("upi://pay?pa=a@okaxis&pn=Biz&cu=INR&tn=")
    assert not over_upi_limit(Decimal("100000")) and over_upi_limit(Decimal("100000.01"))


def test_pay_parts_split_into_one_lakh_pieces():
    from decimal import Decimal
    from app.main import _parts
    assert _parts(Decimal("229200.00")) == "₹1,00,000 + ₹1,00,000 + ₹29,200"
    assert _parts(Decimal("200000")) == "₹1,00,000 + ₹1,00,000"
