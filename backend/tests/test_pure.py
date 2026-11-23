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
