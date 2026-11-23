"""Rate cards: CSV import (columns: name, aliases, category, uom, rate, hsn_sac, gst_rate; aliases are
'|' separated), and proposals read from photos of the contractor's old quotes/bills (Phase 3)."""

import csv
import io
from decimal import Decimal, InvalidOperation

from app.models import RateItem
from app.pipeline.bill import as_item
from app.pipeline.gst import exclusive_of_gst
from app.pipeline.match import match_item
from app.pipeline.schemas import PaperBill
from app.pipeline.units import normalize_uom, q2

REQUIRED = {"name", "uom", "rate"}
# GST % for a row whose source doesn't state one. A seed value shown to the contractor, not a tax rule:
# see the gst-rules skill (default rates by trade, all [CA]).
DEFAULT_GST = Decimal("18")


class RateCardError(ValueError):
    pass


def parse_rate_card_csv(text: str, contractor_id: int) -> list[RateItem]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = {c.strip().lower() for c in (reader.fieldnames or [])}
    missing = REQUIRED - cols
    if missing:
        raise RateCardError(f"missing columns: {', '.join(sorted(missing))}")

    items: list[RateItem] = []
    for n, raw in enumerate(reader, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        if not row.get("name"):
            continue
        try:
            rate = Decimal(row["rate"].replace(",", ""))
            gst = Decimal(row.get("gst_rate") or DEFAULT_GST)
        except InvalidOperation:
            raise RateCardError(f"line {n}: rate / gst_rate must be numbers") from None
        items.append(
            RateItem(
                contractor_id=contractor_id,
                name=row["name"],
                aliases=row.get("aliases", ""),
                category=row.get("category", ""),
                uom=normalize_uom(row["uom"]) or row["uom"],
                rate=rate,
                hsn_sac=row.get("hsn_sac", ""),
                gst_rate=gst,
            )
        )
    if not items:
        raise RateCardError("no rows found")
    return items


def rate_card_proposals(bill: PaperBill, existing: list[RateItem], threshold: float) -> tuple[list[dict], list[str]]:
    """Old quotes/bills -> proposed rate-card rows, merged with the existing card.

    A row needs a per-unit rate (written, or amount ÷ qty) and a real unit; lump-sum lines can't price
    future work, so they are skipped and listed. The same item seen at several rates keeps the most
    common one (ties: the highest) and shows the others. Returns (proposals, skipped descriptions)."""
    groups: dict[tuple[str, str], list[tuple[object, Decimal]]] = {}
    skipped: list[str] = []
    for bl in bill.lines:
        uom = normalize_uom(bl.unit)
        rate = Decimal(str(bl.rate)) if bl.rate is not None else None
        if rate is None and bl.amount is not None and bl.quantity:
            rate = q2(Decimal(str(bl.amount)) / Decimal(str(bl.quantity)))
        if rate is None or rate <= 0 or not uom or uom == "lumpsum":
            skipped.append(bl.description)
            continue
        key = " ".join(bl.description.lower().split())
        groups.setdefault((key, uom), []).append((bl, q2(rate)))

    proposals: list[dict] = []
    for (_, uom), entries in groups.items():
        rates = [r for _, r in entries]
        chosen = max(set(rates), key=lambda r: (rates.count(r), r))
        bl = entries[-1][0]
        gst = next((e.gst_rate for e, _ in entries if e.gst_rate is not None), None)
        hsn = next((e.hsn_sac for e, _ in entries if e.hsn_sac), None)
        m = match_item(as_item(bl.description), existing, threshold) if existing else None
        ex = m.item if m and m.item and m.item.uom == uom else None
        proposals.append({
            "name": ex.name if ex else bl.description,
            "uom": uom,
            "rate": str(chosen),
            "hsn_sac": hsn or (ex.hsn_sac if ex else ""),
            # None = not written anywhere; DEFAULT_GST is used on save and the read-back says so
            "gst_rate": str(gst) if gst is not None else (str(ex.gst_rate) if ex else None),
            "existing_id": ex.id if ex else None,
            "old_rate": str(ex.rate) if ex else None,
            "other_rates": sorted({str(r) for r in rates if r != chosen}, key=Decimal),
        })
    return proposals, skipped


def proposal_values(p: dict, inclusive: bool) -> tuple[Decimal, Decimal]:
    """(rate before GST, gst %) to store for a proposal. Rate-card rates are always exclusive of GST."""
    gst = Decimal(p["gst_rate"]) if p.get("gst_rate") is not None else DEFAULT_GST
    rate = Decimal(p["rate"])
    return (exclusive_of_gst(rate, gst) if inclusive else rate), gst
