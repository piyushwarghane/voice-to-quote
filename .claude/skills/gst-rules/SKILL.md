---
name: gst-rules
description: Indian GST rules this product encodes for contractor quotes, tax invoices and bills of supply — CGST/SGST vs IGST, place of supply, composition/unregistered handling, mandatory invoice fields, numbering, rates by trade, rounding. DRAFT pending CA review. Load before changing backend/app/pipeline/gst.py, PDF invoice/quote layout, invoice numbering, or rate defaults.
---

# GST rules: DRAFT, not yet reviewed by a chartered accountant

> ⚠️ **Status: UNREVIEWED.** Items marked **[CA]** must be confirmed by a CA before launch. Once confirmed, edit this file, change the mark to **[OK yyyy-mm-dd]**, and only then rely on it.
> Never hard-code rates in code. GST rates live on each rate-card row (`RateItem.gst_rate`, `hsn_sac`); this file only explains the defaults.

## What the code does today (`backend/app/pipeline/gst.py`)
- `gst_scheme = regular` → **tax invoice**. Intra-state charges CGST + SGST, each half the rate. Inter-state charges IGST at the full rate.
- `composition` or `unregistered` → **bill of supply**: no tax is charged and a declaration line is printed.
- Inter-state = `site_state_code` is set and differs from `contractor.state_code`. Default is intra-state.
- Tax is computed per rate slab on the taxable total, rounded to paise half-up. The grand total is rounded to the rupee with a visible round-off line.
- Financial year runs April to March. Quotes are `Q/{yy-yy}/{0001}`; invoices (paper bill → invoice) are a separate series `INV/{yy-yy}/{0001}` (rule 5).
- Estimates (rule 4): scheme `"estimate"` in `compute_totals` → `doc_type="estimate"`, no tax. A plain price estimate for any contractor (title ESTIMATE, `EST/` series, nothing about GST printed), with no payment flow. Money only moves through the quotation made from it, which charges GST as usual. **[CA]**
- Inclusive prices: `exclusive_of_gst()` (rule 10), used only after the paper or the contractor says the prices include GST (`pipeline/bill.py`, `ratecard.py`).
- Milestone invoices (Phase 4, `pipeline/followups.py`): each payment stage of an accepted quote is its own tax invoice / bill of supply in the `INV` series. Its lines are the stage's % of the quote's taxable value per (HSN/SAC, GST rate) group, so tax rates carry over; the last stage takes the remainder. Each invoice rounds its own grand total, so stage totals can differ from the quote total by ₹1–2. An advance paid on the quote's pay page before its invoice is recorded as paid, and its invoice goes out marked paid. **[CA]**
- Receipt vouchers (rule 8, `app/receipts.py`, Rule 50): when a stage is marked paid before its invoice was sent, a voucher is issued in its own series `RV/{yy-yy}/0001`. Regular scheme: RECEIPT VOUCHER with tax from the stage's frozen lines (CGST+SGST or IGST by site state, so the later invoice charges the same tax). Composition / unregistered: PAYMENT RECEIPT without tax lines. One voucher per payment, so a part-paid advance has several; a part payment's lines are its GST-inclusive share of the stage's lines (each line's gross scaled, then split back with rule 10), rounded off to the amount received. The stage's later invoice lists every voucher and the balance still payable. No refund voucher (Rule 51) for a cancelled job yet; advances are treated as GST-inclusive. **[CA]**
- Invoice PDF: titled TAX INVOICE / BILL OF SUPPLY, prints the customer GSTIN when given, "Reverse charge: No." and a signatory line. Missing buyer name, an invalid GSTIN, or no address above ₹50,000 for an unregistered buyer become questions (rule 6).

## Rules
1. **Place of supply** for works on immovable property (fit-out, kitchen installation, fabrication fixed to a building, rooftop solar) is the **location of the property** (IGST Act s.12(3)). So a Pune contractor working in Goa charges IGST. **[CA]**
   - Pure supply of goods without installation follows delivery location instead. **[CA]**
2. **Registration threshold** for service providers is ₹20 lakh turnover (₹10 lakh in special-category states). Many of our users are unregistered. They **must not charge GST** and should issue a bill of supply or plain bill. **[CA]**
3. **Composition taxpayers** cannot collect GST from customers. They issue a **bill of supply** with the text *"composition taxable person, not eligible to collect tax on supplies"*.
   - Check whether a works contractor is even eligible for composition (s.10(1) vs the s.10(2A) services scheme). **[CA]**
4. **A quotation is not a tax invoice.** Quotes may show estimated GST. The legal **tax invoice** is issued on supply or at milestones (Phase 4), with its own sequence.
5. **Invoice numbering (Rule 46):** consecutive, unique per FY, ≤ 16 characters, only letters, digits, `-` and `/`. Use a separate series for invoices (e.g. `INV/26-27/0001`) and quotes. **[CA]**
6. **Mandatory tax-invoice fields (Rule 46), needed for Phase 4 invoices:**
   - Supplier name, address and GSTIN.
   - Serial number and date.
   - Recipient name and address, and the recipient's GSTIN if registered.
   - For an unregistered recipient with value above ₹50,000: recipient name and address, plus the state name and code of the place of supply.
   - HSN/SAC, description, quantity and unit, total value, taxable value, and tax rate and amount per tax (CGST/SGST/IGST).
   - Place of supply with state name for inter-state supplies.
   - Whether reverse charge applies.
   - Signature or digital signature of the supplier.
   - **[CA]** Confirm the full list.
7. **Bill of supply fields (Rule 49):** supplier details and GSTIN, serial number, date, recipient details, HSN/SAC, description and value, and signature. No tax lines.
8. **Advances.** For services, GST is payable when an advance is received. A receipt voucher is needed for advances (Phase 2–4 UPI advance flow). **[CA]**
9. **E-invoicing (IRN)** applies only above the turnover threshold (₹5 cr at time of writing), so it is out of scope for MVP users. **[CA]** for the current threshold.
10. **Inclusive prices** (paper bills, Phase 3): when a price includes GST, taxable value = price × 100 / (100 + rate). Always ask the contractor whether prices are inclusive or exclusive; never assume.

## Default rates by trade (seed values for rate cards only; every one is **[CA]**)
| Work | Typical code | Default rate | Notes |
|---|---|---|---|
| Interior fit-out / renovation on a building (works contract) | SAC 9954 | 18% | Composite works contract on immovable property |
| Modular kitchen / wardrobe **supplied and installed** | SAC 9954 (works contract), or HSN 9403 if goods only | 18% | Whether it is a works contract or a sale of goods depends on whether it becomes part of the building |
| Fabrication fixed to the building (windows, grills) | SAC 9954 | 18% | Loose items supplied: HSN by material |
| Electrical wiring / installation | SAC 9954 | 18% | |
| Rooftop solar system (supply + installation) | Composite: goods share + services share | Goods at the post-Sept-2025 rate (5%?), services 18% | There is a deeming rule splitting value 70% goods / 30% services. Confirm the current split and rates |
| Labour-only services (cleaning, repair) | SAC 9954 / 9987 | 18% | |

GST rates were rationalised in **September 2025** (main slabs 5% and 18%). Re-verify every rate against the official rate list: https://cbic-gst.gov.in/gst-goods-services-rates.html

## How to change the code safely
- Add test cases to `tests/test_pure.py` first: intra/inter-state, composition, mixed slabs, round-off, and an inclusive back-calculation once added.
- Keep `compute_totals` pure. Pass in scheme and states; no database access.
- Any new rule must say in a comment which item in this file it implements.
