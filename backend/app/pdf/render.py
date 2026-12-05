"""Branded quotation / tax invoice / bill of supply PDF (fpdf2, pure Python).

Fonts are vendored in ./fonts (SIL OFL, see fonts/OFL.txt): Noto Sans for Latin text and the ₹ sign,
Noto Sans Devanagari as a fallback for Hindi/Marathi names and addresses. Devanagari needs text
shaping (conjuncts, matras), which fpdf2 does with `uharfbuzz`.
"""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF

from app.config import settings
from app.models import Contractor, Milestone, Quote, ReceiptVoucher
from app.pipeline.gst import IST, Totals
from app.pipeline.states import state_name
from app.pipeline.words import amount_in_words, inr
from app.readback import dims_text, fmt_qty


FONT = "Noto"
FONT_DIR = Path(__file__).resolve().parent / "fonts"


def _t(s) -> str:
    return str(s or "")


class _PDF(FPDF):
    footer_text = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.add_font(FONT, "", FONT_DIR / "NotoSans-Regular.ttf")
        self.add_font(FONT, "B", FONT_DIR / "NotoSans-Bold.ttf")
        self.add_font(FONT, "I", FONT_DIR / "NotoSans-Italic.ttf")
        self.add_font("NotoDeva", "", FONT_DIR / "NotoSansDevanagari-Regular.ttf")
        self.add_font("NotoDeva", "B", FONT_DIR / "NotoSansDevanagari-Bold.ttf")
        self.set_fallback_fonts(["NotoDeva"], exact_match=False)  # Devanagari has no italic
        self.set_text_shaping(True)

    def footer(self):
        self.set_y(-12)
        self.set_font(FONT, "I", 8)
        self.set_text_color(120)
        self.cell(0, 6, _t(self.footer_text), align="C")


def pdf_filename(number: str, kind: str = "quote") -> str:
    noun = {"invoice": "Invoice", "estimate": "Estimate"}.get(kind, "Quotation")
    return f"{noun}-{number.replace('/', '-')}.pdf"


def doc_title(kind: str, doc_type: str) -> str:
    """gst-rules rules 4, 6, 7: a quotation is never a tax invoice; composition/unregistered issue a bill of supply."""
    if kind == "estimate":
        return "ESTIMATE"
    if kind == "invoice":
        return "TAX INVOICE" if doc_type == "tax_invoice" else "BILL OF SUPPLY"
    return "QUOTATION" if doc_type == "tax_invoice" else "QUOTATION (Bill of Supply)"


def render_quote_pdf(contractor: Contractor, quote: Quote, totals: Totals, extra_terms: list[str] | None = None) -> bytes:
    invoice = quote.kind == "invoice"
    estimate = quote.kind == "estimate"  # prices only: nothing about GST anywhere on it
    noun = "Invoice" if invoice else ("Estimate" if estimate else "Quotation")
    pdf = _PDF(format="A4")
    pdf.footer_text = f"{noun} {quote.number} | Generated on WhatsApp"
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    w = pdf.epw

    # Header
    pdf.set_font(FONT, "B", 16)
    pdf.cell(w, 8, _t(contractor.business_name), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    if contractor.address:
        pdf.multi_cell(w, 4.5, _t(contractor.address), new_x="LMARGIN", new_y="NEXT")
    meta = [f"Phone: +{contractor.wa_phone}"]
    if contractor.gstin and not estimate:
        meta.append(f"GSTIN: {contractor.gstin}")
    pdf.cell(w, 5, _t("   |   ".join(meta)), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    title = doc_title(quote.kind, totals.doc_type)
    pdf.set_font(FONT, "B", 13)
    pdf.cell(w, 8, title, align="C", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font(FONT, "", 9.5)
    stamp = quote.updated_at or datetime.now(timezone.utc)
    stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)  # SQLite returns naive UTC
    date = stamp.astimezone(IST).strftime("%d-%m-%Y")
    pdf.cell(w / 2, 5, _t(f"{'Bill to' if invoice else 'To'}: {quote.customer_name or '-'}"))
    pdf.cell(w / 2, 5, _t(f"{'Invoice' if invoice else 'Estimate' if estimate else 'Quote'} No: {quote.number}"), align="R",
             new_x="LMARGIN", new_y="NEXT")
    pdf.cell(w / 2, 5, _t(f"Site: {quote.site_address or '-'}"))
    pdf.cell(w / 2, 5, f"Date: {date}", align="R", new_x="LMARGIN", new_y="NEXT")
    if quote.customer_phone:
        pdf.cell(w, 5, _t(f"Phone: {quote.customer_phone}"), new_x="LMARGIN", new_y="NEXT")
    if quote.customer_gstin and not estimate:  # Rule 46: recipient's GSTIN when registered
        pdf.cell(w, 5, _t(f"Customer GSTIN: {quote.customer_gstin}"), new_x="LMARGIN", new_y="NEXT")
    # Place of supply with state name + code (Rule 46; required for inter-state supplies)
    pos = quote.site_state_code or contractor.state_code
    if state_name(pos) and not estimate:
        pdf.cell(w, 5, _t(f"Place of supply: {state_name(pos)} ({pos})"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # Items table
    cols = [("#", 8), ("Description", 72), ("HSN/SAC", 18), ("Qty", 18), ("Unit", 17), ("Rate", 22), ("GST%", 12), ("Amount", 24)]
    if estimate:
        cols = [c for c in cols if c[0] not in ("HSN/SAC", "GST%")]
    scale = w / sum(c[1] for c in cols)
    cols = [(n, cw * scale) for n, cw in cols]
    pdf.set_font(FONT, "B", 9)
    pdf.set_fill_color(235, 240, 248)
    for name, cw in cols:
        pdf.cell(cw, 7, name, border=1, fill=True, align="C")
    pdf.ln()

    pdf.set_font(FONT, "", 9)
    for i, ln in enumerate(l for l in quote.lines if l.get("amount") is not None):
        desc = ln["description"]
        size = dims_text(ln.get("dims"))
        if size:
            several = ln.get("count") and Decimal(str(ln["count"])) != 1
            desc += f" [{fmt_qty(ln['count'])} nos, {size} each]" if several else f" [{size}]"
        cells = [
            (str(i + 1), "C"), (desc, "L"), (ln.get("hsn_sac") or "", "C"), (fmt_qty(ln["qty"]), "R"),
            (ln["uom"], "C"), (inr(ln["rate"]), "R"), (fmt_qty(ln["gst_rate"]), "C"), (inr(ln["amount"]), "R"),
        ]
        if estimate:
            del cells[6], cells[2]  # GST%, HSN/SAC
        # Row height from the wrapped description
        desc_lines = len(pdf.multi_cell(cols[1][1], 5, _t(desc), dry_run=True, output="LINES"))
        h = max(1, desc_lines) * 5
        if pdf.get_y() + h > pdf.page_break_trigger:
            pdf.add_page()
        y = pdf.get_y()
        x = pdf.l_margin
        for col, ((text, align), (_, cw)) in enumerate(zip(cells, cols)):
            pdf.set_xy(x, y)
            if col == 1:  # description wraps
                pdf.multi_cell(cw, 5, _t(text), border=1, align=align, max_line_height=5)
                pdf.set_xy(x, y)
                pdf.cell(cw, h, "", border=1)
            else:
                pdf.cell(cw, h, _t(text), border=1, align=align)
            x += cw
        pdf.set_xy(pdf.l_margin, y + h)

    # Totals
    pdf.ln(2)
    label_w, val_w = w * 0.75, w * 0.25

    def total_row(label: str, value, bold: bool = False):
        pdf.set_font(FONT, "B" if bold else "", 10 if bold else 9.5)
        pdf.cell(label_w, 6, _t(label), align="R")
        pdf.cell(val_w, 6, f"₹ {inr(value)}", align="R", new_x="LMARGIN", new_y="NEXT")

    if not estimate:
        total_row("Taxable value", totals.subtotal)
    for s in totals.slabs:
        if totals.inter_state:
            total_row(f"IGST @ {fmt_qty(s.rate)}%", s.igst)
        else:
            half = fmt_qty(s.rate / 2)
            total_row(f"CGST @ {half}%", s.cgst)
            total_row(f"SGST @ {half}%", s.sgst)
    if totals.round_off:
        total_row("Round off", totals.round_off)
    total_row("Total" if estimate else "Grand Total", totals.grand_total, bold=True)

    pdf.ln(2)
    pdf.set_font(FONT, "I", 9)
    pdf.multi_cell(w, 5, _t(amount_in_words(totals.grand_total)), new_x="LMARGIN", new_y="NEXT")
    if totals.doc_type == "bill_of_supply":
        pdf.multi_cell(w, 5, "Composition taxable person / unregistered supplier, not eligible to collect tax on supplies.",
                       new_x="LMARGIN", new_y="NEXT")

    # Terms + payment
    if invoice:
        terms = ["Reverse charge: No."] if totals.doc_type == "tax_invoice" else []  # Rule 46
    elif estimate:
        terms = [f"Estimate valid for {settings.quote_valid_days} days.", "Measurements are approximate."]
    else:
        terms = [f"Quotation valid for {settings.quote_valid_days} days.", "Measurements are approximate; final bill as per actual work."]
    terms += extra_terms or []
    if contractor.upi_vpa and not extra_terms and not estimate:
        terms.append(f"Payments by UPI to: {contractor.upi_vpa}")
    pdf.ln(4)
    if terms:
        pdf.set_font(FONT, "B", 9.5)
        pdf.cell(w, 5, "Terms", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    for t in terms:
        pdf.multi_cell(w, 5, _t(f"- {t}"), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(10)
    pdf.set_font(FONT, "B", 9.5)
    pdf.cell(w, 5, _t(f"For {contractor.business_name}"), align="R", new_x="LMARGIN", new_y="NEXT")
    if invoice:  # Rules 46/49: signature of the supplier
        pdf.ln(8)
        pdf.set_font(FONT, "", 9)
        pdf.cell(w, 5, "Authorised signatory", align="R", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def render_receipt_pdf(contractor: Contractor, quote: Quote, ms: Milestone, rv: ReceiptVoucher, totals: Totals) -> bytes:
    """Receipt voucher (CGST Rule 50, gst-rules rule 8) for an advance / stage paid before its invoice.
    Composition and unregistered contractors collect no GST: a plain payment receipt without tax lines. [CA]"""
    taxed = totals.doc_type == "tax_invoice"
    pdf = _PDF(format="A4")
    pdf.footer_text = f"Receipt {rv.number} | Generated on WhatsApp"
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    w = pdf.epw

    # Supplier: name, address, GSTIN (Rule 50(a))
    pdf.set_font(FONT, "B", 16)
    pdf.cell(w, 8, _t(contractor.business_name), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font(FONT, "", 9)
    if contractor.address:
        pdf.multi_cell(w, 4.5, _t(contractor.address), new_x="LMARGIN", new_y="NEXT")
    meta = [f"Phone: +{contractor.wa_phone}"] + ([f"GSTIN: {contractor.gstin}"] if contractor.gstin else [])
    pdf.cell(w, 5, _t("   |   ".join(meta)), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font(FONT, "B", 13)
    pdf.cell(w, 8, "RECEIPT VOUCHER" if taxed else "PAYMENT RECEIPT", align="C", new_x="LMARGIN", new_y="NEXT")

    # Serial number, date (b, c); recipient name, address, GSTIN (d); place of supply (h)
    date = rv.received_at if rv.received_at.tzinfo else rv.received_at.replace(tzinfo=timezone.utc)
    pdf.set_font(FONT, "", 9.5)
    pdf.cell(w / 2, 5, _t(f"Received from: {quote.customer_name or '-'}"))
    pdf.cell(w / 2, 5, _t(f"Receipt No: {rv.number}"), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(w / 2, 5, _t(f"Address: {quote.site_address or '-'}"))
    pdf.cell(w / 2, 5, f"Date: {date.astimezone(IST).strftime('%d-%m-%Y')}", align="R", new_x="LMARGIN", new_y="NEXT")
    if quote.customer_phone:
        pdf.cell(w, 5, _t(f"Phone: {quote.customer_phone}"), new_x="LMARGIN", new_y="NEXT")
    if quote.customer_gstin:
        pdf.cell(w, 5, _t(f"Customer GSTIN: {quote.customer_gstin}"), new_x="LMARGIN", new_y="NEXT")
    pos = quote.site_state_code or contractor.state_code
    if state_name(pos):
        pdf.cell(w, 5, _t(f"Place of supply: {state_name(pos)} ({pos})"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(w, 5, _t(f"Against quotation {quote.number} - {ms.name} ({fmt_qty(ms.percent)}%)"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # Description of the supply (e); amount (f); rate and tax (g)
    cols = [("Description", 96), ("HSN/SAC", 22), ("GST%", 16), ("Taxable value", 32)] if taxed else         [("Description", 118), ("HSN/SAC", 22), ("Amount", 32)]
    scale = w / sum(cw for _, cw in cols)
    cols = [(n, cw * scale) for n, cw in cols]
    pdf.set_font(FONT, "B", 9)
    pdf.set_fill_color(235, 240, 248)
    for name, cw in cols:
        pdf.cell(cw, 7, name, border=1, fill=True, align="C")
    pdf.ln()
    pdf.set_font(FONT, "", 9)
    for ln in rv.lines or []:
        cells = [ln["description"], ln.get("hsn_sac") or ""] + ([fmt_qty(ln["gst_rate"])] if taxed else []) +             [inr(ln["amount"])]
        aligns = ["L", "C"] + (["C"] if taxed else []) + ["R"]
        h = max(1, len(pdf.multi_cell(cols[0][1], 5, _t(cells[0]), dry_run=True, output="LINES"))) * 5
        y, x = pdf.get_y(), pdf.l_margin
        for col, (text, align, (_, cw)) in enumerate(zip(cells, aligns, cols)):
            pdf.set_xy(x, y)
            if col == 0:
                pdf.multi_cell(cw, 5, _t(text), border=1, align=align, max_line_height=5)
                pdf.set_xy(x, y)
                pdf.cell(cw, h, "", border=1)
            else:
                pdf.cell(cw, h, _t(text), border=1, align=align)
            x += cw
        pdf.set_xy(pdf.l_margin, y + h)

    pdf.ln(2)
    label_w, val_w = w * 0.75, w * 0.25

    def row(label: str, value, bold: bool = False):
        pdf.set_font(FONT, "B" if bold else "", 10 if bold else 9.5)
        pdf.cell(label_w, 6, _t(label), align="R")
        pdf.cell(val_w, 6, f"₹ {inr(value)}", align="R", new_x="LMARGIN", new_y="NEXT")

    if taxed:
        row("Taxable value", totals.subtotal)
        for sl in totals.slabs:
            if totals.inter_state:
                row(f"IGST @ {fmt_qty(sl.rate)}%", sl.igst)
            else:
                half = fmt_qty(sl.rate / 2)
                row(f"CGST @ {half}%", sl.cgst)
                row(f"SGST @ {half}%", sl.sgst)
        # Round off to the amount actually received (a part payment's split rarely lands on the rupee)
        adjust = Decimal(rv.amount) - (totals.grand_total - totals.round_off)
        if adjust:
            row("Round off", adjust)
    row("Amount received", rv.amount, bold=True)
    pdf.ln(2)
    pdf.set_font(FONT, "I", 9)
    pdf.multi_cell(w, 5, _t(amount_in_words(rv.amount)), new_x="LMARGIN", new_y="NEXT")

    notes = ["Reverse charge: No."] if taxed else         ["Composition taxable person / unregistered supplier, not eligible to collect tax on supplies."]
    notes.append(f"The {'tax invoice' if taxed else 'bill'} for this stage will be issued against this receipt; "
                 f"remaining stages of quotation {quote.number} are billed separately.")
    pdf.ln(3)
    pdf.set_font(FONT, "", 9)
    for t in notes:
        pdf.multi_cell(w, 5, _t(f"- {t}"), new_x="LMARGIN", new_y="NEXT")

    # Signature (Rule 50(j))
    pdf.ln(10)
    pdf.set_font(FONT, "B", 9.5)
    pdf.cell(w, 5, _t(f"For {contractor.business_name}"), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)
    pdf.set_font(FONT, "", 9)
    pdf.cell(w, 5, "Authorised signatory", align="R", new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
