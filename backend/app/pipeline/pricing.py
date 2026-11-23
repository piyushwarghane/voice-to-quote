"""Turn an Extraction into priced quote lines + open questions."""

from decimal import Decimal

from app.models import RateItem
from app.pipeline.match import match_item
from app.pipeline.schemas import Extraction
from app.pipeline.units import compute_quantity, q2


def price_extraction(
    extraction: Extraction, rate_card: list[RateItem], threshold: float, default_gst: Decimal = Decimal("18")
) -> tuple[list[dict], list[str]]:
    lines: list[dict] = []
    questions: list[str] = list(extraction.ambiguities)

    for item in extraction.items:
        m = match_item(item, rate_card, threshold)
        line = {
            "description": item.description,
            "source_text": item.raw_text,
            "material": item.material,
            "dims": item.dims.model_dump() if item.dims else None,
            "count": item.count,
            "rate_item_id": None,
            "hsn_sac": "",
            "uom": None,
            "qty": None,
            "rate": None,
            "gst_rate": str(default_gst),
            "amount": None,
            "match_score": round(m.score, 1),
            "problem": None,
        }

        rate: Decimal | None = None
        uom: str | None = None
        if m.item is not None:
            line.update(
                rate_item_id=m.item.id,
                description=m.item.name if not item.material else f"{m.item.name} ({item.material})",
                hsn_sac=m.item.hsn_sac,
                gst_rate=str(m.item.gst_rate),
            )
            uom = m.item.uom
            rate = Decimal(str(m.item.rate))

        if item.rate_override is not None:
            # The contractor said this price out loud: it wins over the rate card.
            rate = q2(item.rate_override)
            uom = uom or item.quantity_unit or ("nos" if item.count else "lumpsum")
        elif m.question:
            line["problem"] = m.question
            questions.append(m.question)
            lines.append(line)
            continue

        qty, problem = compute_quantity(item, uom)
        line["uom"] = uom
        if problem:
            line["problem"] = problem
            questions.append(problem)
        else:
            line["qty"] = str(qty)
            line["rate"] = str(rate)
            line["amount"] = str(q2(qty * rate))
        lines.append(line)

    return lines, questions
