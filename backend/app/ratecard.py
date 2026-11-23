"""Rate-card CSV import. Columns: name, aliases, category, uom, rate, hsn_sac, gst_rate
(aliases are '|' separated)."""

import csv
import io
from decimal import Decimal, InvalidOperation

from app.models import RateItem
from app.pipeline.units import normalize_uom

REQUIRED = {"name", "uom", "rate"}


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
            gst = Decimal(row.get("gst_rate") or "18")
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
