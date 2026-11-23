"""Deterministic unit handling. The LLM only reports what was said; all maths happens here."""

from decimal import ROUND_HALF_UP, Decimal

from app.pipeline.schemas import ExtractedItem

TO_METRE = {"mm": 0.001, "cm": 0.01, "m": 1.0, "inch": 0.0254, "ft": 0.3048}
SQM_TO_SQFT = 10.7639104
M_TO_FT = 3.2808399

UOM_ALIASES: dict[str, set[str]] = {
    "sqft": {"sqft", "sq ft", "sq.ft", "sq. ft", "sft", "square feet", "square foot", "sq feet", "ft2"},
    "sqm": {"sqm", "sq m", "sq.m", "square metre", "square meter", "sq meter", "sq metre", "m2"},
    "rft": {"rft", "running ft", "running feet", "running foot", "r.ft", "rf"},
    "rmt": {"rmt", "running metre", "running meter", "r.mt", "rm"},
    "nos": {"nos", "no", "no.", "nos.", "pcs", "pc", "piece", "pieces", "unit", "units", "each", "set", "sets"},
    "kw": {"kw", "kwp", "kilowatt", "kilo watt", "kilowatts"},
    "point": {"point", "points", "pt"},
    "lumpsum": {"lumpsum", "lump sum", "ls", "l.s.", "job", "lot"},
    "kg": {"kg", "kgs", "kilo", "kilogram", "kilograms"},
    "ft": {"ft", "feet", "foot"},
    "m": {"m", "metre", "meter", "metres", "meters"},
}

AREA_UOMS = {"sqft", "sqm"}
LENGTH_UOMS = {"rft", "rmt"}
COUNT_UOMS = {"nos", "point"}


def normalize_uom(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().lower()
    for canon, names in UOM_ALIASES.items():
        if s == canon or s in names:
            return canon
    return s


def q2(x: float | Decimal) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _area(value: float, from_uom: str, to_uom: str) -> float:
    sqm = value if from_uom == "sqm" else value / SQM_TO_SQFT
    return sqm if to_uom == "sqm" else sqm * SQM_TO_SQFT


def _length(value: float, from_uom: str, to_uom: str) -> float:
    metres = value * TO_METRE["ft"] if from_uom in ("rft", "ft") else value
    return metres if to_uom == "rmt" else metres * M_TO_FT


def compute_quantity(item: ExtractedItem, target_uom: str) -> tuple[Decimal | None, str | None]:
    """Return (quantity in target_uom, problem). Exactly one of the two is None."""
    target = normalize_uom(target_uom) or target_uom
    said_uom = normalize_uom(item.quantity_unit)
    count = item.count if item.count and item.count > 0 else None
    d = item.dims

    if target == "lumpsum":
        return q2(count or item.quantity or 1), None

    if target in COUNT_UOMS:
        if count:
            return q2(count), None
        if item.quantity and said_uom in (None, target, "nos"):
            return q2(item.quantity), None
        return None, f"'{item.description}' kitne {target} hain?"

    if target in AREA_UOMS:
        if item.quantity and said_uom in AREA_UOMS:
            return q2(_area(item.quantity, said_uom, target)), None
        if d and d.length and d.width:
            if not d.unit:
                return None, f"'{item.description}' ka size {d.length}×{d.width} — ft mein ya metre mein?"
            sqm = d.length * TO_METRE[d.unit] * d.width * TO_METRE[d.unit]
            per_piece = sqm if target == "sqm" else sqm * SQM_TO_SQFT
            return q2(per_piece * (count or 1)), None
        return None, f"'{item.description}' ka size (lambai × chaudai) batayein."

    if target in LENGTH_UOMS:
        if item.quantity and said_uom in (LENGTH_UOMS | {"ft", "m"}):
            src = {"ft": "rft", "m": "rmt"}.get(said_uom, said_uom)
            return q2(_length(item.quantity, src, target)), None
        if d and d.length:
            if not d.unit:
                return None, f"'{item.description}' ki lambai {d.length} — ft mein ya metre mein?"
            metres = d.length * TO_METRE[d.unit]
            per_piece = metres if target == "rmt" else metres * M_TO_FT
            return q2(per_piece * (count or 1)), None
        return None, f"'{item.description}' kitne running {'ft' if target == 'rft' else 'metre'} hai?"

    # kw, kg and any other unit: needs an explicit quantity in that unit
    if item.quantity and said_uom in (None, target):
        return q2(item.quantity), None
    return None, f"'{item.description}' kitne {target} chahiye?"
