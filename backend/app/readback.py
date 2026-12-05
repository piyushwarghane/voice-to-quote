"""The short WhatsApp read-back the contractor confirms before anything goes to a customer."""

from decimal import Decimal

from app.pipeline.gst import Totals
from app.pipeline.units import AREA_UOMS, LENGTH_UOMS, TO_METRE, q2
from app.pipeline.words import inr


def fmt_qty(q) -> str:
    return f"{Decimal(str(q)).normalize():f}"  # 1.50 -> 1.5, 100.00 -> 100


def dims_text(dims: dict | None) -> str:
    if not dims or not dims.get("length"):
        return ""
    parts = [fmt_qty(dims[k]) for k in ("length", "width", "height") if dims.get(k)]
    return " × ".join(parts) + (f" {dims['unit']}" if dims.get("unit") else "")


COUNTED_UOMS = {"nos", "point", "lumpsum"}  # the quantity is the count itself: no per-piece area to show
METRIC = {"mm", "cm", "m"}


def spoken_measure(ln: dict) -> tuple[Decimal, str] | None:
    """Area (or length) of ONE piece in the measuring system the contractor spoke: sqm/rmt for mm, cm and
    metres; sqft/rft for feet and inches. None when there is no full size or the unit is count-based."""
    d, uom = ln.get("dims") or {}, ln.get("uom")
    unit = d.get("unit")
    if unit not in TO_METRE or uom in COUNTED_UOMS or not d.get("length"):
        return None
    metric = unit in METRIC
    f = Decimal(str(TO_METRE[unit])) / (Decimal(1) if metric else Decimal(str(TO_METRE["ft"])))
    if uom in AREA_UOMS:
        if not d.get("width"):
            return None
        return q2(Decimal(str(d["length"])) * f * Decimal(str(d["width"])) * f), "sqm" if metric else "sqft"
    if uom in LENGTH_UOMS:
        return q2(Decimal(str(d["length"])) * f), "rmt" if metric else "rft"
    return None


def line_text(i: int, ln: dict) -> str:
    """Several pieces show their own size and area, so '2 kapat 7 by 8' never reads as 2 × 7 × 8:
    '2 nos, har ek 7 × 8 ft' / '2 × 56 sqft = 112 sqft × ₹1,400 = …'. A size said in another system than the
    rate card's unit shows the conversion: '3 × 1.8 sqm = 5.4 sqm = 58.13 sqft × ₹450 = …'."""
    head = f"{i}. {ln['description']}"
    size = dims_text(ln.get("dims"))
    count = ln.get("count")
    several = bool(count) and Decimal(str(count)) != 1
    if size:
        head += f" — {fmt_qty(count)} nos, har ek {size}" if several else f" — {size}"
    if ln.get("amount") is None:
        return f"{head}\n   ❓ {ln.get('problem') or 'rate/qty missing'}"
    qty = f"{fmt_qty(ln['qty'])} {ln['uom']}"
    spoken = spoken_measure(ln)
    if spoken is not None:
        each, unit = spoken
        steps = [f"{fmt_qty(count)} × {fmt_qty(each)} {unit}"] if several else []
        if several or unit != ln["uom"]:
            steps.append(f"{fmt_qty(q2(each * Decimal(str(count))))} {unit}" if several else f"{fmt_qty(each)} {unit}")
        if unit != ln["uom"]:
            steps.append(qty)
        if len(steps) > 1:
            qty = " = ".join(steps)
    return f"{head}\n   {qty} × ₹{inr(ln['rate'])} = ₹{inr(ln['amount'])}"


def build_readback(
    customer: str | None, lines: list[dict], questions: list[str], totals: Totals, site_state: str = "",
    title: str = "📋 *Quote draft*", notes: list[str] | None = None,
) -> str:
    out = [f"{title} — {customer or 'customer ka naam nahi mila'}", ""]
    out += [line_text(i, ln) for i, ln in enumerate(lines, 1)]
    out.append("")
    out.append(f"Subtotal: ₹{inr(totals.subtotal)}")
    if totals.doc_type == "tax_invoice":
        if totals.inter_state:
            out.append(f"IGST ({site_state or 'dusra state'}): ₹{inr(totals.igst)}")
        else:
            out.append(f"CGST + SGST: ₹{inr(totals.cgst + totals.sgst)}")
    elif totals.doc_type == "bill_of_supply":
        out.append("(Bill of supply — GST nahi lagega)")
    out.append(f"*Total: ₹{inr(totals.grand_total)}*")
    if notes:
        out += [""] + [f"ℹ️ {n}" for n in notes]

    line_problems = {ln.get("problem") for ln in lines if ln.get("problem")}
    extra_qs = [q for q in questions if q not in line_problems]
    if extra_qs:
        out += ["", "❓ *Sawal:*"] + [f"• {q}" for q in extra_qs]
    if questions:
        out += ["", "Jawab voice ya text mein bhejiye — main draft update kar dunga."]
    return "\n".join(out)


def lines_summary(lines: list[dict]) -> str:
    return "\n".join(line_text(i, ln) for i, ln in enumerate(lines, 1))


def rate_card_readback(items: list[dict], skipped: list[str], ask_gst: bool) -> str:
    """Rate-card draft read from old quotes (Phase 3). `items` are app.ratecard proposals."""
    out = [f"📒 *Rate card draft* — {len(items)} item", ""]
    for i, p in enumerate(items, 1):
        price = f"₹{inr(p['rate'])}/{p['uom']}"
        if p.get("old_rate") is not None and Decimal(p["old_rate"]) != Decimal(p["rate"]):
            price = f"₹{inr(p['old_rate'])} → {price}"
        tag = "update" if p.get("existing_id") else "naya"
        gst = f"GST {fmt_qty(p['gst_rate'])}%" if p.get("gst_rate") is not None else "GST 18% maana"
        out.append(f"{i}. {p['name']} — {price} ({tag}, {gst})")
        if p.get("other_rates"):
            out.append(f"   aur rate bhi mile: {', '.join('₹' + inr(r) for r in p['other_rates'])}")
    if skipped:
        out += ["", f"Chhod diye (rate ya unit nahi mila): {', '.join(skipped)}"]
    out.append("")
    out.append("Yeh rate GST ke bina hain ya GST ke saath? Chun kar save kijiye." if ask_gst else "Save karun?")
    return "\n".join(out)
