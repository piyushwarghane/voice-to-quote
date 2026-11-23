from datetime import date
from decimal import Decimal as D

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
