"""The short WhatsApp read-back the contractor confirms before anything goes to a customer."""

from decimal import Decimal

from app.pipeline.gst import Totals
from app.pipeline.words import inr


def fmt_qty(q) -> str:
    return f"{Decimal(str(q)).normalize():f}"  # 1.50 -> 1.5, 100.00 -> 100


def dims_text(dims: dict | None) -> str:
    if not dims or not dims.get("length"):
        return ""
    parts = [fmt_qty(dims[k]) for k in ("length", "width", "height") if dims.get(k)]
    return " × ".join(parts) + (f" {dims['unit']}" if dims.get("unit") else "")


def line_text(i: int, ln: dict) -> str:
    head = f"{i}. {ln['description']}"
    size = dims_text(ln.get("dims"))
    if size:
        count = f"{fmt_qty(ln['count'])} × " if ln.get("count") else ""
        head += f" — {count}{size}"
    if ln.get("amount") is None:
        return f"{head}\n   ❓ {ln.get('problem') or 'rate/qty missing'}"
    return f"{head}\n   {fmt_qty(ln['qty'])} {ln['uom']} × ₹{inr(ln['rate'])} = ₹{inr(ln['amount'])}"


def build_readback(
    customer: str | None, lines: list[dict], questions: list[str], totals: Totals, site_state: str = ""
) -> str:
    out = [f"📋 *Quote draft* — {customer or 'customer ka naam nahi mila'}", ""]
    out += [line_text(i, ln) for i, ln in enumerate(lines, 1)]
    out.append("")
    out.append(f"Subtotal: ₹{inr(totals.subtotal)}")
    if totals.doc_type == "tax_invoice":
        if totals.inter_state:
            out.append(f"IGST ({site_state or 'dusra state'}): ₹{inr(totals.igst)}")
        else:
            out.append(f"CGST + SGST: ₹{inr(totals.cgst + totals.sgst)}")
    else:
        out.append("(Bill of supply — GST nahi lagega)")
    out.append(f"*Total: ₹{inr(totals.grand_total)}*")

    line_problems = {ln.get("problem") for ln in lines if ln.get("problem")}
    extra_qs = [q for q in questions if q not in line_problems]
    if extra_qs:
        out += ["", "❓ *Sawal:*"] + [f"• {q}" for q in extra_qs]
    if questions:
        out += ["", "Jawab voice ya text mein bhejiye — main quote update kar dunga."]
    return "\n".join(out)


def lines_summary(lines: list[dict]) -> str:
    return "\n".join(line_text(i, ln) for i, ln in enumerate(lines, 1))
